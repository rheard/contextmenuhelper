from __future__ import annotations

import winreg

from dataclasses import replace

import pytest

from contextmenuhelper import registry
from contextmenuhelper.api import Target
from contextmenuhelper.menu import Branch, Entry, file_types_query

def root(*items: Entry | Branch, icon: str | None = None, applies_to: str | None = None, shift_only: bool = False):
    """The Python submenu, holding items"""
    return Branch("Python", items, icon=icon, applies_to=applies_to, shift_only=shift_only)


MENUS = {
    Target.FOLDERS: root(
        Entry("p.a", "A", "run a"),
        Branch(
            "More",
            (Entry("p.b", "B", "run b"), Entry("p.c", "C", "run c", separator_before=True)),
            separator_before=True,
        ),
        icon=r"C:\Python\pythonw.exe,0",
    ),
    Target.BACKGROUND: root(Entry("p.d", "D", "run d")),
}


def value(path: str, name: str = "") -> object:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
        return winreg.QueryValueEx(key, name)[0]


@pytest.mark.usefixtures("classes")
def test_what_is_registered_reads_back():
    registry.register(MENUS)
    assert registry.registered() == MENUS


def test_the_keys_and_values(classes):
    registry.register(MENUS)

    menu = rf"{classes}\Directory\shell\ContextMenuHelper"
    assert value(menu, "MUIVerb") == "Python"
    assert not value(menu, "SubCommands")  # There, but empty: value() raises if it's missing
    assert value(menu, "MultiSelectModel") == "Player"
    assert value(menu, "Icon") == r"C:\Python\pythonw.exe,0"

    assert value(rf"{menu}\shell\00 p.a", "MUIVerb") == "A"
    assert not value(rf"{menu}\shell\00 p.a", "NoWorkingDirectory")  # So a command can rename the folder it's run in
    assert value(rf"{menu}\shell\00 p.a\command") == "run a"
    with pytest.raises(FileNotFoundError):
        value(rf"{menu}\shell\00 p.a", "CommandFlags")

    submenu = rf"{menu}\shell\01 menu"
    assert value(submenu, "MUIVerb") == "More"
    assert value(submenu, "CommandFlags") == 0x20  # A line above it
    assert not value(submenu, "SubCommands")
    assert value(rf"{submenu}\shell\01 p.c", "CommandFlags") == 0x20
    assert value(rf"{submenu}\shell\01 p.c\command") == "run c"

    background = rf"{classes}\Directory\Background\shell\ContextMenuHelper"
    assert value(rf"{background}\shell\00 p.d\command") == "run d"
    with pytest.raises(FileNotFoundError):
        value(background, "MultiSelectModel")

    with pytest.raises(FileNotFoundError):
        value(rf"{classes}\*\shell\ContextMenuHelper", "MUIVerb")


def test_an_ampersand_shows_as_one(classes):
    """In menu text, a lone & underlines the next letter as a keyboard shortcut, and vanishes"""
    menus = {Target.FILES: root(Entry("p.tags", "Tags & Ratings", "run"))}
    registry.register(menus)
    assert value(rf"{classes}\*\shell\ContextMenuHelper\shell\00 p.tags", "MUIVerb") == "Tags && Ratings"
    assert registry.registered() == menus


def test_icons_and_file_types(classes):
    jpg, txt = 'System.FileExtension:=".jpg"', 'System.FileExtension:=".txt"'
    menus = {
        Target.FILES: root(
            Entry("p.jpg", "JPG", "run", icon="imageres.dll,-72", applies_to=jpg),
            Branch("Text", (Entry("p.txt", "TXT", "run", applies_to=txt),), icon="shell32.dll,4", applies_to=txt),
            applies_to=f"({jpg}) OR ({txt})",
        ),
    }
    registry.register(menus)
    assert registry.registered() == menus

    files = rf"{classes}\*\shell\ContextMenuHelper"
    assert value(rf"{files}\shell\00 p.jpg", "Icon") == "imageres.dll,-72"
    assert value(rf"{files}\shell\00 p.jpg", "AppliesTo") == jpg
    assert value(rf"{files}\shell\01 menu", "Icon") == "shell32.dll,4"
    assert value(files, "AppliesTo") == f"({jpg}) OR ({txt})"


def test_a_menu_with_no_query_has_no_applies_to(classes):
    jpg = Entry("p.jpg", "JPG", "run", applies_to='System.FileExtension:=".jpg"')
    registry.register({Target.FILES: root(jpg, Entry("p.a", "A", "run"))})
    with pytest.raises(FileNotFoundError):
        value(rf"{classes}\*\shell\ContextMenuHelper", "AppliesTo")


@pytest.mark.usefixtures("classes")
def test_items_are_named_to_sort_in_order():
    """With 12 items, "02" has to sort before "10", where "2" wouldn't"""
    menus = {Target.FILES: root(*(Entry(f"p.c{number}", f"C{number}", "run") for number in range(12)))}
    registry.register(menus)
    assert registry.registered() == menus


def commands(count: int, *, prefix: str = "p.c", file_type: str | None = None) -> list[Entry]:
    query = file_types_query([file_type]) if file_type else None
    return [Entry(f"{prefix}{number}", f"C{number}", "run", applies_to=query) for number in range(1, count + 1)]


def test_explorer_only_shows_the_first_16_items():
    assert registry.left_out(Target.FOLDERS, root(*commands(16))) == {}
    assert registry.left_out(Target.FOLDERS, root(*commands(18))) == {"p.c17": [""], "p.c18": [""]}


