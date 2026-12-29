from __future__ import annotations

import _winapi  # ruff: ignore[import-private-name] - the way to make a junction without admin rights
import os
import stat

from pathlib import Path

import pytest

from contextmenuhelper import fileops
from contextmenuhelper.fileops import FileOperation
from tests.trees import make, tree

def test_move(tmp_path):
    make(tmp_path, {"a.txt": "a", "sub": {"b.txt": "b"}, "dest": {}})
    with FileOperation(fileops.NO_UI) as operation:
        operation.move(tmp_path / "a.txt", tmp_path / "dest")
        operation.move(tmp_path / "sub", tmp_path / "dest", "renamed")
        assert operation.queued == 2
        assert operation.perform()

    assert tree(tmp_path) == {"dest": {"a.txt": "a", "renamed": {"b.txt": "b"}}}


def test_copy_rename_and_delete(tmp_path):
    make(tmp_path, {"a.txt": "a", "b.txt": "b", "c.txt": "c", "dest": {}})
    with FileOperation(fileops.NO_UI) as operation:
        operation.copy(tmp_path / "a.txt", tmp_path / "dest")
        operation.rename(tmp_path / "b.txt", "bee.txt")
        operation.delete(tmp_path / "c.txt")
        assert operation.perform()

    assert tree(tmp_path) == {"a.txt": "a", "bee.txt": "b", "dest": {"a.txt": "a"}}


def test_the_default_flags_are_accepted(tmp_path):
    """Explorer's flags, FOFX_ADDUNDORECORD among them, without anything to perform: no dialog appears"""
    make(tmp_path, {"a.txt": "a"})
    with FileOperation() as operation:
        operation.move(tmp_path / "a.txt", tmp_path)
        assert operation.queued == 1


def test_nothing_queued():
    with FileOperation() as operation:
        assert operation.perform()


def test_a_missing_item(tmp_path):
    with FileOperation(fileops.NO_UI) as operation, pytest.raises(OSError) as raised:  # ruff: ignore[pytest-raises-too-broad] - see its HRESULT below
        operation.move(tmp_path / "missing.txt", tmp_path)

    assert raised.value.winerror & 0xFFFFFFFF == 0x80070002  # HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND)


def test_outside_the_with_block(tmp_path):
    with pytest.raises(RuntimeError):
        FileOperation().move(tmp_path, tmp_path)


def test_many_items_into_one_folder(tmp_path):
    make(tmp_path, {"from": {f"{number}.txt": str(number) for number in range(50)}, "to": {}})
    with FileOperation(fileops.NO_UI) as operation:
        for item in sorted((tmp_path / "from").iterdir()):
            operation.move(item, tmp_path / "to")

        assert operation.perform()

    assert tree(tmp_path) == {"from": {}, "to": {f"{number}.txt": str(number) for number in range(50)}}


def test_a_folder_is_only_looked_up_once_for_all_the_items_in_it(tmp_path, monkeypatch):
    """The shell takes milliseconds over a whole path, so a path for each item would hold a big folder up for seconds"""
    make(tmp_path, {"from": {f"{number}.txt": str(number) for number in range(50)}, "to": {}})
    looked_up = []
    shell_item = fileops._shell_item
    monkeypatch.setattr(
        fileops, "_shell_item", lambda path, *context: looked_up.append(Path(path).name) or shell_item(path, *context),
    )
    with FileOperation(fileops.NO_UI) as operation:
        for item in (tmp_path / "from").iterdir():
            operation.move(item, tmp_path / "to")

        assert operation.queued == 50

    assert sorted(looked_up) == ["from", "to"]


def test_everything_is_given_by_the_path_it_has_now(tmp_path):
    """Foo has to step aside for the Foo in it here, so by the time what's in it moves, it's at another path"""
    make(tmp_path, {
        "Foo": {"Foo": {"inner.txt": "i"}, "a.txt": "a", "sub": {"b.txt": "b"}, "deep": {"er": {"c.txt": "c"}}},
        "sub": {"already.txt": "there"},
    })
    foo = tmp_path / "Foo"
    with FileOperation(fileops.NO_UI) as operation:
        operation.move(foo, tmp_path, "Foo (extracting)")
        for item in (foo / "Foo", foo / "a.txt", foo / "sub", foo / "deep" / "er" / "c.txt"):
            operation.move(item, tmp_path)

        assert operation.perform()

    assert tree(tmp_path) == {
        "Foo": {"inner.txt": "i"},
        "Foo (extracting)": {"deep": {"er": {}}},
        "a.txt": "a",
        "sub": {"already.txt": "there", "b.txt": "b"},
        "c.txt": "c",
    }


def test_an_item_can_be_queued_more_than_once(tmp_path):
    make(tmp_path, {"a.txt": "a", "b.txt": "b", "dest": {}})
    with FileOperation(fileops.NO_UI) as operation:
        operation.rename(tmp_path / "a.txt", "one.txt")
        operation.move(tmp_path / "a.txt", tmp_path / "dest")
        operation.rename(tmp_path / "a.txt", "two.txt")
        operation.rename(tmp_path / "b.txt", "a.txt")  # Whose name is free by then
        assert operation.perform()

    assert tree(tmp_path) == {"a.txt": "b", "dest": {"two.txt": "a"}}


