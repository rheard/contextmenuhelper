r"""
Telling the user about problems, and keeping a log.

The menu runs commands under pythonw, which has no console, so a problem is shown in a message box, and the log goes to
    %LOCALAPPDATA%\contextmenuhelper\contextmenuhelper.log. Logging only starts in a process with something to log,
    since most of the processes Explorer starts for a selection only hand their path over, and should start quickly.
"""

# ruff: file-ignore[import-outside-top-level] - logging is imported only by the processes that log

from __future__ import annotations

import contextlib
import ctypes
import functools
import os
import sys

from ctypes import wintypes
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import logging

APP = "contextmenuhelper"

#: The most lines a message box shows. The rest are counted at the end, and are in the log in full
MAX_LINES = 15

_MB_ICONERROR = 0x10
_MB_ICONWARNING = 0x30
_MB_SETFOREGROUND = 0x10000
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.MessageBoxW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
_user32.MessageBoxW.restype = ctypes.c_int


def data_dir() -> Path:
    r"""Where contextmenuhelper keeps its log and spool: %LOCALAPPDATA%\contextmenuhelper"""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP


def log_file() -> Path:
    """The log file"""
    return data_dir() / f"{APP}.log"


def logger(name: str) -> logging.Logger:
    """A logger that writes to the log file, which this starts the first time it's called"""
    import logging

    _start_logging()
    return logging.getLogger(name)


@functools.cache
def _start_logging() -> None:
    import logging

    from logging.handlers import RotatingFileHandler

    path = log_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:  # A file in the way, say: there's no log, but problems are still shown
        return

    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(process)d] %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def show(title: str, message: str, *, error: bool = True, box: bool = True) -> None:
    """
    Tell the user about a problem.

    Under pythonw, which is how the menu runs commands, that's a message box, which shows the first MAX_LINES lines of
        the message. With a terminal to see it, it's all of it, on stderr.

    Args:
        title: What the problem is with, usually the command's title.
        message: The problem.
        error: An error (True), or only a warning (False).
        box: Whether it's worth a message box, when there's no terminal to show it on.
    """
    if sys.stderr is not None:
        print(f"{title}: {message}", file=sys.stderr)
        return

    if not box:
        return

    lines = message.splitlines()
    if len(lines) > MAX_LINES:
        lines[MAX_LINES - 1 :] = [f"...and {len(lines) - MAX_LINES + 1} more, in {log_file()}"]

    icon = _MB_ICONERROR if error else _MB_ICONWARNING
    _user32.MessageBoxW(None, "\n".join(lines), title, icon | _MB_SETFOREGROUND)


def dpi_aware() -> None:
    """Draw this process's windows, the copy engine's dialogs among them, sharp on high-DPI screens"""
    with contextlib.suppress(AttributeError, OSError):  # Before Windows 10 1703, they're just a bit blurry
        _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
