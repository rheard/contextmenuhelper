from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from pathlib import Path

import pytest

from contextmenuhelper import collector

CHILD = Path(__file__).with_name("collector_child.py")


def launch(
    spool: Path, out: Path, items: list[str], patience: float = 30, late: float = 0, go: Path | None = None,
) -> list[subprocess.Popen]:
    """Start a process for each item, all at once, as Explorer does for a selection. A leader waits for go to run"""
    args = [str(patience), str(late), *([str(go)] if go else [])]
    return [subprocess.Popen([sys.executable, "-I", str(CHILD), str(spool), str(out), item, *args]) for item in items]


def finish(processes: list[subprocess.Popen]) -> None:
    for process in processes:
        assert process.wait(timeout=60) == 0


def batches(out: Path) -> list[list[str]]:
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]


def wait_for_drops(spool: Path, count: int) -> None:
    deadline = time.monotonic() + 30
    while len(list(spool.glob("*.paths"))) < count:
        assert time.monotonic() < deadline, "the processes never dropped their paths"
        time.sleep(0.05)


def wait_until_taken(spool: Path) -> None:
    deadline = time.monotonic() + 30
    while list(spool.glob("*.paths")):
        assert time.monotonic() < deadline, "the paths were never taken"
        time.sleep(0.05)


def test_a_selection_runs_once_in_explorers_order(tmp_path):
    """The processes start in no particular order, but the command gets the paths sorted as Explorer sorts names"""
    items = [f"item {number}" for number in range(20)]  # Sorted the way Explorer would, with "item 2" before "item 10"
    finish(launch(tmp_path / "spool", tmp_path / "out.jsonl", items[::-1]))
    assert batches(tmp_path / "out.jsonl") == [items]
    assert list((tmp_path / "spool").iterdir()) == []


def test_a_batch_waits_for_the_processes_still_on_their_way(tmp_path):
    """Dozens at once can keep each other from starting for a second or more, which is no reason to run without them"""
    spool, out = tmp_path / "spool", tmp_path / "out.jsonl"
    finish([*launch(spool, out, ["a"]), *launch(spool, out, ["b"], late=1)])
    assert batches(out) == [["a", "b"]]


def test_a_batch_only_waits_so_long_for_them(tmp_path):
    """A process that looks like one of the selection's could be another command's, which never drops anything here"""
    spool, out = tmp_path / "spool", tmp_path / "out.jsonl"
    finish([*launch(spool, out, ["a"], patience=0.4), *launch(spool, out, ["b"], late=1.5)])
    assert batches(out) == [["a"], ["b"]]


@pytest.mark.parametrize("in_venv", [True, False])
@pytest.mark.parametrize(
    ("parent", "program", "started", "coming"),
    [
        ("explorer", "pythonw.exe", 0.1, True),
        ("explorer", "pythonw.exe", -0.1, True),  # The first to be started isn't always the first to get here
        ("explorer", "pythonw.exe", -60, False),  # From an earlier click, and still running its command
        ("explorer", "notepad.exe", 0.1, False),
        ("terminal", "pythonw.exe", 0.1, False),
    ],
)
def test_who_is_on_their_way(monkeypatch, in_venv, parent, program, started, coming):
    explorer, terminal, launcher, other = 4, 8, 12, 16
    this, arrived = os.getpid(), 20
    processes = {
        # In a virtual environment, Explorer starts its pythonw.exe, which starts the real one
        this: (launcher if in_venv else explorer, "pythonw.exe"),
        launcher: (explorer if in_venv else terminal, "pythonw.exe"),
        arrived: (explorer, "pythonw.exe"),
        other: ({"explorer": explorer, "terminal": terminal}[parent], program),
    }
    if in_venv:  # The one that's arrived was started through a launcher of its own
        processes |= {24: (explorer, "pythonw.exe"), arrived: (24, "pythonw.exe")}

    now = 10**17
    monkeypatch.setattr(sys, "base_prefix", "elsewhere" if in_venv else sys.prefix)
    monkeypatch.setattr(collector, "_processes", lambda: processes)
    monkeypatch.setattr(collector, "_started_at", lambda pid: now + round(started * 10**7) if pid == other else now)
    assert collector._on_their_way({f"1-{this}-1.paths", f"2-{arrived}-2.paths"}) is coming


