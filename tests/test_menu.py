from __future__ import annotations

import logging

from importlib.metadata import EntryPoint
from pathlib import Path

from contextmenuhelper import Command, Separator, Submenu, Target
from contextmenuhelper.menu import Branch, Entry, command_line, entries, interpreter_of, layout, without_shift_only
from contextmenuhelper.plugins import GROUP, Plugin

PYTHON = Path(r"C:\Some Where\pythonw.exe")


class A(Command):
    title = "A"


class B(Command):
    title = "B"


class C(Command):
    title = "C"


class OnFiles(Command):
    title = "On files"
    targets = (Target.FILES,)


class Everywhere(Command):
    title = "Everywhere"
    targets = tuple(Target)
    collect = False


def plugin(plugin_id: str, *menu: object, folder: Path | None = None) -> Plugin:
    return Plugin(EntryPoint(plugin_id, f"{plugin_id}:menu", GROUP), menu, folder)


def entry(command_id: str, title: str, *, separator: bool = False, collect: bool = True, target=Target.FOLDERS):
    return Entry(command_id, title, command_line(command_id, target, collect=collect, python=PYTHON), separator)


def root(*items: Entry | Branch, applies_to: str | None = None) -> Branch:
    """The Python submenu, as layout() makes it to run PYTHON"""
    return Branch("Python", items, icon=f"{PYTHON},0", applies_to=applies_to)


def test_a_command_is_named_after_its_class_unless_it_says_otherwise():
    class Custom(Command):
        id = "my-id"
        title = "Custom"

    assert A.id == "a"
    assert OnFiles.id == "onfiles"
    assert Custom.id == "my-id"


def test_targets_need_no_tuple():
    class Forgetful(Command):
        title = "Forgetful"
        targets = Target.FILES  # As (Target.FILES) is, without its comma

    class Listed(Command):
        title = "Listed"
        targets = [Target.FILES, Target.FOLDERS]  # ruff: ignore[mutable-class-default] - as a plugin might well write it

    assert Forgetful.targets == (Target.FILES,)
    assert Listed.targets == (Target.FILES, Target.FOLDERS)


def test_the_command_line():
    assert command_line("p.a", Target.FOLDERS, collect=True, python=PYTHON) == (
        r'"C:\Some Where\pythonw.exe" -E -P -m contextmenuhelper run --collect p.a "%1"'
    )
    assert command_line("p.a", Target.FILES, collect=False, python=PYTHON) == (
        r'"C:\Some Where\pythonw.exe" -E -P -m contextmenuhelper run p.a "%1"'
    )
    assert command_line("p.a", Target.BACKGROUND, collect=True, python=PYTHON) == (
        r'"C:\Some Where\pythonw.exe" -E -P -m contextmenuhelper run --background p.a "%V\."'
    )
    assert command_line("p.a", Target.DRIVES, collect=True, python=PYTHON) == (
        r'"C:\Some Where\pythonw.exe" -E -P -m contextmenuhelper run --collect p.a "%1\."'
    )
    assert interpreter_of(command_line("p.a", Target.FOLDERS, collect=True, python=PYTHON)) == PYTHON


def test_each_plugin_gets_a_section_of_its_own_in_order_of_id():
    menus = layout([plugin("second", B, C), plugin("first", A)], PYTHON)
    assert menus == {
        Target.FOLDERS: root(entry("first.a", "A"), entry("second.b", "B", separator=True), entry("second.c", "C")),
    }


def test_a_plugins_separators_and_submenus():
    menus = layout([plugin("p", A, Separator(), Submenu("More", [B, Separator(), Submenu("Even more", [C])]))], PYTHON)
    assert menus[Target.FOLDERS].items == (
        entry("p.a", "A"),
        Branch(
            "More",
            (entry("p.b", "B"), Branch("Even more", (entry("p.c", "C"),), separator_before=True)),
            separator_before=True,
        ),
    )


def test_each_place_gets_the_commands_that_apply_there():
    menus = layout([plugin("p", A, Separator(), OnFiles, Everywhere)], PYTHON)
    assert menus[Target.FOLDERS].items == (
        entry("p.a", "A"),
        entry("p.everywhere", "Everywhere", separator=True, collect=False),
    )
    # On files, A isn't there, so the separator would have nothing above it
    assert menus[Target.FILES].items == (
        entry("p.onfiles", "On files", target=Target.FILES),
        entry("p.everywhere", "Everywhere", collect=False, target=Target.FILES),
    )
    assert menus[Target.BACKGROUND].items == (
        entry("p.everywhere", "Everywhere", collect=False, target=Target.BACKGROUND),
    )
    assert menus[Target.DRIVES].items == (entry("p.everywhere", "Everywhere", collect=False, target=Target.DRIVES),)


def test_separators_with_nothing_on_one_side_are_dropped():
    menus = layout([plugin("p", Separator(), A, Separator(), Separator(), B, Separator())], PYTHON)
    assert menus[Target.FOLDERS].items == (entry("p.a", "A"), entry("p.b", "B", separator=True))


def test_a_submenu_with_nothing_in_it_is_dropped():
    menus = layout([plugin("p", A, Separator(), Submenu("Files only", [OnFiles]), Separator(), B)], PYTHON)
    assert menus[Target.FOLDERS].items == (entry("p.a", "A"), entry("p.b", "B", separator=True))


