from __future__ import annotations

from types import SimpleNamespace

import pytest

from contextmenuhelper import report

# The real one: the appdata fixture swaps it for a stand-in, which this was imported before
START_LOGGING = report._start_logging


@pytest.fixture
def boxes(monkeypatch):
    """
    The message boxes shown, with no terminal to print to, as under pythonw.

    It's report's own sys that loses stderr, since pytest puts the real one's back as each test starts.
    """
    shown = []
    monkeypatch.setattr(report, "sys", SimpleNamespace(stderr=None))
    monkeypatch.setattr(report, "_user32", SimpleNamespace(MessageBoxW=lambda *args: shown.append(args)))
    return shown


def test_a_long_message_is_cut_short_in_a_box(boxes):
    report.show("Title", "\n".join(f"line {number}" for number in range(20)), error=False)
    ((_window, text, title, flags),) = boxes
    lines = text.splitlines()
    assert title == "Title"
    assert len(lines) == report.MAX_LINES
    assert lines[:-1] == [f"line {number}" for number in range(report.MAX_LINES - 1)]
    assert lines[-1] == f"...and 6 more, in {report.log_file()}"
    assert flags & report._MB_ICONWARNING == report._MB_ICONWARNING


def test_an_error_gets_the_error_icon(boxes):
    report.show("Title", "It broke")
    ((_window, text, _title, flags),) = boxes
    assert text == "It broke"
    assert flags & report._MB_ICONERROR == report._MB_ICONERROR


def test_no_box_when_its_not_worth_one(boxes):
    report.show("Title", "Not for this run", box=False)
    assert boxes == []


def test_logging_carries_on_without_its_folder(tmp_path, monkeypatch):
    """A file in the way of the log's folder mustn't stop a problem from being shown"""
    in_the_way = tmp_path / "file"
    in_the_way.write_text("in the way", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(in_the_way))
    START_LOGGING.cache_clear()
    try:
        START_LOGGING()
    finally:
        START_LOGGING.cache_clear()