def test_a_second_selection_runs_alongside_the_first(tmp_path):
    """A batch lets go of the spool once it's taken its paths, so a slow first run doesn't hold up the next"""
    spool, out, go = tmp_path / "spool", tmp_path / "out.jsonl", tmp_path / "go"
    first = launch(spool, out, ["a", "b", "c"], go=go)
    try:
        wait_for_drops(spool, 3)
        wait_until_taken(spool)  # The first batch is under way, and held there until go turns up
        finish(launch(spool, out, ["d", "e"], patience=0.5))
    finally:
        go.touch()

    finish(first)
    assert batches(out) == [["d", "e"], ["a", "b", "c"]]


def test_any_name_survives_the_spool(tmp_path):
    """
    A name can hold characters that splitlines() would split it at, like U+2028.

    Or half of a surrogate pair, which UTF-8 has no room for. NTFS allows both.
    """
    names = [r"C:\Half" + "\ud800Pair", r"C:\Next" + "\u0085Line", r"C:\Photos" + "\u2028Old"]  # In Explorer's order
    collector._drop(tmp_path, names)
    assert collector._take(tmp_path, quiet=0.1, patience=0.1, max_wait=5) == names


def test_a_process_is_asked_about_before_its_paths_are_taken(tmp_path, monkeypatch):
    """Taking its paths is what lets a process go, so asking about it afterwards could find it gone, and drop them"""
    spool, out = tmp_path / "spool", tmp_path / "out.jsonl"
    spool.mkdir()
    asked = collector._waiting

    def slowly(name: str) -> bool:
        time.sleep(0.5)  # As if this process were descheduled for a moment, with dozens of others starting
        return asked(name)

    monkeypatch.setattr(collector, "_waiting", slowly)
    with collector._Mutex(collector._mutex_name(spool)) as mutex:
        assert mutex.acquire(5)  # Holding it, the child can only drop its path and wait for it to be taken
        try:
            child = launch(spool, out, ["child"])
            wait_for_drops(spool, 1)
            assert collector._take(spool, quiet=0.1, patience=0.1, max_wait=5) == ["child"]
        finally:
            mutex.release()

    finish(child)


def test_paths_that_cant_be_read_yet_are_left_for_the_process_that_dropped_them(tmp_path, monkeypatch):
    """Something like a virus scanner can be holding the file, and that process is still there to try again"""
    held = collector._drop(tmp_path, ["held"])
    time.sleep(0.05)  # So that the next one is sure to get a name of its own
    collector._drop(tmp_path, ["free"])
    read_text = Path.read_text

    def read_unless_held(path: Path, *args, **kwargs) -> str:
        if path.stem == held.stem:
            raise PermissionError(13, "It's in use")

        return read_text(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", read_unless_held)
        assert collector._take(tmp_path, quiet=0.1, patience=0.1, max_wait=5) == ["free"]

    assert collector._take(tmp_path, quiet=0.1, patience=0.1, max_wait=5) == ["held"]


def test_paths_from_a_process_that_is_gone_are_dropped(tmp_path):
    spool, out = tmp_path / "spool", tmp_path / "out.jsonl"
    spool.mkdir()
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    (spool / f"{time.time_ns() - 10**9}-{gone.pid}-1.paths").write_text("stale", encoding="utf-8")
    finish(launch(spool, out, ["fresh"]))
    assert batches(out) == [["fresh"]]


def test_paths_from_a_process_whose_id_was_reused_are_dropped(tmp_path):
    """Windows hands a dead process's id out again: this one's is running, but it started at some other time"""
    spool, out = tmp_path / "spool", tmp_path / "out.jsonl"
    spool.mkdir()
    (spool / f"{time.time_ns() - 10**9}-{os.getpid()}-1.paths").write_text("a week ago", encoding="utf-8")
    finish(launch(spool, out, ["fresh"]))
    assert batches(out) == [["fresh"]]


def test_old_leftovers_are_cleared_away(tmp_path):
    spool = tmp_path / "spool"
    spool.mkdir()
    old, new = spool / "1-2-3.tmp", spool / "4-5-6.taken"
    for leftover in (old, new):
        leftover.write_text("x", encoding="utf-8")

    an_hour_and_more_ago = time.time() - collector.STALE - 60
    os.utime(old, (an_hour_and_more_ago, an_hour_and_more_ago))
    assert collector._take(spool, quiet=0.1, patience=0.1, max_wait=1) == []
    assert sorted(path.name for path in spool.iterdir()) == [new.name]
