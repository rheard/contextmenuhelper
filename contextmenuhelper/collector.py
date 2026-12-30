"""
Gathering the processes Explorer starts for a selection back into one run.

For a command-line verb, Explorer starts one process per selected item, all at once. Each of them calls gather() with
    its own path, which drops the path into a spool folder. The first to take the spool's mutex is the leader: it waits
    until none of the others are still on their way, takes every path in the spool, lets go of the mutex, and runs the
    command once with all of them.

The others wait until their paths have been taken, then exit, so a path is never stranded by a process that gave up on
    it. Paths that turn up once a batch has been taken make up a batch of their own, led by one of their processes,
    which runs alongside the first rather than waiting for it.
"""

from __future__ import annotations

import contextlib
import ctypes
import functools
import os
import re
import sys
import time
import zlib

from ctypes import wintypes
from typing import TYPE_CHECKING

from contextmenuhelper.report import data_dir, logger

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Self

#: How long no new path has to turn up before a batch runs, in seconds, once no process is still on its way. Explorer
#:   starts them one after another, so this only has to outlast the moment between two of them.
QUIET = 0.2

#: How long a batch waits for the next path while there are processes on their way, in seconds. A hundred of them can
#:   keep each other from starting for a second or more. There's a limit to it since some may never bring a path here:
#:   those of another command, clicked right after this one, look just the same.
PATIENCE = 3.0

#: How much earlier than the leader another process can have started and still be from the same click, in seconds
SAME_CLICK = 1.0

#: The longest a batch waits to fill, however steadily paths keep arriving. Explorer starts up to 100 processes for a
#:   selection, which can take several seconds to all arrive on a busy machine.
MAX_WAIT = 30.0

#: Leftovers older than this, in seconds, from processes that crashed while writing or reading the spool are cleared
STALE = 3600.0

_POLL = 0.05

_WAIT_OBJECT_0 = 0x0
_WAIT_ABANDONED = 0x80  # The last holder exited without letting go, which still hands the mutex over
_WAIT_TIMEOUT = 0x102
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_TH32CS_SNAPPROCESS = 0x2


class _ProcessEntry(ctypes.Structure):
    """A PROCESSENTRY32W, which describes a running process"""

    _fields_ = (
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * wintypes.MAX_PATH),
    )


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
_kernel32.ReleaseMutex.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.GetCurrentProcess.argtypes = ()
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL
_kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *(ctypes.POINTER(wintypes.FILETIME),) * 4)
_kernel32.GetProcessTimes.restype = wintypes.BOOL
_kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
_kernel32.CloseHandle.restype = wintypes.BOOL


def gather(
    command_id: str,
    paths: list[str],
    run: Callable[[list[str]], int],
    spool: Path | None = None,
    quiet: float = QUIET,
    patience: float = PATIENCE,
    max_wait: float = MAX_WAIT,
) -> int | None:
    r"""
    Run a command once for all the paths that arrive together.

    Args:
        command_id: The command, which names the spool folder.
        paths: This process's paths.
        run: Runs the command on a batch of paths, in the order Explorer sorts their names in, and returns its exit
            code. Only the leader calls it.
        spool: The spool folder, by default %LOCALAPPDATA%\contextmenuhelper\spool\<command_id>.
        quiet: How long, in seconds, no new path has to turn up before a batch runs, with no process still on its way.
        patience: How long, in seconds, a batch waits for the next path while there are processes on their way.
        max_wait: The longest, in seconds, a batch waits to fill.

    Returns:
        What run returned, if this process led a batch, or None if another process took its paths.
    """
    spool = spool or data_dir() / "spool" / command_id
    spool.mkdir(parents=True, exist_ok=True)
    mine = _drop(spool, paths)
    with _Mutex(_mutex_name(spool)) as mutex:
        while mine.exists():
            if not mutex.acquire(_POLL):
                continue

            try:
                batch = _take(spool, quiet, patience, max_wait)
            finally:
                mutex.release()

            if batch:
                return run(batch)

    return None


def _mutex_name(spool: Path) -> str:
    """The name of a spool's mutex: one per spool folder, in this login session's namespace"""
    return rf"Local\contextmenuhelper-{zlib.crc32(os.path.normcase(spool.absolute()).encode()):08x}"


def _drop(spool: Path, paths: list[str]) -> Path:
    """
    Put this process's paths in the spool, all at once so a reader never sees half of them.

    The name says when the process started, as well as its id, so that its paths are only ever taken while it's still
        the process waiting on them, and not some later process that Windows gave the same id.

    Returns:
        The spool file, which exists until a leader takes it.
    """
    stem = f"{time.time_ns()}-{os.getpid()}-{_started(_kernel32.GetCurrentProcess())}"
    temporary = spool / f"{stem}.tmp"
    # A path a line, since a Windows path can't hold a line break. A name can hold half a surrogate pair, though, which
    #   UTF-8 has no room for without surrogatepass
    temporary.write_text("\n".join(paths), encoding="utf-8", errors="surrogatepass")
    dropped = spool / f"{stem}.paths"
    temporary.replace(dropped)
    return dropped


