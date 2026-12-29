"""
What goes in the Python submenu, in what order, and what each command runs.

Each plugin gets a section of its own, in order of the plugins' ids, with a line between sections. Before them come the
    user's own scripts, in one section together. Inside its section, a plugin's items keep the order it listed them in,
    with its own separators and submenus. Each place the menu appears (each Target) gets only the commands that apply
    there, so a submenu left empty there is dropped, and so is a separator left with nothing on one side of it.

A command for some file types is filtered by Explorer itself: its item carries an AppliesTo query, which Explorer checks
    against the right-clicked file as it builds the menu. A submenu whose every item is filtered that way is filtered
    by all their file types together, so that it never opens onto nothing, and so is the Python submenu itself. In the
    same way, a submenu whose every item only shows with Shift held down only shows with Shift held down itself.
"""

from __future__ import annotations

import logging
import re
import sys

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from contextmenuhelper.api import Separator, Submenu, Target

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from contextmenuhelper.api import MenuItem
    from contextmenuhelper.plugins import Plugin

#: The menu's title, in Explorer
TITLE = "Python"

#: How the menu starts Python. -P keeps the folder Explorer starts it in out of sys.path: without it, a file like
#:   argparse.py in the folder being right-clicked would be imported in place of the real thing. -E keeps any PYTHON*
#:   variables out. (-I would do both, but it also leaves out the user's own site-packages, where pip installs when it
#:   can't write to Python's, as with the Microsoft Store's Python, or one installed for all users.)
FLAGS = ("-E", "-P")

# An extension in an AppliesTo query, as file_types_query() writes it
_QUERIED = re.compile(r'System\.FileExtension:="([^"]+)"')

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Entry:
    """A command, as it sits in the menu"""

    id: str  # The plugin's id and the command's, as in folderextract.extract
    title: str
    command: str  # The command line Explorer runs
    separator_before: bool = False
    icon: str | None = None  # As the registry's Icon value takes it
    applies_to: str | None = None  # The query Explorer checks the right-clicked item against, if there is one
    shift_only: bool = False  # Whether it only shows with Shift held down, which the registry calls Extended


@dataclass(frozen=True)
class Branch:
    """A submenu, as it sits in the menu"""

    title: str
    items: tuple[Entry | Branch, ...]
    separator_before: bool = False
    icon: str | None = None
    applies_to: str | None = None
    shift_only: bool = False


Node = Entry | Branch


def interpreter() -> Path:
    """
    The Python the menu runs: the windowless twin of the one running this.

    Returns:
        pythonw.exe beside sys.executable, so that commands run in the environment contextmenuhelper is installed in,
            without flashing a console window. sys.executable itself if there's no pythonw.exe.
    """
    executable = Path(sys.executable)
    windowless = executable.with_name("pythonw.exe")
    return windowless if windowless.is_file() else executable


def interpreter_of(command: str) -> Path:
    """The Python a command line runs: its first, quoted, word"""
    return Path(command.split('"')[1] if command.startswith('"') else command.split(maxsplit=1)[0])


def command_line(command_id: str, target: Target, *, collect: bool, python: Path | None = None) -> str:
    r"""
    The command line Explorer runs for a command.

    A background's folder goes in as "%V\.", since at the root of a drive %V is C:\, and "C:\" would reach Python as
        C:" (a backslash before a quote escapes it). The \. comes off again when the path is made absolute, and
        --background says it's the folder a background belongs to, rather than a selected one. A drive is always C:\,
        so it goes in as "%1\." too.

    Args:
        command_id: The command's full id.
        target: Where in Explorer the command is.
        collect: Whether to gather a selection's runs back into one. Explorer runs a background verb only once anyway.
        python: The Python to run, by default interpreter().

    Returns:
        The command line, with %1 or %V where Explorer puts the item's path.
    """
    start = f'"{python or interpreter()}" {" ".join(FLAGS)} -m contextmenuhelper run'
    if target is Target.BACKGROUND:
        return f'{start} --background {command_id} "%V\\."'

    flag = " --collect" if collect else ""
    item = "%1\\." if target is Target.DRIVES else "%1"
    return f'{start}{flag} {command_id} "{item}"'


def file_types_query(file_types: Iterable[str]) -> str | None:
    """
    The AppliesTo query that matches files with these extensions.

    Returns:
        The query, or None for no extensions, which is every file.
    """
    return " OR ".join(f'System.FileExtension:="{file_type}"' for file_type in file_types) or None


def file_types(nodes: Iterable[Node]) -> list[str]:
    """Every extension that commands in some nodes are for, read back from their queries"""
    return sorted({file_type for entry in entries(nodes) for file_type in _QUERIED.findall(entry.applies_to or "")})