def test_a_plugin_with_nothing_for_a_place_leaves_no_section_there():
    menus = layout([plugin("files", OnFiles), plugin("folders", A)], PYTHON)
    assert menus[Target.FOLDERS] == root(entry("folders.a", "A"))


def test_no_plugins_no_menu():
    assert layout([], PYTHON) == {}


def test_entries_finds_commands_in_submenus():
    menus = layout([plugin("p", A, Submenu("More", [B]))], PYTHON)
    assert [found.id for found in entries(menus.values())] == ["p.a", "p.b"]


class Pictures(Command):
    title = "Pictures"
    targets = (Target.FILES, Target.FOLDERS)
    file_types = [".jpg", ".png"]  # ruff: ignore[mutable-class-default] - as a plugin might well write it
    icon = "imageres.dll,-72"


class Texts(Command):
    title = "Texts"
    targets = (Target.FILES,)
    file_types = ".TXT"  # As (".TXT") is, without its comma, and in capitals


def test_file_types_need_no_tuple_dot_or_lower_case():
    class Loose(Command):
        title = "Loose"
        targets = (Target.FILES,)
        file_types = ("JPG", ".Png")

    assert Texts.file_types == (".txt",)
    assert Loose.file_types == (".jpg", ".png")
    assert Pictures.file_types == (".jpg", ".png")


def test_file_types_become_a_query_for_explorer():
    """Only on files: a folder has no extension, so on folders the query would hide the command"""
    menus = layout([plugin("p", Pictures, A)], PYTHON)
    pictures = menus[Target.FILES].items[0]
    assert pictures.applies_to == 'System.FileExtension:=".jpg" OR System.FileExtension:=".png"'
    assert pictures.icon == "imageres.dll,-72"
    assert menus[Target.FOLDERS].items[0].applies_to is None


def test_a_submenu_of_filtered_commands_is_filtered_too():
    """So that it never opens onto nothing, and the same goes for the Python submenu itself"""
    menus = layout([plugin("p", Submenu("Types", [Pictures, Texts], icon="shell32.dll,4"))], PYTHON)
    query = '(System.FileExtension:=".jpg" OR System.FileExtension:=".png") OR (System.FileExtension:=".txt")'
    types = menus[Target.FILES].items[0]
    assert types.icon == "shell32.dll,4"
    assert types.applies_to == query
    assert menus[Target.FILES].applies_to == query


def test_a_submenu_with_anything_for_every_file_isnt_filtered():
    menus = layout([plugin("p", Submenu("Mixed", [Pictures, OnFiles]))], PYTHON)
    assert menus[Target.FILES].items[0].applies_to is None
    assert menus[Target.FILES].applies_to is None


class Hidden(Command):
    title = "Hidden"
    shift_only = True


class AlsoHidden(Hidden):
    title = "Also hidden"


def test_a_submenu_of_shift_only_commands_is_shift_only_too():
    """So that it never opens onto nothing, and the same goes for the Python submenu itself"""
    menus = layout([plugin("p", A, Separator(), Hidden, Submenu("More", [AlsoHidden]))], PYTHON)
    a, hidden, more = menus[Target.FOLDERS].items
    assert (a.shift_only, hidden.shift_only, more.shift_only) == (False, True, True)
    assert not menus[Target.FOLDERS].shift_only
    assert layout([plugin("p", Hidden, AlsoHidden)], PYTHON)[Target.FOLDERS].shift_only


def test_a_menu_without_shift():
    """Taking out an item that a line was above leaves the line above the item after it"""
    menus = layout([plugin("p", A, Separator(), Hidden, B, Separator(), Submenu("More", [AlsoHidden]), C)], PYTHON)
    assert without_shift_only(menus[Target.FOLDERS]) == root(
        entry("p.a", "A"),
        entry("p.b", "B", separator=True),
        entry("p.c", "C", separator=True),
    )
    assert without_shift_only(layout([plugin("p", Hidden)], PYTHON)[Target.FOLDERS]) is None


def test_a_menu_without_shift_keeps_its_filters():
    class Texts(Command):
        title = "Texts"
        targets = Target.FILES
        file_types = ".txt"

    class HiddenOnFiles(Hidden):
        title = "Hidden on files"
        targets = Target.FILES

    menu = layout([plugin("p", Texts, HiddenOnFiles)], PYTHON)[Target.FILES]
    assert menu.applies_to is None  # Hidden on files is for every file
    assert without_shift_only(menu).applies_to == 'System.FileExtension:=".txt"'


def test_an_icon_shipped_in_a_plugin_is_found_beside_its_module(tmp_path):
    (tmp_path / "shipped.ico").write_bytes(b"not really an icon")

    class Shipped(Command):
        title = "Shipped"
        icon = "shipped.ico"

    menus = layout([plugin("p", Shipped, folder=tmp_path)], PYTHON)
    assert menus[Target.FOLDERS].items[0].icon == str(tmp_path / "shipped.ico")


def test_an_icon_file_that_isnt_there_is_left_out(tmp_path, caplog):
    """The registry would take its bare name, and show no icon at all, so register says so"""

    class Unshipped(Command):
        title = "Unshipped"
        icon = "forgotten.ico"

    with caplog.at_level(logging.WARNING):
        menus = layout([plugin("p", Unshipped, folder=tmp_path)], PYTHON)

    assert menus[Target.FOLDERS].items[0].icon is None
    assert "forgotten.ico" in caplog.text
