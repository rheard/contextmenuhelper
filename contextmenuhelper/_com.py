"""
The bits of COM contextmenuhelper uses, through ctypes.

That's GUIDs, calling an interface's methods by their place in its vtable, having Windows call Python's the same way,
    and setting COM up for a thread, which is enough to drive the shell's objects without pywin32 or comtypes.
"""

from __future__ import annotations

import contextlib
import ctypes
import uuid

from ctypes import POINTER, WINFUNCTYPE, byref, c_void_p, wintypes
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from typing import Self

# IUnknown's methods come first in every vtable: QueryInterface, AddRef, Release
_QUERY_INTERFACE = 0
_RELEASE = 2

_E_NOINTERFACE = 0x80004002

_COINIT_APARTMENTTHREADED = 0x2  # The shell's objects want a single-threaded apartment
_COINIT_DISABLE_OLE1DDE = 0x4

# OleDLL turns a failing HRESULT into an OSError
ole32 = ctypes.OleDLL("ole32")
ole32.CoInitializeEx.argtypes = (c_void_p, wintypes.DWORD)
shell32 = ctypes.OleDLL("shell32")

_ole32_void = ctypes.WinDLL("ole32")
_co_uninitialize = _ole32_void.CoUninitialize
_co_uninitialize.argtypes = ()
_co_uninitialize.restype = None
co_task_mem_free = _ole32_void.CoTaskMemFree
co_task_mem_free.argtypes = (c_void_p,)
co_task_mem_free.restype = None


class GUID(ctypes.Structure):
    """A GUID, as COM passes them"""

    _fields_ = (
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    )

    @classmethod
    def parse(cls, text: str) -> GUID:
        """A GUID from its usual text form"""
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


_IID_IUNKNOWN = GUID.parse("00000000-0000-0000-c000-000000000046")


class Interface:
    """
    A COM interface pointer, whose methods are called through its vtable, by index.

    It starts out null, for a function to fill in through byref(interface.pointer).
    """

    __slots__ = ("pointer",)

    def __init__(self) -> None:
        self.pointer = c_void_p()

    def call(self, index: int, argtypes: tuple[Any, ...], *args: Any) -> int:  # ruff: ignore[any-type] - whatever ctypes takes
        """Call the method at index in the vtable. A failing HRESULT raises OSError"""
        vtable = ctypes.cast(self.pointer, POINTER(POINTER(c_void_p))).contents
        method = WINFUNCTYPE(ctypes.HRESULT, c_void_p, *argtypes)(vtable[index])
        return method(self.pointer, *args)

    def query(self, iid: GUID) -> Interface | None:
        """Another of the object's interfaces, or None if it hasn't got that one"""
        other = Interface()
        try:
            self.call(_QUERY_INTERFACE, (POINTER(GUID), POINTER(c_void_p)), byref(iid), byref(other.pointer))
        except OSError:
            return None

        return other

    def release(self) -> None:
        """Let go of the interface"""
        if self.pointer:
            vtable = ctypes.cast(self.pointer, POINTER(POINTER(c_void_p))).contents
            WINFUNCTYPE(wintypes.ULONG, c_void_p)(vtable[_RELEASE])(self.pointer)
            self.pointer = c_void_p()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()


class Implementation:
    """
    A COM object with its methods in Python, for Windows to call: the other way around from Interface.

    It doesn't count the references to it, so it has to be kept for as long as Windows has one.
    """

    __slots__ = ("_methods", "_object", "_vtable", "pointer")

    def __init__(self, iid: GUID, *methods: tuple[tuple[Any, ...], Callable[..., int]]) -> None:
        """
        Make the object.

        Args:
            iid: The interface it implements.
            methods: The interface's own methods, in the order of its vtable. Each is its argument types, and a function
                that's called with the object's address and the arguments, and returns an HRESULT.
        """
        known = {bytes(_IID_IUNKNOWN), bytes(iid)}

        def query_interface(this: int, wanted: ctypes._Pointer[GUID], found: ctypes._Pointer[c_void_p]) -> int:
            found[0] = this if bytes(wanted.contents) in known else None
            return 0 if found[0] else _E_NOINTERFACE

        def count_reference(_this: int) -> int:
            return 1

        iunknown = (((POINTER(GUID), POINTER(c_void_p)), query_interface), ((), count_reference), ((), count_reference))
        self._methods = [
            WINFUNCTYPE(wintypes.DWORD, c_void_p, *argtypes)(method) for argtypes, method in (*iunknown, *methods)
        ]
        self._vtable = (c_void_p * len(self._methods))(*(ctypes.cast(method, c_void_p) for method in self._methods))
        self._object = c_void_p(ctypes.addressof(self._vtable))
        self.pointer = c_void_p(ctypes.addressof(self._object))


@contextlib.contextmanager
def apartment() -> Generator[None]:
    """Set COM up for this thread, as a single-threaded apartment, for the length of a with block"""
    ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED | _COINIT_DISABLE_OLE1DDE)
    try:
        yield
    finally:
        _co_uninitialize()
