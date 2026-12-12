"""
Finding the installed plugins, through their entry points.

Every installed distribution lists its entry points in its metadata, in entry_points.txt in its .dist-info folder.
    importlib.metadata reads those lists without importing anything, so only the modules that plugins name in the
    "contextmenuhelper.plugins" group are ever imported: no scanning for subclasses, and no guessing from names.
"""

from __future__ import annotations

import importlib
import logging
import re

from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import TYPE_CHECKING

from contextmenuhelper.api import Command, Separator, Submenu, Target

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from contextmenuhelper.api import MenuItem

GROUP = "contextmenuhelper.plugins"

# Ids name registry keys and go into command lines, and a dot joins a plugin's id to its command's (as in
#   folderextract.extract), so they stick to characters that are safe everywhere, without the dot
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")

# An extension, as Explorer sees one: everything after the last dot in a name
_FILE_TYPE = re.compile(r"\.[^.]+")

log = logging.getLogger(__name__)


class PluginError(Exception):
    """A plugin or command that couldn't be found or loaded"""


@dataclass(frozen=True, slots=True)
class Plugin:
    """An installed plugin"""

    entry_point: EntryPoint
    menu: tuple[MenuItem, ...]  # The menu its entry point names, checked
    folder: Path | None = None  # The folder of the module its entry point names, where any icon files it ships are

    @property
    def id(self) -> str:
        """The plugin's id: the name of its entry point"""
        return self.entry_point.name

    @property
    def dist(self) -> str:
        """The name of the distribution the plugin comes from"""
        return _dist(self.entry_point)

    @property
    def version(self) -> str:
        """The version of the distribution the plugin comes from"""
        return self.entry_point.dist.version if self.entry_point.dist else "?"

    def commands(self) -> Iterator[type[Command]]:
        """Every command in the plugin's menu, submenus and all, in order"""
        yield from _commands(self.menu)

    def command(self, command_id: str) -> type[Command]:
        """
        One of the plugin's commands.

        Args:
            command_id: The command's id within the plugin.

        Returns:
            The command.

        Raises:
            PluginError: If the plugin hasn't got that command.
        """
        for command in self.commands():
            if command.id == command_id:
                return command

        raise PluginError(f'The "{self.id}" plugin, from {self.dist}, has no "{command_id}" command.')


def discover() -> list[Plugin]:
    """
    Load every installed plugin.

    A plugin that won't load is logged and left out, so one broken plugin doesn't take the whole menu down with it. Of
        two plugins with the same name, the first one found has it, whether it loads or not, since that's the one a
        click on one of its commands would find.

    Returns:
        The plugins, sorted by id.
    """
    plugins: list[Plugin] = []
    claimed: dict[str, str] = {}  # Each name, and the distribution whose plugin has it
    for entry_point in entry_points(group=GROUP):
        if entry_point.name in claimed:
            log.warning(
                "Skipping the %r plugin from %s: %s already has that name",
                entry_point.name,
                _dist(entry_point),
                claimed[entry_point.name],
            )
            continue

        claimed[entry_point.name] = _dist(entry_point)
        try:
            plugins.append(_load(entry_point))
        except PluginError as exc:
            log.warning("Skipping a plugin: %s", exc)

    return sorted(plugins, key=lambda plugin: plugin.id)


def load(plugin_id: str) -> Plugin:
    """
    Load one installed plugin.

    Args:
        plugin_id: The plugin's id: the name of its entry point.

    Returns:
        The plugin.

    Raises:
        PluginError: If no installed plugin has that id, or it won't load.
    """
    for entry_point in entry_points(group=GROUP, name=plugin_id):
        return _load(entry_point)

    raise PluginError(f'No installed plugin is called "{plugin_id}".')


def find(command_id: str) -> tuple[Plugin, type[Command]]:
    """
    Find a command by its full id: its plugin's id, a dot, and its own, as in folderextract.extract.

    Returns:
        The plugin, and the command.
    """
    plugin_id, _, name = command_id.partition(".")
    plugin = load(plugin_id)
    return plugin, plugin.command(name)