def applies_to(nodes: Iterable[Node]) -> str | None:
    """
    The AppliesTo query for a menu holding these nodes, so that it only shows when something in it would.

    Returns:
        Every node's query, ORed together, or None if any node shows everywhere.
    """
    queries = [node.applies_to for node in nodes]
    if not queries or None in queries:
        return None

    return queries[0] if len(queries) == 1 else " OR ".join(f"({query})" for query in queries)


def layout(plugins: Iterable[Plugin], python: Path | None = None) -> dict[Target, Branch]:
    """
    Lay the menu out, for every place it appears.

    Args:
        plugins: The plugins whose commands go in it.
        python: The Python the commands run, by default interpreter().

    Returns:
        The Python submenu for each Target that has anything in it, holding everything else.
    """
    python = python or interpreter()
    ordered = sorted(plugins, key=lambda plugin: plugin.order)
    menus: dict[Target, Branch] = {}
    for target in Target:
        nodes: list[Node] = []
        for plugin in ordered:
            section = _place(plugin, plugin.menu, target, python)
            if section and nodes and not plugin.is_script:  # Anything before a script is another one
                section[0] = replace(section[0], separator_before=True)

            nodes += section

        if nodes:
            menus[target] = _branch(TITLE, nodes, icon=f"{python},0")

    return menus


def without_shift_only(branch: Branch) -> Branch | None:
    """
    A submenu as it shows without Shift held down.

    Returns:
        The submenu without its Shift-only items, or any submenu that leaves empty, and with a line that was above an
            item taken out above the next item kept instead. None if that leaves nothing.
    """
    kept: list[Node] = []
    separator = False
    for node in branch.items:
        separator |= node.separator_before
        shown = without_shift_only(node) if isinstance(node, Branch) else node
        if shown is None or shown.shift_only:
            continue

        kept.append(replace(shown, separator_before=separator and bool(kept)))
        separator = False

    if not kept:
        return None

    return _branch(branch.title, kept, separator_before=branch.separator_before, icon=branch.icon)


def entries(nodes: Iterable[Node]) -> Iterator[Entry]:
    """Every command in some nodes, submenus and all"""
    for node in nodes:
        if isinstance(node, Branch):
            yield from entries(node.items)
        else:
            yield node


def showing(nodes: Iterable[Node], file_type: str) -> Iterator[Node]:
    """
    Every item in some nodes that shows for one type of file, in the order Explorer goes through them.

    Args:
        nodes: The nodes.
        file_type: The file's extension, or "" for one that no command is for in particular.

    Yields:
        Each command, and each submenu before what's in it.
    """
    query = file_types_query([file_type]) or ""
    for node in nodes:
        if node.applies_to is None or query in node.applies_to:
            yield node
            if isinstance(node, Branch):
                yield from showing(node.items, file_type)


def _place(plugin: Plugin, items: Sequence[MenuItem], target: Target, python: Path) -> list[Node]:
    """A plugin's items for one place. A separator becomes a flag on the node after it, if any node is before it"""
    nodes: list[Node] = []
    separator = False
    for item in items:
        if isinstance(item, Separator):
            separator = bool(nodes)
            continue

        node: Node
        if isinstance(item, Submenu):
            children = _place(plugin, item.items, target, python)
            if not children:
                continue

            node = _branch(item.title, children, separator_before=separator, icon=_icon(plugin, item.icon))
        elif target in item.targets:
            command_id = f"{plugin.id}.{item.id}"
            command = command_line(command_id, target, collect=item.collect, python=python)
            query = file_types_query(item.file_types) if target is Target.FILES else None
            node = Entry(command_id, item.title, command, separator, _icon(plugin, item.icon), query, item.shift_only)
        else:
            continue

        nodes.append(node)
        separator = False

    return nodes


def _branch(title: str, nodes: Sequence[Node], *, separator_before: bool = False, icon: str | None = None) -> Branch:
    """A submenu holding some nodes, which only shows where, and when, one of them would"""
    shift_only = all(node.shift_only for node in nodes)
    return Branch(title, tuple(nodes), separator_before, icon, applies_to(nodes), shift_only)


def _icon(plugin: Plugin, icon: str | None) -> str | None:
    """
    An icon as the registry takes it.

    Returns:
        A file the plugin ships, made absolute, or an icon in a Windows file, like "shell32.dll,4", as it is. None for
            an .ico file that isn't there, with a warning: the registry would take its bare name, and show nothing.
    """
    if not icon:
        return None

    path = Path(icon)
    if not path.is_absolute():
        path = plugin.folder / path if plugin.folder else None

    if path and path.is_file():
        return str(path)

    if icon.lower().endswith(".ico"):
        log.warning("The %s plugin's icon, %s, isn't there, so its menu item has none", plugin.id, path or icon)
        return None

    return icon
