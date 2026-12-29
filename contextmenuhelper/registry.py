r"""
Putting the Python submenu into Explorer, and taking it out again.

Everything goes under HKEY_CURRENT_USER\Software\Classes, so it needs no admin rights and touches no other user. Each
    Target's registry class gets one ContextMenuHelper verb. Its items nest under its own shell key, named so that they
    sort in order, and a submenu nests the same way:

        Directory\shell\ContextMenuHelper       MUIVerb = Python, SubCommands = "" (the items are in shell)
            shell\00 folderextract.extract      MUIVerb = Extract folder(s) here
                command                         "...\pythonw.exe" -E -P -m contextmenuhelper run --collect ...
            shell\01 menu                       MUIVerb = Some submenu, SubCommands = "", CommandFlags = 0x20
                shell\00 ...

CommandFlags 0x20 draws a line above an item, for a separator or the start of another plugin's section.

Explorer hides a verb marked Extended until Shift is held down, but only a verb at the top of the menu: inside a
    submenu, it shows it anyway. So a menu with some commands that only show with Shift held down goes in twice, under
    the same verb name, in two classes Explorer reads one after the other for the same items: all of it, marked
    Extended, in the first, and the rest, unmarked, in the second. Explorer only shows the first verb of each name it
    finds, so without Shift it skips the first, and shows the second, and with Shift, it shows the first, and skips the
    second.

Explorer only shows the first 16 items in the whole Python submenu, counting its submenus and everything in them, but
    not the items it hides from the file that was right-clicked. Past those, it leaves items out without a word, so
    left_out() works out which.
"""

from __future__ import annotations

import ctypes
import winreg

from ctypes import wintypes
from dataclasses import replace
from itertools import islice

from contextmenuhelper.api import Target
from contextmenuhelper.menu import Branch, Entry, Node, entries, file_types, showing, without_shift_only

#: The menu's verb name, in each Target's shell key
MENU_KEY = "ContextMenuHelper"

#: Where the classes are, under HKEY_CURRENT_USER. Tests point it somewhere else
CLASSES = r"Software\Classes"

#: The most items Explorer shows in the whole Python submenu. Microsoft doesn't document it: it's what Explorer does, on
#:   Windows 11, for any menu made with SubCommands
MAX_ITEMS = 16

#: For each place where it can be done, the two classes a menu with some Shift-only commands goes in, in the order
#:   Explorer reads them, each with the query that keeps it off everything else that class is on, if it needs one.
#:   (A folder's background has no second class, and a drive's other class is Folder, which the folders' menu needs, so
#:   in those places only a whole menu can wait for Shift.)
SHIFT_CLASSES = {
    # Folder is on drives, This PC and the other folders that aren't on disk too
    Target.FOLDERS: (("Folder", 'System.ItemType:="Directory"'), ("Directory", None)),
    # AllFilesystemObjects is on folders too
    Target.FILES: (("*", None), ("AllFilesystemObjects", "System.IsFolder:=System.StructuredQueryType.Boolean#False")),
}

_ECF_SEPARATORBEFORE = 0x20  # From EXPCMDFLAGS
_SHCNE_ASSOCCHANGED = 0x08000000
_SHCNF_IDLIST = 0x0000

_shell32 = ctypes.WinDLL("shell32")
_shell32.SHChangeNotify.argtypes = (wintypes.LONG, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p)
_shell32.SHChangeNotify.restype = None


def register(menus: dict[Target, Branch]) -> None:
    """
    Make the menu hold exactly this, replacing whatever it held before.

    Args:
        menus: The Python submenu for each place it appears, as menu.layout() lays it out.
    """
    _remove()
    for target, menu in menus.items():
        for cls, root in _roots(target, menu):
            _write(_menu_key(cls), root, target)

    _notify_explorer()


def unregister() -> bool:
    """
    Take the menu out of every place it appears.

    Returns:
        Whether there was a menu to take out.
    """
    removed = _remove()
    if removed:
        _notify_explorer()

    return removed


