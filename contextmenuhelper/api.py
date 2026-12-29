"""What a plugin is made of: commands, and the separators and submenus that lay them out"""

from __future__ import annotations

import enum

from typing import TYPE_CHECKING, Any, ClassVar

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path


class Target(enum.Enum):
    """
    A place in Explorer the menu can appear.

    Each value is the registry class, under HKEY_CLASSES_ROOT, whose shell verbs make up the menu in that place.
    """

    FOLDERS = "Directory"  # Right-clicking one or more folders
    FILES = "*"  # Right-clicking one or more files
    BACKGROUND = r"Directory\Background"  # Right-clicking the empty space inside a folder
    DRIVES = "Drive"  # Right-clicking one or more drives, like C: or a USB stick, in This PC or beside a folder


class CommandError(Exception):
    """A problem to tell the user about in a message box, which is all they see of it: no traceback"""


class Command:
    """
    A command in the Python submenu.

    Subclass it, give it a title, and write run(). A plugin puts the class itself in its menu, and contextmenuhelper
        only creates one when it's clicked.
    """

    #: The command's name within its plugin, which goes into the registry and into the command line Explorer runs, so
    #:   it should stay the same from one version of the plugin to the next. By default, the class's name in lowercase.
    id: ClassVar[str]

    #: The command's text in the menu
    title: ClassVar[str] = ""

    #: What the command is for, which is also where in Explorer it appears. Explorer picks the commands it shows from
    #:   the item that was right-clicked, but hands over everything selected, so run() is only given the paths that
    #:   match: folders for FOLDERS, files for FILES, and drives' roots, like C:\, for DRIVES. On a folder's background,
    #:   it's given that folder.
    targets: ClassVar[tuple[Target, ...]] = (Target.FOLDERS,)

    #: For a command on files, the extensions it's for, like (".jpg", ".png"). Explorer only shows it when the file that
    #:   was right-clicked has one of them, and run() is only given the selected files that do. Empty for every file.
    file_types: ClassVar[tuple[str, ...]] = ()

    #: The command's icon, if it has one: an .ico file in the plugin, as a path relative to the module the plugin's
    #:   entry point names, or an icon in a Windows file, like "shell32.dll,4" (its fifth icon) or "imageres.dll,-5302"
    #:   (the icon with resource id 5302).
    icon: ClassVar[str | None] = None

    #: Whether the command only shows when Shift is held down as the menu opens, the way "Copy as path" did before
    #:   Windows 11: for a command that's seldom wanted, or one that's best not clicked by mistake.
    shift_only: ClassVar[bool] = False

    #: Explorer starts a command once for every selected item. With collect on, those starts are gathered back into a
    #:   single run with every selected path; with it off, each item gets a run of its own.
    collect: ClassVar[bool] = True

    def __init_subclass__(cls, **kwargs: Any) -> None:  # ruff: ignore[any-type] - whatever a subclass passes on
        super().__init_subclass__(**kwargs)
        if "id" not in cls.__dict__:
            cls.id = cls.__name__.lower()

        # targets = (Target.FILES), without its comma, is an easy slip, as is file_types = (".jpg"), and a list is as
        #   natural as a tuple
        cls.targets = _as_tuple(cls.targets, Target)
        cls.file_types = _as_tuple(cls.file_types, str)
        if isinstance(cls.file_types, tuple) and all(isinstance(file_type, str) for file_type in cls.file_types):
            cls.file_types = tuple(f".{file_type.lstrip('.').lower()}" for file_type in cls.file_types)

    def run(self, paths: list[Path]) -> None:
        """
        Do the command's work.

        Raise CommandError to tell the user about a problem without a traceback. Anything else raised is shown too,
            and logged with its traceback.

        Args:
            paths: The selected items that the command's targets match, in the order Explorer sorts their names in, or
                for Target.BACKGROUND, the folder whose background was right-clicked. Go by these for the folder it was
                run in, not by the working directory, which is System32.
        """
        raise NotImplementedError


def _as_tuple(value: Any, single: type) -> Any:  # ruff: ignore[any-type] - checked when the plugin is loaded
    """A lone value, or a list of them, as a tuple. Anything else is left as it is, for the checks to find"""
    if isinstance(value, single):
        return (value,)

    return tuple(value) if isinstance(value, list) else value


# Separator and Submenu are written out by hand, rather than as dataclasses, since every process the menu starts imports
#   this module, most of them only to hand a path to another, and importing dataclasses would slow each one down


class Separator:
    """A line across the menu, between the items before it and the items after it"""

    __slots__ = ()

    def __repr__(self) -> str:
        return "Separator()"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Separator)

    def __hash__(self) -> int:
        return hash(Separator)


class Submenu:
    """A menu inside the Python submenu, which opens from an item called title"""

    __slots__ = ("icon", "items", "title")

    def __init__(self, title: str, items: Iterable[MenuItem], icon: str | None = None) -> None:
        """
        Make a submenu.

        Args:
            title: The text of the item it opens from.
            items: What's in it: commands, separators, and submenus of its own.
            icon: The item's icon, if it has one, given the way a Command's is.
        """
        self.title = title
        self.items = tuple(items)
        self.icon = icon

    def __repr__(self) -> str:
        icon = f", icon={self.icon!r}" if self.icon else ""
        return f"Submenu({self.title!r}, {list(self.items)!r}{icon})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Submenu):
            return False

        return (self.title, self.items, self.icon) == (other.title, other.items, other.icon)

    def __hash__(self) -> int:
        return hash((self.title, self.items, self.icon))


#: What a plugin's menu is made of
MenuItem = type[Command] | Separator | Submenu
