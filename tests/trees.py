"""Building folder trees for the tests, and reading them back"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def make(root: Path, spec: dict) -> None:
    """Build a tree under root from nested dicts: a dict is a folder, and a string is a file's text"""
    root.mkdir(parents=True, exist_ok=True)
    for name, content in spec.items():
        if isinstance(content, dict):
            make(root / name, content)
        else:
            (root / name).write_text(content, encoding="utf-8")


def tree(root: Path) -> dict:
    """Read a tree back, in the shape make() takes"""
    return {
        child.name: tree(child) if child.is_dir() else child.read_text(encoding="utf-8") for child in root.iterdir()
    }