def registered() -> dict[Target, Branch]:
    """
    Read the menu back from the registry.

    Returns:
        The Python submenu for each place it appears, in the shape register() takes.
    """
    menus = {target: _registered(target) for target in Target}
    return {target: menu for target, menu in menus.items() if menu is not None}


def unhidden(menus: dict[Target, Branch]) -> list[tuple[Target, Entry]]:
    """
    Find the Shift-only commands that show without Shift anyway.

    Returns:
        The ones in a place where only a whole menu can wait for Shift, in a menu with other commands in it.
    """
    return [
        (target, entry)
        for target, menu in menus.items()
        if target not in SHIFT_CLASSES and without_shift_only(menu) not in {None, menu}
        for entry in entries(menu.items)
        if entry.shift_only
    ]


def left_out(target: Target, menu: Branch) -> dict[str, list[str]]:
    """
    Find the commands in a menu that Explorer leaves out, for being past its first MAX_ITEMS items.

    Args:
        target: The place the menu appears.
        menu: The menu.

    Returns:
        The id of each command that's left out, with the extensions of the files it's left out on. If it's left out on
            every file it's for, whatever the extension, or the place isn't files, "" is among them.
    """
    roots = [root for _cls, root in _roots(target, menu)]  # One without Shift and one with it, if they differ
    commands: dict[str, list[str]] = {}
    for file_type in ("", *file_types(menu.items)):
        shown = {
            node.id
            for root in roots
            for node in islice(showing(root.items, file_type), MAX_ITEMS)
            if isinstance(node, Entry)
        }
        for node in showing(menu.items, file_type):
            if isinstance(node, Entry) and node.id not in shown:
                commands.setdefault(node.id, []).append(file_type)

    return commands


def _roots(target: Target, menu: Branch) -> list[tuple[str, Branch]]:
    """The keys that make up a place's menu, each with the class it goes in"""
    plain = without_shift_only(menu)
    if plain is None or plain == menu or target not in SHIFT_CLASSES:  # All waiting for Shift, or none of it
        return [(target.value, menu)]

    (first, first_query), (second, second_query) = SHIFT_CLASSES[target]
    return [
        (first, replace(menu, shift_only=True, applies_to=_guarded(menu.applies_to, first_query))),
        (second, replace(plain, applies_to=_guarded(plain.applies_to, second_query))),
    ]


def _registered(target: Target) -> Branch | None:
    """A place's menu, read back from whichever keys make it up"""
    if target in SHIFT_CLASSES:
        (first, first_query), (second, _second_query) = SHIFT_CLASSES[target]
        everything, plain = _root(first), _root(second)
        if everything is not None and plain is not None:  # Put in twice, for its Shift-only commands
            return replace(everything, shift_only=False, applies_to=_unguarded(everything.applies_to, first_query))

    return _root(target.value)


def _root(cls: str) -> Branch | None:
    """The menu in a class, if there is one"""
    if not _exists(_menu_key(cls)):
        return None

    menu = _read(_menu_key(cls))
    return menu if isinstance(menu, Branch) else None


def _guarded(query: str | None, guard: str | None) -> str | None:
    """A menu's query, narrowed down to the items a class should have it on, by that class's query"""
    if guard is None:
        return query

    return guard if query is None else f"{guard} AND ({query})"


def _unguarded(query: str | None, guard: str | None) -> str | None:
    """A menu's own query, from what _guarded() made of it"""
    if guard is None:
        return query

    if query is None or query == guard:
        return None

    return query.removeprefix(f"{guard} AND (").removesuffix(")")


