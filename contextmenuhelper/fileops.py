"""
Moving, copying, renaming and deleting with Explorer's own copy engine, IFileOperation.

Everything queued on a FileOperation runs together when perform() is called: under one progress dialog, with the same
    "Replace or Skip" and error dialogs Explorer shows. It talks to COM through ctypes, so it needs nothing beyond
    Windows itself.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import functools
import os
import stat

from ctypes import POINTER, byref, c_void_p, wintypes
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING

from contextmenuhelper._com import GUID, Implementation, Interface, apartment, co_task_mem_free, ole32, shell32

if TYPE_CHECKING:
    from typing import Self

# Operation flags, from shellapi.h and shobjidl_core.h
FOF_SILENT = 0x0004  # No progress dialog
FOF_NOCONFIRMATION = 0x0010  # Answer every question "Yes to all", which replaces a file on a clash of names
FOF_ALLOWUNDO = 0x0040  # Keep what Undo needs, and delete to the Recycle Bin
FOF_NOCONFIRMMKDIR = 0x0200  # Make any folder that's needed without asking
FOF_NOERRORUI = 0x0400  # No error dialogs
FOFX_ADDUNDORECORD = 0x20000000  # Add an undo record for the operation, for Explorer's Undo (Ctrl+Z) to use

#: What Explorer does: progress, questions and errors all shown, with an undo record
DEFAULT_FLAGS = FOF_ALLOWUNDO | FOF_NOCONFIRMMKDIR | FOFX_ADDUNDORECORD

#: No dialogs at all, for tests and scripts. Every question is answered "yes", so a clash of names replaces the file
NO_UI = FOF_SILENT | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR

# What PerformOperations fails with when the user cancels: HRESULT_FROM_WIN32(ERROR_CANCELLED) and
#   COPYENGINE_E_USER_CANCELLED
_CANCELLED = frozenset({0x800704C7, 0x80270000})

# Indexes into IFileOperation's vtable, in the order shobjidl_core.h declares its methods, after IUnknown's three
_SET_OPERATION_FLAGS = 5
_RENAME_ITEM = 12
_MOVE_ITEM = 14
_COPY_ITEM = 16
_DELETE_ITEM = 18
_PERFORM_OPERATIONS = 21
_GET_ANY_OPERATIONS_ABORTED = 22

# IKnownFolderManager::GetFolderIds, after IUnknown's three, FolderIdFromCsidl and FolderIdToCsidl
_GET_FOLDER_IDS = 5
_KF_FLAG_DONT_VERIFY = 0x4000  # Where a known folder belongs, without going to look for it there

# IBindCtx::RegisterObjectParam, after IUnknown's three and six more, and the name the shell looks for bind data under
_REGISTER_OBJECT_PARAM = 9
_STR_FILE_SYS_BIND_DATA = "File System Bind Data"

# What Windows won't have in a name, beyond a dot or a space at the end of it
_NOT_IN_NAMES = frozenset('<>:"/\\|?*').union(map(chr, range(32)))

_CLSCTX_ALL = 0x17
_CLSID_FILE_OPERATION = GUID.parse("3ad05575-8857-4850-9277-11b85bdb8e09")
_IID_IFILE_OPERATION = GUID.parse("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")
_IID_ISHELL_ITEM = GUID.parse("43826d1e-e718-42ee-bc55-a1e261c37bfe")
_IID_IFILE_SYSTEM_BIND_DATA = GUID.parse("01e18d10-4d8b-11d2-855d-006008059367")
_CLSID_KNOWN_FOLDER_MANAGER = GUID.parse("4df0c730-df9d-4ae3-9153-aa6b82e9795a")
_IID_IKNOWN_FOLDER_MANAGER = GUID.parse("8be2d872-86aa-4d47-b776-32cca40c7018")

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.FindFirstFileW.argtypes = (wintypes.LPCWSTR, POINTER(wintypes.WIN32_FIND_DATAW))
_kernel32.FindFirstFileW.restype = wintypes.HANDLE
_kernel32.FindClose.argtypes = (wintypes.HANDLE,)
ole32.CoCreateInstance.argtypes = (POINTER(GUID), c_void_p, wintypes.DWORD, POINTER(GUID), POINTER(c_void_p))
ole32.CreateBindCtx.argtypes = (wintypes.DWORD, POINTER(c_void_p))
shell32.SHCreateItemFromParsingName.argtypes = (wintypes.LPCWSTR, c_void_p, POINTER(GUID), POINTER(c_void_p))
shell32.SHCreateItemFromRelativeName.argtypes = (
    c_void_p, wintypes.LPCWSTR, c_void_p, POINTER(GUID), POINTER(c_void_p),
)
shell32.SHGetKnownFolderPath.argtypes = (POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, POINTER(wintypes.LPWSTR))


def is_special_folder(path: str | os.PathLike[str]) -> bool:
    r"""
    Whether a folder is one of Windows' own, or holds one, so that no command should empty it out or remove it.

    Windows' own are its known folders: the user's profile and what's in it, like Desktop, Documents, Downloads and
        AppData's folders, wherever they've been moved to, C:\Users and Public, the Windows folder, Program Files,
        ProgramData, and any an app has registered. A folder holding one counts too, like AppData itself, or a D:\Data
        that Documents was moved into. A folder is looked for where it really is, so reaching it by its 8.3 short name,
        or through a junction or a subst drive, doesn't hide it.

    Returns:
        Whether the folder is, or holds, one of Windows' known folders.
    """
    # Not abspath() alone, which takes the path at its word
    folders = {os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.realpath(path))}  # ruff: ignore[os-path-abspath]
    return any(
        known == folder or known.startswith(folder.rstrip(os.sep) + os.sep)
        for folder in folders
        for known in _known_folders()
    )


def unusable_name(path: str | os.PathLike[str]) -> str | None:
    r"""
    Find a name in a path that ends in a dot or a space, which Windows can't work with.

    Windows drops a dot or a space from the end of every name in a path, so it would quietly work on whatever has the
        name without them instead: delete "notes." and it deletes "notes", or empty "Data.\Foo" and it empties
        "Data\Foo". A name like that can still turn up, from WSL, or from a share on a Linux or Mac server.

    Returns:
        The first such name, or None if the path hasn't got one.
    """
    pure = PureWindowsPath(path)
    names = (part for part in pure.parts if part not in {pure.anchor, ".."})  # pathlib has already dropped any "."
    return next((name for name in names if name.endswith((".", " "))), None)


@functools.cache
def _known_folders() -> frozenset[str]:
    """Where each of Windows' known folders is, for this user on this machine, that's a folder on disk at all"""
    folders = set()
    with apartment(), Interface() as manager:
        ole32.CoCreateInstance(
            byref(_CLSID_KNOWN_FOLDER_MANAGER),
            None,
            _CLSCTX_ALL,
            byref(_IID_IKNOWN_FOLDER_MANAGER),
            byref(manager.pointer),
        )
        ids, count = POINTER(GUID)(), wintypes.UINT()
        manager.call(_GET_FOLDER_IDS, (POINTER(POINTER(GUID)), POINTER(wintypes.UINT)), byref(ids), byref(count))
        try:
            for index in range(count.value):
                path = wintypes.LPWSTR()
                try:
                    shell32.SHGetKnownFolderPath(byref(ids[index]), _KF_FLAG_DONT_VERIFY, None, byref(path))
                except OSError:  # One that's only virtual, like Control Panel
                    continue
                else:
                    folders.add(os.path.normcase(path.value))
                finally:
                    co_task_mem_free(ctypes.cast(path, c_void_p))
        finally:
            co_task_mem_free(ctypes.cast(ids, c_void_p))

    return frozenset(folders)


def _usable(path: str | os.PathLike[str]) -> None:
    """Raise OSError if a name in a path ends in a dot or a space, as unusable_name() explains"""
    name = unusable_name(path)
    if name:
        message = f'Windows can\'t work with a name that ends in a dot or a space, like "{name}"'
        raise OSError(errno.EINVAL, message, os.fspath(path))


def _new_name(name: str | None) -> str | None:
    """A new name for an item, checked: one Windows would change, or refuse, raises OSError"""
    if name is not None and (not name or name.endswith((".", " ")) or not _NOT_IN_NAMES.isdisjoint(name)):
        raise OSError(errno.EINVAL, "Windows can't use that as a name, or would change it", name)

    return name


def _absolute(path: str | os.PathLike[str]) -> Path:
    """The absolute form of a path"""
    return Path(os.path.abspath(path))  # ruff: ignore[os-path-abspath] - resolve() would swap a link for its target


def _shell_item(path: str | os.PathLike[str], context: c_void_p | None = None) -> Interface:
    """
    An IShellItem for a path.

    Args:
        path: The path.
        context: A bind context from _Foretold, if there's nothing there yet.

    Returns:
        The item, for the caller to release.
    """
    _usable(path)
    item = Interface()
    shell32.SHCreateItemFromParsingName(str(_absolute(path)), context, byref(_IID_ISHELL_ITEM), byref(item.pointer))
    return item


def _look_up(path: Path) -> wintypes.WIN32_FIND_DATAW:
    """What Windows has on something: its attributes, dates and size. If it isn't there, that's an OSError"""
    found = wintypes.WIN32_FIND_DATAW()
    handle = _kernel32.FindFirstFileW(str(path), byref(found))
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())

    _kernel32.FindClose(handle)
    return found


class _Foretold(Interface):
    """
    A bind context that tells the shell what's at a path, to make a shell item for something that isn't there yet.

    The shell would look for it, and fail. But when the bind context that comes with a path holds an
        IFileSystemBindData, it takes that one's word for it instead.
    """

    __slots__ = ("_bind_data", "told")

    def __init__(self) -> None:
        super().__init__()
        self.told = wintypes.WIN32_FIND_DATAW()

        def set_find_data(_this: int, _data: ctypes._Pointer[wintypes.WIN32_FIND_DATAW]) -> int:
            return 0

        def get_find_data(_this: int, data: ctypes._Pointer[wintypes.WIN32_FIND_DATAW]) -> int:
            data[0] = self.told
            return 0

        argtypes = (POINTER(wintypes.WIN32_FIND_DATAW),)
        self._bind_data = Implementation(
            _IID_IFILE_SYSTEM_BIND_DATA, (argtypes, set_find_data), (argtypes, get_find_data),
        )
        ole32.CreateBindCtx(0, byref(self.pointer))
        register_argtypes = (wintypes.LPCWSTR, c_void_p)
        self.call(_REGISTER_OBJECT_PARAM, register_argtypes, _STR_FILE_SYS_BIND_DATA, self._bind_data.pointer)


class FileOperation:
    """
    A batch of operations for Explorer's copy engine.

    Queue operations with move(), copy(), rename() and delete(), then run them all with perform(). Use it as a context
        manager, on one thread: COM is set up for that thread on the way in, and taken down on the way out.

    They run in the order they're queued in. Give every path as it is now, even when something queued before it will
        have moved it by then, like a file in a folder that's being renamed.

    One Undo takes them all back, in the order they were done in rather than backwards, except that any whose item isn't
        where it was put wait until last. That matters for a renamed folder with things moved out of it: if it's still
        there, Undo gives it its old name back first, and then has to make another one to put those things back in.

    Explorer merges a folder into one of the same name without asking, as long as moving, or copying, is all there is to
        do. Among operations of more than one kind, it asks. So to rename something along with moving other things, move
        it too: to the folder it's already in, under its new name.
    """

    __slots__ = ("_exit", "_folders", "_foretold", "_moved", "_operation", "flags", "queued")

    def __init__(self, flags: int = DEFAULT_FLAGS) -> None:
        """
        Start an empty batch.

        Args:
            flags: The operation flags, which decide what dialogs are shown and what Undo can take back.
        """
        self.flags = flags
        self.queued = 0
        self._operation: Interface | None = None
        self._folders: dict[str, Interface] = {}  # The folders items are in and go to, often the same for every item
        self._moved: dict[str, Path] = {}  # Where everything queued to be moved or renamed will be, by where it is now
        self._foretold: _Foretold | None = None
        self._exit = contextlib.ExitStack()

    def __enter__(self) -> Self:
        with contextlib.ExitStack() as stack:
            stack.enter_context(apartment())
            operation = stack.enter_context(Interface())
            ole32.CoCreateInstance(
                byref(_CLSID_FILE_OPERATION), None, _CLSCTX_ALL, byref(_IID_IFILE_OPERATION), byref(operation.pointer),
            )
            operation.call(_SET_OPERATION_FLAGS, (wintypes.DWORD,), self.flags)
            self._operation = operation
            self._exit = stack.pop_all()

        return self

    def __exit__(self, *exc_info: object) -> None:
        self._operation = None
        self._folders.clear()
        self._moved.clear()
        self._exit.close()
        self._foretold = None  # Only now that the shell has let go of it

    def move(self, item: str | os.PathLike[str], folder: str | os.PathLike[str], name: str | None = None) -> None:
        """Queue moving item into folder, under a new name if one is given"""
        self._queue_transfer(_MOVE_ITEM, item, folder, name)
        path = _absolute(item)
        name = name or self._by_then(path).name
        self._moved[os.path.normcase(path)] = self._by_then(_absolute(folder)) / name

    def copy(self, item: str | os.PathLike[str], folder: str | os.PathLike[str], name: str | None = None) -> None:
        """Queue copying item into folder, under a new name if one is given"""
        self._queue_transfer(_COPY_ITEM, item, folder, name)

    def rename(self, item: str | os.PathLike[str], name: str) -> None:
        """Queue giving item a new name, in the same folder"""
        operation = self._interface()
        name = _new_name(name)
        with self._item(item) as shell_item:
            operation.call(_RENAME_ITEM, (c_void_p, wintypes.LPCWSTR, c_void_p), shell_item.pointer, name, None)

        self.queued += 1
        path = _absolute(item)
        self._moved[os.path.normcase(path)] = self._by_then(path).with_name(name)

    def delete(self, item: str | os.PathLike[str]) -> None:
        """Queue deleting item: to the Recycle Bin, unless FOF_ALLOWUNDO is left out of the flags"""
        operation = self._interface()
        with self._item(item) as shell_item:
            operation.call(_DELETE_ITEM, (c_void_p, c_void_p), shell_item.pointer, None)

        self.queued += 1

    def perform(self) -> bool:
        """
        Run everything queued so far, with whatever dialogs the flags allow.

        Returns:
            False if the user cancelled, or Windows stopped anything before it finished.

        Raises:
            OSError: If the copy engine failed outright.
        """
        if not self.queued:
            return True

        operation = self._interface()
        self.queued = 0
        self._moved.clear()  # After this, everything is where it is
        try:
            operation.call(_PERFORM_OPERATIONS, ())
        except OSError as exc:
            if exc.winerror is not None and (exc.winerror & 0xFFFFFFFF) in _CANCELLED:
                return False

            raise

        aborted = wintypes.BOOL()
        operation.call(_GET_ANY_OPERATIONS_ABORTED, (POINTER(wintypes.BOOL),), byref(aborted))
        return not aborted.value

    def _interface(self) -> Interface:
        if self._operation is None:
            raise RuntimeError("A FileOperation only works inside its with block")

        return self._operation

    def _item(self, path: str | os.PathLike[str]) -> Interface:
        """
        An IShellItem for something to work on, found by its name in the folder it's in.

        The shell takes over 2 ms to find a whole path, and under 0.2 ms to find a name in a folder it already has. With
            a few thousand files to queue, that's the difference between seconds with nothing to show and hardly any.

        Returns:
            The item, for the caller to release.
        """
        _usable(path)
        path = _absolute(path)
        if not path.name:  # The root of a drive, which isn't in a folder
            return _shell_item(path)

        by_then = self._by_then(path)
        moved = by_then != path
        folder = self._folder_at(by_then.parent, foretell=moved).pointer
        context = self._foretell(by_then.name, _look_up(path)) if moved else None
        item = Interface()
        shell32.SHCreateItemFromRelativeName(
            folder, by_then.name, context, byref(_IID_ISHELL_ITEM), byref(item.pointer),
        )
        return item

    def _folder(self, folder: str | os.PathLike[str]) -> Interface:
        """The IShellItem for a folder that items go to"""
        _usable(folder)  # Before looking in the cache, where "Data." would find "Data"
        path = _absolute(folder)
        by_then = self._by_then(path)
        return self._folder_at(by_then, foretell=by_then != path)

    def _folder_at(self, path: Path, *, foretell: bool) -> Interface:
        """The IShellItem for a folder, made once for however many items are in it or go to it"""
        key = os.path.normcase(path)
        if key not in self._folders:
            context = None
            if foretell:
                a_folder = wintypes.WIN32_FIND_DATAW(dwFileAttributes=stat.FILE_ATTRIBUTE_DIRECTORY)
                context = self._foretell(path.name, a_folder)

            self._folders[key] = self._exit.enter_context(_shell_item(path, context))

        return self._folders[key]

    def _foretell(self, name: str, found: wintypes.WIN32_FIND_DATAW) -> c_void_p:
        """The bind context for making a shell item of something that will be called name, and is otherwise as found"""
        if self._foretold is None:
            self._foretold = self._exit.enter_context(_Foretold())

        found.cFileName = name
        found.cAlternateFileName = ""  # Its 8.3 name, which may be another by then
        self._foretold.told = found
        return self._foretold.pointer

    def _by_then(self, path: Path) -> Path:
        """Where something will be once everything queued so far has run"""
        moved = os.path.normcase(path)  # Which leaves it the same length
        while moved:
            if moved in self._moved:
                return self._moved[moved] / str(path)[len(moved) + 1:]

            moved = moved.rpartition(os.sep)[0]

        return path

    def _queue_transfer(
        self, method: int, item: str | os.PathLike[str], folder: str | os.PathLike[str], name: str | None,
    ) -> None:
        operation = self._interface()
        name = _new_name(name)
        destination = self._folder(folder)
        with self._item(item) as shell_item:
            operation.call(
                method,
                (c_void_p, c_void_p, wintypes.LPCWSTR, c_void_p),
                shell_item.pointer,
                destination.pointer,
                name,
                None,
            )

        self.queued += 1