def test_submenus_and_what_is_in_them_count():
    """The submenu here is the 11th item, and what's in it is the 12th to the 16th, so there's no room for the last"""
    menu = root(*commands(10), Branch("More", tuple(commands(5, prefix="p.more"))), Entry("p.last", "Last", "run"))
    assert registry.left_out(Target.FOLDERS, menu) == {"p.last": [""]}


def test_a_submenu_can_run_out_of_room_partway():
    menu = root(*commands(13), Branch("More", tuple(commands(4, prefix="p.more"))))
    assert registry.left_out(Target.BACKGROUND, menu) == {"p.more3": [""], "p.more4": [""]}


def test_only_the_items_for_the_file_that_was_clicked_count():
    """A .jpg gets all 18 of these, of which the last two are left out, and any other file only gets the last 10"""
    menu = root(*commands(8, prefix="p.jpg", file_type=".jpg"), *commands(10))
    assert registry.left_out(Target.FILES, menu) == {"p.c9": [".jpg"], "p.c10": [".jpg"]}

    both = root(*commands(16), *commands(1, prefix="p.jpg", file_type=".jpg"), *commands(1, prefix="p.any"))
    assert registry.left_out(Target.FILES, both) == {"p.any1": ["", ".jpg"], "p.jpg1": [".jpg"]}


def test_a_command_that_shift_only_commands_push_out_still_shows_without_shift():
    shifted = [replace(command, shift_only=True) for command in commands(4, prefix="p.shift")]
    menu = root(*shifted, *commands(14))
    assert registry.left_out(Target.FOLDERS, menu) == {}
    assert registry.left_out(Target.BACKGROUND, menu) == {"p.c13": [""], "p.c14": [""]}  # Where they always show


@pytest.mark.usefixtures("classes")
def test_register_replaces_the_old_menu():
    registry.register(MENUS)
    menus = {Target.FILES: root(Entry("p.e", "E", "run e"))}
    registry.register(menus)
    assert registry.registered() == menus


@pytest.mark.usefixtures("classes")
def test_unregister():
    registry.register(MENUS)
    assert registry.unregister()
    assert registry.registered() == {}
    assert not registry.unregister()


def test_a_menu_for_drives(classes):
    menus = {Target.DRIVES: root(Entry("p.d", "D", "run d"))}
    registry.register(menus)
    assert registry.registered() == menus
    assert value(rf"{classes}\Drive\shell\ContextMenuHelper", "MultiSelectModel") == "Player"
    assert registry.unhidden({Target.DRIVES: root(SHOWN, HIDDEN)}) == [(Target.DRIVES, HIDDEN)]


SHOWN = Entry("p.shown", "Shown", "run shown")
HIDDEN = Entry("p.hidden", "Hidden", "run hidden", separator_before=True, shift_only=True)


def test_a_menu_with_some_shift_only_commands_goes_in_twice(classes):
    """Explorer only hides a whole menu until Shift is held, so it's all of it in one class, and the rest in another"""
    menus = {Target.FOLDERS: root(SHOWN, HIDDEN, icon="python.exe,0")}
    registry.register(menus)
    assert registry.registered() == menus

    everything, plain = rf"{classes}\Folder\shell\ContextMenuHelper", rf"{classes}\Directory\shell\ContextMenuHelper"
    assert not value(everything, "Extended")  # There, but empty: value() raises if it's missing
    assert value(everything, "AppliesTo") == 'System.ItemType:="Directory"'  # Not on drives, or This PC
    assert value(rf"{everything}\shell\01 p.hidden", "MUIVerb") == "Hidden"
    assert value(plain, "MUIVerb") == "Python"
    with pytest.raises(FileNotFoundError):
        value(plain, "Extended")

    with pytest.raises(FileNotFoundError):
        value(rf"{plain}\shell\01 p.hidden", "MUIVerb")


def test_a_files_menu_with_some_shift_only_commands_goes_in_twice(classes):
    jpg = 'System.FileExtension:=".jpg"'
    menus = {Target.FILES: root(replace(SHOWN, applies_to=jpg), replace(HIDDEN, separator_before=False))}
    registry.register(menus)
    assert registry.registered() == menus

    everything = rf"{classes}\*\shell\ContextMenuHelper"
    plain = rf"{classes}\AllFilesystemObjects\shell\ContextMenuHelper"
    assert not value(everything, "Extended")
    with pytest.raises(FileNotFoundError):
        value(everything, "AppliesTo")  # Hidden is for every file

    assert value(plain, "AppliesTo") == f"System.IsFolder:=System.StructuredQueryType.Boolean#False AND ({jpg})"

    assert registry.unregister()
    assert not registry._exists(plain)


def test_a_menu_of_nothing_but_shift_only_commands_goes_in_once(classes):
    menus = {Target.FOLDERS: root(replace(HIDDEN, separator_before=False), shift_only=True)}
    registry.register(menus)
    assert registry.registered() == menus
    assert not value(rf"{classes}\Directory\shell\ContextMenuHelper", "Extended")
    assert not registry._exists(rf"{classes}\Folder\shell\ContextMenuHelper")


@pytest.mark.usefixtures("classes")
def test_on_a_background_a_shift_only_command_shows_anyway():
    """A folder's background has no second class to put its menu in, so only a whole menu can wait for Shift there"""
    menus = {Target.BACKGROUND: root(SHOWN, HIDDEN), Target.FOLDERS: root(SHOWN, HIDDEN)}
    registry.register(menus)
    assert registry.registered() == menus
    assert registry.unhidden(menus) == [(Target.BACKGROUND, HIDDEN)]