def _write(path: str, node: Node, target: Target) -> None:
    """Write a node into its key, and a submenu's items into its shell key, numbered so they sort in order"""
    with _create(path) as key:
        _set(key, "MUIVerb", _label(node.title))
        if node.separator_before:
            winreg.SetValueEx(key, "CommandFlags", 0, winreg.REG_DWORD, _ECF_SEPARATORBEFORE)

        if node.icon:
            _set(key, "Icon", node.icon)

        if node.applies_to:
            _set(key, "AppliesTo", node.applies_to)

        if node.shift_only:
            _set(key, "Extended", "")  # Only shown with Shift held down

        if target is not Target.BACKGROUND:
            # Rather than vanishing past 15 selected items, as other verbs do. (Past 100, the menu vanishes anyway:
            #   that's as many as Explorer will start a command line for.)
            _set(key, "MultiSelectModel", "Player")

        if isinstance(node, Branch):
            _set(key, "SubCommands", "")  # Empty: the items are in this key's own shell subkey
        else:
            # Explorer would start a background's command in the folder it's for, which then couldn't be renamed, moved
            #   or deleted while it runs. This starts it in System32 instead. (Python changing its own folder wouldn't
            #   do: in a venv, pythonw.exe only starts the real one, and waits for it in the folder it was started in.)
            _set(key, "NoWorkingDirectory", "")

    if isinstance(node, Entry):
        with _create(rf"{path}\command") as key:
            _set(key, "", node.command)

        return

    width = max(2, len(str(len(node.items) - 1)))
    for index, item in enumerate(node.items):
        _write(rf"{path}\shell\{index:0{width}} {item.id if isinstance(item, Entry) else 'menu'}", item, target)


def _read(path: str) -> Node:
    """Read a node back from its key, and a submenu's items with it"""
    title = str(_get(path, "MUIVerb", "")).replace("&&", "&")
    separator = bool(int(_get(path, "CommandFlags", 0)) & _ECF_SEPARATORBEFORE)
    icon, query = _get(path, "Icon", None), _get(path, "AppliesTo", None)
    shift_only = _get(path, "Extended", None) is not None
    if _get(path, "SubCommands", None) is None:
        command = str(_get(rf"{path}\command", "", ""))
        return Entry(path.rpartition("\\")[2].partition(" ")[2], title, command, separator, icon, query, shift_only)

    items = tuple(_read(rf"{path}\shell\{name}") for name in sorted(_subkeys(rf"{path}\shell")))
    return Branch(title, items, separator, icon, query, shift_only)


def _label(title: str) -> str:
    """A title as menu text, where a lone & would underline the next letter as a keyboard shortcut, and vanish"""
    return title.replace("&", "&&")


def _menu_key(cls: str) -> str:
    """The menu's key in a class, like Directory"""
    return rf"{CLASSES}\{cls}\shell\{MENU_KEY}"


def _remove() -> bool:
    """Delete the menu's keys. Returns whether there were any"""
    classes = {target.value for target in Target} | {cls for pair in SHIFT_CLASSES.values() for cls, _query in pair}
    removed = False
    for cls in sorted(classes):
        removed |= _delete_tree(_menu_key(cls))

    return removed


def _create(path: str) -> winreg.HKEYType:
    return winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_WRITE)


def _set(key: winreg.HKEYType, name: str, value: str) -> None:
    winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _get(path: str, name: str, default: object) -> object:
    """A key's value, or default if the key or the value isn't there"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return default


def _exists(path: str) -> bool:
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, path).Close()
    except FileNotFoundError:
        return False

    return True


def _subkeys(path: str) -> list[str]:
    """The names of a key's subkeys, or none if the key isn't there"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return [winreg.EnumKey(key, index) for index in range(winreg.QueryInfoKey(key)[0])]
    except FileNotFoundError:
        return []


def _delete_tree(path: str) -> bool:
    """Delete a key and everything under it. Returns whether it was there"""
    for child in _subkeys(path):
        _delete_tree(rf"{path}\{child}")

    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except FileNotFoundError:
        return False

    return True


def _notify_explorer() -> None:
    """Tell Explorer that file associations changed, so it reads the menu afresh"""
    _shell32.SHChangeNotify(_SHCNE_ASSOCCHANGED, _SHCNF_IDLIST, None, None)