def test_a_destination_is_given_by_the_path_it_has_now_too(tmp_path):
    make(tmp_path, {"a.txt": "a", "b.txt": "b", "dest": {"in": {}}})
    with FileOperation(fileops.NO_UI) as operation:
        operation.move(tmp_path / "a.txt", tmp_path / "dest")
        operation.rename(tmp_path / "dest", "new")
        operation.copy(tmp_path / "b.txt", tmp_path / "dest" / "in")
        operation.move(tmp_path / "b.txt", tmp_path / "dest")
        assert operation.perform()

    assert tree(tmp_path) == {"new": {"a.txt": "a", "b.txt": "b", "in": {"b.txt": "b"}}}


def test_once_performed_everything_has_its_new_path(tmp_path):
    make(tmp_path, {"a.txt": "a", "dest": {}})
    with FileOperation(fileops.NO_UI) as operation:
        operation.rename(tmp_path / "a.txt", "b.txt")
        assert operation.perform()

        with pytest.raises(FileNotFoundError):
            operation.move(tmp_path / "a.txt", tmp_path / "dest")

    assert tree(tmp_path) == {"b.txt": "a", "dest": {}}


def test_something_missing_from_a_folder_that_will_have_moved(tmp_path):
    make(tmp_path, {"Foo": {"a.txt": "a"}})
    with FileOperation(fileops.NO_UI) as operation:
        operation.rename(tmp_path / "Foo", "Bar")
        with pytest.raises(FileNotFoundError):
            operation.move(tmp_path / "Foo" / "missing.txt", tmp_path)

        with pytest.raises(FileNotFoundError):
            operation.move(tmp_path / "Bar" / "a.txt", tmp_path)  # Which isn't its path yet


def test_attributes_come_along_from_a_folder_that_will_have_moved(tmp_path):
    """Explorer marks a folder it has customized read-only, and merging it into another has to mark that one too"""
    make(tmp_path, {"Foo": {"fancy": {"desktop.ini": "x"}}, "fancy": {"a.txt": "a"}})
    fancy = tmp_path / "Foo" / "fancy"
    fancy.chmod(stat.S_IREAD)
    with FileOperation(fileops.NO_UI) as operation:
        operation.move(tmp_path / "Foo", tmp_path, "Bar")
        operation.move(fancy, tmp_path)
        assert operation.perform()

    assert tree(tmp_path) == {"Bar": {}, "fancy": {"a.txt": "a", "desktop.ini": "x"}}
    assert (tmp_path / "fancy").stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
    (tmp_path / "fancy").chmod(stat.S_IWRITE)  # Or pytest couldn't delete it


@pytest.mark.parametrize("name", ["notes.", "notes ", "dir.\\notes.txt"])
def test_a_name_ending_in_a_dot_or_space_is_refused(tmp_path, name):
    """Windows drops the dot or space, so the shell would act on "notes" instead: never the one that was meant"""
    make(tmp_path, {"notes": "keep me"})
    with FileOperation(fileops.NO_UI) as operation, pytest.raises(OSError, match="ends in a dot or a space"):
        operation.delete(tmp_path / name)

    assert tree(tmp_path) == {"notes": "keep me"}


@pytest.mark.parametrize("name", ["notes.", "notes ", "sub\\notes", ""])
def test_a_new_name_windows_would_change_is_refused(tmp_path, name):
    """Windows would drop the dot or the space, and replace "notes" without a word: NO_UI answers every question"""
    make(tmp_path, {"a.txt": "a", "notes": "keep me", "sub": {}})
    with FileOperation(fileops.NO_UI) as operation:
        with pytest.raises(OSError, match="can't use that as a name"):
            operation.rename(tmp_path / "a.txt", name)

        with pytest.raises(OSError, match="can't use that as a name"):
            operation.move(tmp_path / "a.txt", tmp_path, name)

    assert tree(tmp_path) == {"a.txt": "a", "notes": "keep me", "sub": {}}


def test_a_destination_like_one_already_used_is_still_checked(tmp_path):
    """Destinations are kept by their absolute path, which loses the dot from "Data.", and would find "Data" """
    make(tmp_path, {"a.txt": "a", "b.txt": "b", "Data": {}})
    with FileOperation(fileops.NO_UI) as operation:
        operation.move(tmp_path / "a.txt", tmp_path / "Data")
        with pytest.raises(OSError, match="ends in a dot or a space"):
            operation.move(tmp_path / "b.txt", tmp_path / "Data.")


def test_special_folders():
    downloads = Path.home() / "Downloads"
    assert fileops.is_special_folder(Path.home())
    assert fileops.is_special_folder(downloads) == downloads.is_dir()
    assert fileops.is_special_folder(os.environ["SYSTEMROOT"])
    assert not fileops.is_special_folder(Path.home() / "Downloads" / "anything")


def test_a_folder_holding_a_special_folder_is_special_too(tmp_path):
    """Like AppData, which holds three known folders, without being one itself"""
    assert fileops.is_special_folder(Path.home() / "AppData")
    assert fileops.is_special_folder(Path.home() / "AppData" / "LocalLow")
    assert fileops.is_special_folder(Path(os.environ["SYSTEMROOT"]) / "System32")
    assert not fileops.is_special_folder(tmp_path)


def test_a_special_folder_reached_through_a_junction_is_still_special(tmp_path):
    junction = tmp_path / "home"
    _winapi.CreateJunction(str(Path.home()), str(junction))
    try:
        assert fileops.is_special_folder(junction)
    finally:
        junction.rmdir()  # The junction, not the folder it leads to


@pytest.mark.parametrize(("path", "name"), [(r"C:\Data.\Foo", "Data."), (r"C:\a\.", None), (r"C:\a\..\b", None)])
def test_unusable_name(path, name):
    assert fileops.unusable_name(path) == name
