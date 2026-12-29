"""
Reading the menu Explorer builds for some items, as a right-click would show it.

This asks the shell for the same IContextMenu Explorer uses, so what comes back is what Explorer would show: the Python
    submenu, and every other verb and shell extension's items, with their separators and submenus as they really come
    out. Shell extensions load into this process to build it, just as they do into Explorer.
"""

from __future__ import annotations

import contextlib
import ctypes
import os

from ctypes import POINTER, byref, c_void_p, wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from contextmenuhelper._com import GUID, Interface, apartment, co_task_mem_free, shell32

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

_IID_ISHELL_FOLDER = GUID.parse("000214e6-0000-0000-c000-000000000046")
_IID_ICONTEXT_MENU = GUID.parse("000214e4-0000-0000-c000-000000000046")
_IID_ICONTEXT_MENU2 = GUID.parse("000214f4-0000-0000-c000-000000000046")
_IID_ICONTEXT_MENU3 = GUID.parse("bcfce0a0-ec17-11d0-8d10-00a0c90f2719")

# Indexes into vtables, after IUnknown's three methods
_GET_UI_OBJECT_OF = 10  # IShellFolder
_QUERY_CONTEXT_MENU = 3  # IContextMenu
_HANDLE_MENU_MSG = 6  # IContextMenu2
_HANDLE_MENU_MSG2 = 7  # IContextMenu3

_CMF_NORMAL = 0x0
_CMF_EXTENDEDVERBS = 0x100  # Shift is held down, so the verbs that only show then are in the menu too
_WM_INITMENUPOPUP = 0x0117
_MIIM_SUBMENU = 0x4
_MIIM_STRING = 0x40
_MIIM_BITMAP = 0x80
_MIIM_FTYPE = 0x100
_MFT_SEPARATOR = 0x800

shell32.SHParseDisplayName.argtypes = (wintypes.LPCWSTR, c_void_p, POINTER(c_void_p), wintypes.ULONG, c_void_p)
shell32.SHBindToParent.argtypes = (c_void_p, POINTER(GUID), POINTER(c_void_p), POINTER(c_void_p))

_find_last_id = ctypes.WinDLL("shell32").ILFindLastID  # It returns a pointer into its argument, not an HRESULT
_find_last_id.argtypes = (c_void_p,)
_find_last_id.restype = c_void_p


class _MENUITEMINFOW(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.UINT),
        ("fMask", wintypes.UINT),
        ("fType", wintypes.UINT),
        ("fState", wintypes.UINT),
        ("wID", wintypes.UINT),
        ("hSubMenu", wintypes.HMENU),
        ("hbmpChecked", wintypes.HBITMAP),
        ("hbmpUnchecked", wintypes.HBITMAP),
        ("dwItemData", ctypes.c_size_t),
        ("dwTypeData", wintypes.LPWSTR),
        ("cch", wintypes.UINT),
        ("hbmpItem", wintypes.HBITMAP),
    )


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.CreatePopupMenu.argtypes = ()
_user32.CreatePopupMenu.restype = wintypes.HMENU
_user32.DestroyMenu.argtypes = (wintypes.HMENU,)
_user32.DestroyMenu.restype = wintypes.BOOL
_user32.GetMenuItemCount.argtypes = (wintypes.HMENU,)
_user32.GetMenuItemCount.restype = ctypes.c_int
_user32.GetMenuItemInfoW.argtypes = (wintypes.HMENU, wintypes.UINT, wintypes.BOOL, POINTER(_MENUITEMINFOW))
_user32.GetMenuItemInfoW.restype = wintypes.BOOL


@dataclass(frozen=True)
class Line:
    """A line in a menu: a separator, or an item, which may have an icon, and may open a submenu"""

    text: str = ""
    submenu: tuple[Line, ...] = ()
    separator: bool = False
    icon: bool = False


SEPARATOR = Line(separator=True)