def _take(spool: Path, quiet: float, patience: float, max_wait: float) -> list[str]:
    """
    Wait until no more paths are on their way, then take every path waiting in the spool.

    Returns:
        The paths, in the order Explorer sorts their names in: none if nothing was waiting.
    """
    _sweep(spool)
    start = last_arrival = time.monotonic()
    seen: set[str] = set()
    while True:
        waiting = {entry.name for entry in os.scandir(spool) if entry.name.endswith(".paths")}
        if not waiting:
            return []

        now = time.monotonic()
        if waiting - seen:
            seen |= waiting
            last_arrival = now

        lull = now - last_arrival
        if now - start >= max_wait or lull >= patience or (lull >= quiet and not _on_their_way(waiting)):
            break

        time.sleep(_POLL)

    batch: list[str] = []
    for name in sorted(waiting):  # By the time they were dropped
        dropped = spool / name
        taken = dropped.with_suffix(".taken")
        try:
            # Taking it is what lets the process that dropped it go, so that's last: if it can't be read, say, that
            #   process still has it, and leads a batch of its own with it once it can be
            # Not splitlines(), which also splits at characters a name can hold, like U+2028
            paths = dropped.read_text(encoding="utf-8", errors="surrogatepass").split("\n")
            waiting_on_it = _waiting(name)
            dropped.replace(taken)
        except OSError:
            logger(__name__).exception("Couldn't take %s", dropped)
            continue

        with contextlib.suppress(OSError):
            taken.unlink()

        if waiting_on_it:
            batch += paths
        else:
            # The process that dropped them was killed before anyone took them. Running a command on paths someone
            #   chose some other time would be a nasty surprise, so they're dropped instead.
            logger(__name__).warning("Dropping paths left behind by a process that's gone: %s", paths)

    # The processes start in no particular order, so the paths are put in Explorer's: by name, with numbers by value
    shlwapi = ctypes.WinDLL("shlwapi")
    shlwapi.StrCmpLogicalW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    shlwapi.StrCmpLogicalW.restype = ctypes.c_int
    return sorted(batch, key=functools.cmp_to_key(shlwapi.StrCmpLogicalW))


def _on_their_way(arrived: set[str]) -> bool:
    """
    See whether Explorer has started processes for this selection that are still on their way here.

    Args:
        arrived: The names of the spool files that are there already.

    Returns:
        Whether there are any: processes started along with this one that haven't dropped their paths.
    """
    processes = _processes()

    def launched(pid: int) -> int:
        """The process Explorer started. A virtual environment's pythonw.exe starts the real one, and waits for it"""
        return processes[pid][0] if sys.prefix != sys.base_prefix and pid in processes else pid

    this = launched(os.getpid())
    here = {launched(int(pid)) for pid in re.findall(r"-(\d+)-", " ".join(arrived))}
    since = _started_at(this) - SAME_CLICK * 10**7
    # The others have the same parent as this one, and run the same program
    others = [pid for pid, about in processes.items() if about == processes.get(this) and pid not in here]
    return any(_started_at(pid) > since for pid in others)


def _processes() -> dict[int, tuple[int, str]]:
    """Every running process, by its id: the id of its parent, and the file name of its program"""
    processes = {}
    entry = _ProcessEntry(dwSize=ctypes.sizeof(_ProcessEntry))
    snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    more = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        processes[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
        more = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))

    _kernel32.CloseHandle(snapshot)
    return processes


def _waiting(name: str) -> bool:
    """Whether the process that dropped a spool file is still running, and so still waiting on it"""
    try:
        _time, pid, started = name.removesuffix(".paths").split("-")
        handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))  # ruff: ignore[boolean-positional-value-in-call] - Win32's BOOL
    except ValueError:
        return False

    if not handle:
        return False

    try:
        code = wintypes.DWORD()
        running = _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == _STILL_ACTIVE
        return bool(running) and str(_started(handle)) == started
    finally:
        _kernel32.CloseHandle(handle)


def _started_at(pid: int) -> int:
    """When the process with an id started, as a FILETIME, or 0 if it's gone"""
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)  # ruff: ignore[boolean-positional-value-in-call] - Win32's BOOL
    if not handle:
        return 0

    try:
        return _started(handle)
    finally:
        _kernel32.CloseHandle(handle)


def _started(process: int) -> int:
    """When a process started, as a FILETIME"""
    created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    _kernel32.GetProcessTimes(process, *map(ctypes.byref, (created, exited, kernel, user)))
    return created.dwHighDateTime << 32 | created.dwLowDateTime


def _sweep(spool: Path) -> None:
    """Clear away what processes that crashed while writing or reading a spool file left there"""
    cutoff = time.time() - STALE
    for leftover in (*spool.glob("*.tmp"), *spool.glob("*.taken")):
        with contextlib.suppress(OSError):
            if leftover.stat().st_mtime < cutoff:
                leftover.unlink()


class _Mutex:
    """A named mutex, which every process that opens the same name shares"""

    __slots__ = ("_handle",)

    def __init__(self, name: str) -> None:
        self._handle = _kernel32.CreateMutexW(None, False, name)  # ruff: ignore[boolean-positional-value-in-call] - Win32's BOOL
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def acquire(self, timeout: float) -> bool:
        """Wait up to timeout seconds to take the mutex. Returns whether it was taken"""
        result = _kernel32.WaitForSingleObject(self._handle, round(timeout * 1000))
        if result in {_WAIT_OBJECT_0, _WAIT_ABANDONED}:
            return True

        if result == _WAIT_TIMEOUT:
            return False

        raise ctypes.WinError(ctypes.get_last_error())

    def release(self) -> None:
        """Let go of the mutex"""
        _kernel32.ReleaseMutex(self._handle)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        _kernel32.CloseHandle(self._handle)
