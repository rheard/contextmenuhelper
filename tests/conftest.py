from __future__ import annotations

import contextlib
import importlib
import sys
import textwrap
import uuid
import winreg

import pytest

from contextmenuhelper import registry, report

@pytest.fixture(autouse=True)
def appdata(tmp_path_factory, monkeypatch):
    """Keep the log and the spool out of the real %LOCALAPPDATA%, in this process and in any it starts"""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path_factory.mktemp("appdata")))
    monkeypatch.setattr(report, "_start_logging", lambda: None)


@pytest.fixture
def install(tmp_path_factory, monkeypatch):
    """Install fake distributions: a module each, and metadata naming its menu as a plugin"""
    site = tmp_path_factory.mktemp("site-packages")
    monkeypatch.syspath_prepend(str(site))
    installed = []

    def install(name: str, code: str, plugin: str | None = None, target: str = "menu") -> None:
        dist_info = site / f"{name}-1.0.dist-info"
        dist_info.mkdir()
        (dist_info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n", encoding="utf-8")
        entry_points = f"[contextmenuhelper.plugins]\n{plugin or name} = {name}:{target}\n"
        (dist_info / "entry_points.txt").write_text(entry_points, encoding="utf-8")
        (site / f"{name}.py").write_text(textwrap.dedent(code), encoding="utf-8")
        importlib.invalidate_caches()
        installed.append(name)

    yield install
    for name in installed:
        sys.modules.pop(name, None)


@pytest.fixture
def classes(monkeypatch):
    """A throwaway key for the menu to go in, rather than the real HKEY_CURRENT_USER\\Software\\Classes"""
    monkeypatch.setattr(registry, "_notify_explorer", lambda: None)
    base = r"Software\contextmenuhelper-tests"
    test = rf"{base}\{uuid.uuid4().hex}"
    monkeypatch.setattr(registry, "CLASSES", rf"{test}\Classes")
    yield registry.CLASSES
    registry._delete_tree(test)
    with contextlib.suppress(OSError):  # Only once it's empty
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, base)
