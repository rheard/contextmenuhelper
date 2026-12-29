from __future__ import annotations

import ctypes

from ctypes import wintypes

from contextmenuhelper._com import GUID, Implementation, Interface  # ruff: ignore[import-private-name]

THIS = GUID.parse("01e18d10-4d8b-11d2-855d-006008059367")
IUNKNOWN = GUID.parse("00000000-0000-0000-c000-000000000046")
ANOTHER = GUID.parse("43826d1e-e718-42ee-bc55-a1e261c37bfe")


def test_an_object_with_its_methods_in_python():
    """Called as Windows would call it: through its vtable, where its own methods come after IUnknown's three"""
    called_with = []

    def method(_this: int, number: int) -> int:
        called_with.append(number)
        return 0

    implementation = Implementation(THIS, ((wintypes.DWORD,), method))
    interface = Interface()
    interface.pointer = ctypes.c_void_p(implementation.pointer.value)
    interface.call(3, (wintypes.DWORD,), 42)
    assert called_with == [42]

    for iid in (THIS, IUNKNOWN):
        found = interface.query(iid)
        assert found.pointer.value == implementation.pointer.value
        found.release()

    assert interface.query(ANOTHER) is None