def context_menu(paths: Sequence[str | os.PathLike[str]], *, shift: bool = False) -> tuple[Line, ...]:
    """
    The menu Explorer shows when these items are right-clicked together.

    Args:
        paths: The items. They have to be in the same folder, as the items in a selection in Explorer are.
        shift: Whether Shift is held down, which adds the commands that only show then.

    Returns:
        The menu's lines.

    Raises:
        ValueError: If there are no items, or they aren't all in the same folder.
    """
    # Not resolve(), which would swap a link for its target
    items = [Path(os.path.abspath(path)) for path in paths]  # ruff: ignore[os-path-abspath]
    # A drive, which has no name, isn't in a folder on disk, but Explorer has them all together in This PC
    folders = {os.path.normcase(item.parent) if item.name else "This PC" for item in items}
    if len(folders) != 1:
        raise ValueError("The items have to be in the same folder, as a selection in Explorer is")

    with apartment(), contextlib.ExitStack() as stack:
        pidls = []
        for item in items:
            pidl = c_void_p()
            shell32.SHParseDisplayName(str(item), None, byref(pidl), 0, None)
            stack.callback(co_task_mem_free, pidl)
            pidls.append(pidl)

        # Each item's own ID, relative to the folder they're all in, which points into its whole ID list above
        children = (c_void_p * len(pidls))(*map(_find_last_id, pidls))
        folder = stack.enter_context(Interface())
        shell32.SHBindToParent(pidls[0], byref(_IID_ISHELL_FOLDER), byref(folder.pointer), None)
        handler = stack.enter_context(Interface())
        folder.call(
            _GET_UI_OBJECT_OF,
            (wintypes.HWND, wintypes.UINT, POINTER(c_void_p), POINTER(GUID), c_void_p, POINTER(c_void_p)),
            None,
            len(items),
            children,
            byref(_IID_ICONTEXT_MENU),
            None,
            byref(handler.pointer),
        )
        menu = _user32.CreatePopupMenu()
        stack.callback(_user32.DestroyMenu, menu)
        handler.call(
            _QUERY_CONTEXT_MENU,
            (wintypes.HMENU, wintypes.UINT, wintypes.UINT, wintypes.UINT, wintypes.UINT),
            menu,
            0,
            1,
            0x7FFF,
            _CMF_EXTENDEDVERBS if shift else _CMF_NORMAL,
        )
        popup = _Popups(handler)
        stack.callback(popup.release)
        return _lines(menu, popup)


def render(lines: Iterable[Line], indent: str = "") -> list[str]:
    """Some menu lines as text, one per line: submenus indented under their items, and items with an icon marked *"""
    text: list[str] = []
    for line in lines:
        if line.separator:
            text.append(f"{indent}-----")
            continue

        mark = "* " if line.icon else "  "
        text.append(f"{indent}{mark}{line.text} >" if line.submenu else f"{indent}{mark}{line.text}")
        text += render(line.submenu, f"{indent}  ")

    return text


class _Popups:
    """Fills submenus that are built as they open, by telling the menu's handler they're opening"""

    __slots__ = ("_handler", "_index")

    def __init__(self, handler: Interface) -> None:
        self._handler = handler.query(_IID_ICONTEXT_MENU3)
        self._index = _HANDLE_MENU_MSG2
        if self._handler is None:
            self._handler = handler.query(_IID_ICONTEXT_MENU2)
            self._index = _HANDLE_MENU_MSG

    def open(self, submenu: int, position: int) -> None:
        """Tell the handler a submenu is opening, as Explorer would"""
        message = (wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        with contextlib.suppress(OSError):  # A handler that doesn't build its submenus this way says so
            if self._handler is None:
                return

            if self._index == _HANDLE_MENU_MSG2:
                self._handler.call(self._index, (*message, c_void_p), _WM_INITMENUPOPUP, submenu, position, None)
            else:
                self._handler.call(self._index, message, _WM_INITMENUPOPUP, submenu, position)

    def release(self) -> None:
        if self._handler is not None:
            self._handler.release()


def _lines(menu: int, popups: _Popups) -> tuple[Line, ...]:
    """A menu's lines, opening each submenu to read its own"""
    lines: list[Line] = []
    for position in range(_user32.GetMenuItemCount(menu)):
        info = _MENUITEMINFOW(
            cbSize=ctypes.sizeof(_MENUITEMINFOW), fMask=_MIIM_FTYPE | _MIIM_SUBMENU | _MIIM_STRING | _MIIM_BITMAP,
        )
        if not _user32.GetMenuItemInfoW(menu, position, True, byref(info)):  # ruff: ignore[boolean-positional-value-in-call] - Win32's BOOL
            continue

        if info.fType & _MFT_SEPARATOR:
            lines.append(SEPARATOR)
            continue

        text = ctypes.create_unicode_buffer(info.cch + 1)
        info.dwTypeData = ctypes.cast(text, wintypes.LPWSTR)
        info.cch = len(text)
        _user32.GetMenuItemInfoW(menu, position, True, byref(info))  # ruff: ignore[boolean-positional-value-in-call] - Win32's BOOL
        submenu: tuple[Line, ...] = ()
        if info.hSubMenu:
            popups.open(info.hSubMenu, position)
            submenu = _lines(info.hSubMenu, popups)

        # An icon is a bitmap on the item, or a callback that draws one as the menu opens
        lines.append(Line(_without_accelerator(text.value), submenu, icon=bool(info.hbmpItem)))

    return tuple(lines)


def _without_accelerator(text: str) -> str:
    """A menu item's text without the & that marks its keyboard shortcut, keeping any && as an &"""
    return "&".join(part.replace("&", "") for part in text.split("&&"))