def _load(entry_point: EntryPoint) -> Plugin:
    """The plugin an entry point names. Raises PluginError if its menu isn't usable"""
    if not _ID.fullmatch(entry_point.name):
        raise PluginError(f"{_where(entry_point)} has a name that can't be used: stick to letters, digits, '_' and '-'")

    try:
        menu = entry_point.load()
    except Exception as exc:  # A plugin can raise anything as it's imported
        raise PluginError(f"{_where(entry_point)} won't load: {type(exc).__name__}: {exc}") from exc

    if isinstance(menu, type):
        menu = (menu,)
    elif isinstance(menu, (list, tuple)):
        menu = tuple(menu)
    else:
        raise PluginError(
            f"{_where(entry_point)} names {entry_point.value}, which isn't a Command subclass or a list of menu items",
        )

    _check(menu, entry_point, set())
    module_file = getattr(importlib.import_module(entry_point.module), "__file__", None)  # Imported by load() above
    return Plugin(entry_point, menu, Path(module_file).parent if module_file else None)


def _check(items: Iterable[MenuItem], entry_point: EntryPoint, ids: set[str]) -> None:
    """Make sure a menu holds only commands, separators and submenus, and that each command is usable"""
    for item in items:
        if isinstance(item, Separator):
            continue

        if isinstance(item, Submenu):
            if not isinstance(item.title, str) or not item.title:
                raise PluginError(f"{_where(entry_point)} has a submenu whose title can't be used: {item.title!r}")

            if item.icon is not None and (not isinstance(item.icon, str) or not item.icon):
                raise PluginError(f"{_where(entry_point)} has a submenu with an icon that can't be used: {item.icon!r}")

            _check(item.items, entry_point, ids)
            continue

        if not (isinstance(item, type) and issubclass(item, Command)):
            raise PluginError(
                f"{_where(entry_point)} has {item!r} in its menu, "
                "which isn't a Command subclass, Separator() or Submenu",
            )

        problem = _problem(item)
        if problem:
            raise PluginError(f"{_where(entry_point)} has a command, {item.__name__}, that {problem}")

        if item.id in ids:
            raise PluginError(f'{_where(entry_point)} has two commands with the id "{item.id}"')

        ids.add(item.id)


def _problem(command: type[Command]) -> str | None:
    """What's wrong with a command's attributes, if anything"""
    if not isinstance(command.title, str) or not command.title:
        return "has no title"

    if not isinstance(command.id, str) or not _ID.fullmatch(command.id):
        return f"has an id, {command.id!r}, that can't be used: stick to letters, digits, '_' and '-'"

    if not isinstance(command.targets, tuple) or not command.targets:
        return "needs at least one target, like (Target.FOLDERS,)"

    if not all(isinstance(target, Target) for target in command.targets):
        return f"has targets that aren't all Targets: {command.targets!r}"

    if not isinstance(command.file_types, tuple) or not all(isinstance(ext, str) for ext in command.file_types):
        return f'needs its file types as extensions, like (".jpg", ".png"), not {command.file_types!r}'

    for file_type in command.file_types:
        if not _FILE_TYPE.fullmatch(file_type):
            return f"has a file type, {file_type!r}, that Explorer can't match: it only sees what's after the last dot"

    if command.file_types and Target.FILES not in command.targets:
        return "has file types, which only narrow down a command for files, but isn't for files"

    if command.icon is not None and (not isinstance(command.icon, str) or not command.icon):
        return f"has an icon that isn't a file or resource name: {command.icon!r}"

    for flag in ("shift_only", "collect"):
        if not isinstance(getattr(command, flag), bool):
            return f"has {flag} = {getattr(command, flag)!r}, where it needs True or False"

    if command.run is Command.run:
        return "has no run()"

    return None


def _where(entry_point: EntryPoint) -> str:
    """A plugin, for a message"""
    return f'the "{entry_point.name}" plugin, from {_dist(entry_point)},'


def _dist(entry_point: EntryPoint) -> str:
    return entry_point.dist.name if entry_point.dist else "an unknown distribution"


def _commands(items: Iterable[MenuItem]) -> Iterator[type[Command]]:
    for item in items:
        if isinstance(item, Submenu):
            yield from _commands(item.items)
        elif not isinstance(item, Separator):
            yield item
