from __future__ import annotations

import subprocess
import sys

from itertools import islice
from pathlib import Path

import pytest

from contextmenuhelper.preview import SEPARATOR, Line, context_menu, render

def preview(*args: str) -> subprocess.CompletedProcess[str]:
    """
    Run `contextmenuhelper preview` in a process of its own.

    Building a context menu loads every shell extension on the machine, and some raise and catch RPC errors on threads
        of their own as they go. Harmless, but pytest's faulthandler would report each one as a fatal exception.
    """
    command = [sys.executable, "-I", "-X", "utf8", "-m", "contextmenuhelper", "preview", *args]
    return subprocess.run(command, capture_output=True, encoding="utf-8", timeout=120, check=False)


def test_the_whole_menu_for_a_folder(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    result = preview("--all", str(folder))
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert "-----" in lines
    assert [line for line in lines if line != "-----"]  # Explorer always has something to offer


def test_the_menu_for_several_items(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")
    result = preview("--all", str(tmp_path / "a"), str(tmp_path / "b.txt"))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()


def test_the_items_have_to_share_a_folder(tmp_path):
    """Checked before anything is asked of the shell"""
    (tmp_path / "a").mkdir()
    (tmp_path / "b" / "c").mkdir(parents=True)
    with pytest.raises(ValueError, match="same folder"):
        context_menu([tmp_path / "a", tmp_path / "b" / "c"])


# The first two there are, without asking after the rest, since a network drive that's away takes seconds to say so
LETTERS = (Path(f"{letter}:\\") for letter in "CDEFGHIJKLMNOPQRSTUVWXYZAB")
DRIVES = list(islice((drive for drive in LETTERS if drive.is_dir()), 2))


@pytest.mark.skipif(len(DRIVES) < 2, reason="takes two drives")
def test_the_menu_for_several_drives():
    """No folder holds them, but they're side by side in This PC, where they can be selected together"""
    result = preview("--all", *map(str, DRIVES))
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip()


def test_a_drive_isnt_beside_what_is_in_it():
    with pytest.raises(ValueError, match="same folder"):
        context_menu(["C:\\", "C:\\Windows"])


def test_render():
    lines = (Line("A", icon=True), SEPARATOR, Line("B", (Line("C"), SEPARATOR, Line("D", (Line("E", icon=True),)))))
    assert render(lines) == ["* A", "-----", "  B >", "    C", "  -----", "    D >", "    * E"]
