from __future__ import annotations

import subprocess
import sys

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


def test_render():
    lines = (Line("A", icon=True), SEPARATOR, Line("B", (Line("C"), SEPARATOR, Line("D", (Line("E", icon=True),)))))
    assert render(lines) == ["* A", "-----", "  B >", "    C", "  -----", "    D >", "    * E"]
