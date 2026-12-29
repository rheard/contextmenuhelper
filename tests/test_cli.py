from __future__ import annotations

import io
import json
import subprocess
import sys

from pathlib import Path

import pytest

from contextmenuhelper import cli, menu, registry, report
from contextmenuhelper.api import Target
from contextmenuhelper.cli import main
from contextmenuhelper.menu import Branch, Entry
from contextmenuhelper.plugins import discover

RECORDER = """
    import json
    import os

    from pathlib import Path

    from contextmenuhelper import Command, CommandError, Target

    class Record(Command):
        title = "Record"
        targets = (Target.FOLDERS, Target.FILES)

        def run(self, paths):
            with Path(os.environ["RECORD_TO"]).open("a", encoding="utf-8") as file:
                file.write(json.dumps([str(path) for path in paths]) + "\\n")

    class Folders(Record):
        title = "Folders only"
        targets = (Target.FOLDERS,)

    class Pictures(Record):
        title = "Pictures only"
        targets = (Target.FILES,)
        file_types = (".jpg", ".png")

    class Background(Record):
        title = "Files or a background"
        targets = (Target.FILES, Target.BACKGROUND)

    class Drives(Record):
        title = "Drives only"
        targets = (Target.DRIVES,)

    class Refuse(Command):
        title = "Refuse"

        def run(self, paths):
            raise CommandError("Not today")

    class Crash(Command):
        title = "Crash"

        def run(self, paths):
            raise RuntimeError("it broke")

    menu = [Record, Folders, Pictures, Background, Drives, Refuse, Crash]
"""


ARROW = """
    from contextmenuhelper import Command

    class Convert(Command):
        title = "PNG → JPG"

        def run(self, paths):
            pass

    menu = Convert
"""


@pytest.fixture(autouse=True)
def recorder(install, monkeypatch, tmp_path_factory):
    """A plugin whose Record commands write down the paths they're given, and whose others refuse or crash"""
    install("recorder", RECORDER)
    record = tmp_path_factory.mktemp("record") / "record.jsonl"
    monkeypatch.setenv("RECORD_TO", str(record))
    return record


def runs(record: Path) -> list[list[str]]:
    """The paths each run of a Record command was given"""
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]


def test_run(tmp_path, recorder):
    assert main(["run", "recorder.record", str(tmp_path / "a"), str(tmp_path / "b")]) == 1  # Neither is there
    (tmp_path / "a").mkdir()
    (tmp_path / "b").write_text("b", encoding="utf-8")
    assert main(["run", "recorder.record", str(tmp_path / "a"), str(tmp_path / "b")]) == 0
    assert runs(recorder) == [[str(tmp_path / "a"), str(tmp_path / "b")]]


def test_run_collected(tmp_path, recorder):
    assert main(["run", "--collect", "recorder.record", str(tmp_path)]) == 0
    assert runs(recorder) == [[str(tmp_path)]]


def test_relative_paths_are_made_absolute(tmp_path, recorder, monkeypatch):
    (tmp_path / "a").mkdir()
    monkeypatch.chdir(tmp_path)
    assert main(["run", "recorder.record", "a"]) == 0
    assert runs(recorder) == [[str(tmp_path / "a")]]


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--collect", "recorder.record", r"C:\a"],
        ["run", "recorder.record", r"C:\a", r"C:\b"],
        ["run", "--background", "recorder.background", "C:\\a\\."],
    ],
)
def test_the_menus_command_lines_skip_argparse(argv, monkeypatch):
    """They're read just as argparse would read them, without the time it takes to build its parser"""
    parser = cli._parser()
    calls = []
    monkeypatch.setattr(cli, "_run", lambda command, paths, **how: calls.append((command, paths, how)) or 0)
    monkeypatch.setattr(cli, "_parser", None)  # So that building it would fail
    assert main(argv) == 0

    ((command, paths, how),) = calls
    args = parser.parse_args(argv)
    assert (command, paths) == (args.command, args.paths)
    assert (how.get("collect", False), how.get("background", False)) == (args.collect, args.background)


def test_other_command_lines_go_to_argparse(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_run", lambda command, paths, **how: calls.append((command, paths, how)) or 0)
    assert main(["run", "recorder.record", "--collect", r"C:\a"]) == 0
    assert calls == [("recorder.record", [r"C:\a"], {"collect": True, "background": False})]
    with pytest.raises(SystemExit):
        main(["run", "--collect", "--background", "recorder.record", r"C:\a"])


def test_a_run_from_the_menu_imports_no_more_than_it_needs():
    code = (
        "import sys\nfrom contextmenuhelper import cli\ncli._run = lambda *args, **kwargs: 0\n"
        "cli.main(['run', '--collect', 'a.b', 'C:\\\\a'])\n"
        "print(sorted({'argparse', 'dataclasses', 'logging', 'importlib.metadata'} & set(sys.modules)))"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert result.stdout.strip() == "[]"


def test_a_backgrounds_folder_comes_back_without_its_dot(tmp_path, recorder):
    r"""The menu passes a background's folder as "%V\.", so that a drive's root, C:\, doesn't end in \" """
    assert main(["run", "--background", "recorder.background", f"{tmp_path}\\."]) == 0
    assert runs(recorder) == [[str(tmp_path)]]


def test_a_command_is_given_only_what_its_targets_match(tmp_path, recorder):
    """Explorer hands a folder command the files in a mixed selection too, if a folder was right-clicked"""
    (tmp_path / "folder").mkdir()
    (tmp_path / "file.txt").write_text("f", encoding="utf-8")
    selection = [str(tmp_path / "folder"), str(tmp_path / "file.txt")]
    assert main(["run", "recorder.folders", *selection]) == 0
    assert main(["run", "recorder.background", *selection]) == 0  # A selected folder isn't a background
    assert runs(recorder) == [[str(tmp_path / "folder")], [str(tmp_path / "file.txt")]]


def test_a_drive_is_only_for_commands_for_drives(recorder, capsys):
    r"""The menu passes a drive as "%1\.", that is "C:\\.", since "C:\" would end in \" """
    drive = Path(sys.executable).anchor  # One that's there, like C:\
    assert main(["run", "recorder.drives", f"{drive}\\.", str(Path(sys.executable).parent)]) == 0
    assert runs(recorder) == [[drive]]
    assert main(["run", "recorder.folders", drive]) == 1  # Not even a command for folders gets a whole drive
    assert "Folders only works on folders, and nothing selected is one." in capsys.readouterr().err


def test_a_command_given_nothing_it_works_on(tmp_path, capsys):
    (tmp_path / "file.txt").write_text("f", encoding="utf-8")
    assert main(["run", "recorder.folders", str(tmp_path / "file.txt")]) == 1
    assert "Folders only works on folders, and nothing selected is one." in capsys.readouterr().err


def test_an_uncollected_run_shows_no_box_for_an_item_it_isnt_for(tmp_path, monkeypatch):
    """Explorer starts a run for every item, so every item the command isn't for would get a box of its own"""
    (tmp_path / "file.txt").write_text("f", encoding="utf-8")
    shown = []
    monkeypatch.setattr(report, "show", lambda _title, _message, **how: shown.append(how["box"]))
    assert main(["run", "recorder.folders", str(tmp_path / "file.txt")]) == 1
    assert main(["run", "--collect", "recorder.folders", str(tmp_path / "file.txt")]) == 1
    assert shown == [False, True]


def test_a_command_is_given_only_its_file_types(tmp_path, recorder, capsys):
    """Explorer only checks the right-clicked file against them, and hands over every file selected with it"""
    names = ("a.jpg", "b.txt", "c.PNG", ".jpg")  # Explorer sees an extension in .jpg, where pathlib doesn't
    for name in names:
        (tmp_path / name).write_text(name, encoding="utf-8")

    assert main(["run", "recorder.pictures", *(str(tmp_path / name) for name in names)]) == 0
    assert runs(recorder) == [[str(tmp_path / "a.jpg"), str(tmp_path / "c.PNG"), str(tmp_path / ".jpg")]]

    assert main(["run", "recorder.pictures", str(tmp_path / "b.txt")]) == 1
    assert "Pictures only works on .jpg, .png files, and nothing selected is one." in capsys.readouterr().err


def test_a_name_windows_cant_work_with_is_refused(tmp_path, recorder, capsys):
    r"""Windows would drop the dot from Data., and work on Data\Foo, which nobody chose"""
    (tmp_path / "Data" / "Foo").mkdir(parents=True)
    assert main(["run", "recorder.record", str(tmp_path / "Data." / "Foo")]) == 1
    assert "Windows can't work with a name that ends in a dot or a space" in capsys.readouterr().err
    assert not recorder.exists()


def test_a_path_thats_not_there(tmp_path, capsys):
    assert main(["run", "recorder.folders", str(tmp_path / "missing")]) == 1
    assert f"Not there anymore: {tmp_path / 'missing'}" in capsys.readouterr().err


def test_run_a_command_that_isnt_installed(tmp_path, capsys):
    assert main(["run", "nope.record", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert 'No installed plugin is called "nope".' in error
    assert "-m contextmenuhelper register" in error


def test_a_problem_is_reported(tmp_path, capsys):
    assert main(["run", "recorder.refuse", str(tmp_path)]) == 1
    assert "Refuse: Not today" in capsys.readouterr().err


def test_a_crash_is_reported(tmp_path, capsys):
    assert main(["run", "recorder.crash", str(tmp_path)]) == 1
    assert "Crash: RuntimeError: it broke" in capsys.readouterr().err


@pytest.mark.usefixtures("classes")
def test_register_status_and_unregister(monkeypatch, capsys):
    """The menu's own Python can't see this test's fake plugin, so trying the menu out is left to its own tests"""
    monkeypatch.setattr(cli, "_try_out", lambda _menus: [])
    assert main(["register"]) == 0
    ids = [entry.id for entry in menu.entries(registry.registered()[Target.FOLDERS].items)]
    assert [command_id for command_id in ids if command_id.startswith("recorder.")] == [
        "recorder.record",
        "recorder.folders",
        "recorder.refuse",
        "recorder.crash",
    ]

    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "recorder, from recorder 1.0" in out
    assert "Record (on folders, files)" in out
    assert "Pictures only (on .jpg, .png files)" in out
    assert "doesn't match" not in out

    assert main(["unregister"]) == 0
    assert registry.registered() == {}
    assert main(["status"]) == 1
    assert "The menu doesn't match the plugins installed here." in capsys.readouterr().out


@pytest.mark.usefixtures("classes")
def test_a_menu_that_spells_this_python_in_another_case(monkeypatch, capsys):
    r"""As it does when Python was started as c:\..., which some terminals do, and then status is run as C:\..."""
    monkeypatch.setattr(cli, "_try_out", lambda _menus: [])
    registry.register(menu.layout(discover(), python=Path(str(menu.interpreter()).swapcase())))
    assert main(["status"]) == 0
    assert "doesn't match" not in capsys.readouterr().out


@pytest.mark.usefixtures("classes")
def test_a_menu_that_runs_another_python(monkeypatch, capsys):
    """That Python's plugins can't be judged from here, and moving the menu to this one should be news"""
    monkeypatch.setattr(cli, "_try_out", lambda _menus: [])
    elsewhere = Path(r"C:\Elsewhere\pythonw.exe")
    registry.register(menu.layout(discover(), python=elsewhere))
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "That isn't this Python" in out
    assert "doesn't match" not in out

    assert main(["register"]) == 0
    assert f"Until now, they ran {elsewhere}" in capsys.readouterr().out


@pytest.mark.usefixtures("classes")
@pytest.mark.parametrize("action", ["register", "status"])
def test_a_title_the_output_has_no_room_for(install, monkeypatch, action):
    """Redirected or piped, stdout is in the old Windows code page, which has no arrow"""
    install("arrow", ARROW)
    monkeypatch.setattr(cli, "_try_out", lambda _menus: [])
    redirected = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", redirected)
    main([action])
    redirected.flush()
    assert "PNG ? JPG" in redirected.buffer.getvalue().decode("cp1252")


def test_a_shift_only_command_is_marked(capsys):
    cli._print_menus({Target.FOLDERS: Branch("Python", (Entry("p.h", "Hidden", "run", shift_only=True),))})
    assert "Hidden  [p.h]  (with Shift)" in capsys.readouterr().out


def test_commands_explorer_has_no_room_for_are_marked(capsys):
    """Explorer only shows the first 16 items, counting submenus and what's in them"""
    jpg = Entry("p.jpg", "JPG", "run", applies_to=menu.file_types_query([".jpg"]))
    any_file = [Entry(f"p.c{number}", f"C{number}", "run") for number in range(1, 17)]
    cli._print_menus({Target.FILES: Branch("Python", (jpg, *any_file[:15], Branch("More", (any_file[15],))))})
    out = capsys.readouterr().out
    assert "C15  [p.c15]\n" in out
    assert "C16  [p.c16]  (left out)\n" in out  # The submenu it's in is the 16th item, or on a .jpg the 17th
    assert "only shows the first 16 items" in out

    cli._print_menus({Target.FILES: Branch("Python", (jpg, *any_file))})
    assert "C16  [p.c16]  (left out on .jpg files)\n" in capsys.readouterr().out

    cli._print_menus({Target.FILES: Branch("Python", tuple(any_file))})
    out = capsys.readouterr().out
    assert "left out" not in out
    assert "first 16 items" not in out


def test_trying_out_a_python_thats_gone(tmp_path):
    missing = tmp_path / "pythonw.exe"
    command = menu.command_line("p.a", Target.FOLDERS, collect=True, python=missing)
    problems = cli._try_out({Target.FOLDERS: Branch("Python", (Entry("p.a", "A", command),))})
    assert problems == [f"The menu runs {missing}, which isn't there anymore."]


def test_trying_out_a_python_that_cant_load_the_plugins():
    python = Path(sys.executable)
    command = menu.command_line("nope.a", Target.FOLDERS, collect=True, python=python)
    problems = cli._try_out({Target.FOLDERS: Branch("Python", (Entry("nope.a", "A", command),))})
    assert len(problems) == 1
    assert problems[0].startswith(f"The menu runs {python}, which can't load the menu's commands:")
    assert 'No installed plugin is called "nope".' in problems[0]


def test_preview_something_that_isnt_there(tmp_path, capsys):
    assert main(["preview", str(tmp_path / "missing")]) == 1
    assert "Not there:" in capsys.readouterr().out


def test_preview_items_from_different_folders(tmp_path, capsys):
    (tmp_path / "a").mkdir()
    (tmp_path / "b" / "c").mkdir(parents=True)
    assert main(["preview", str(tmp_path / "a"), str(tmp_path / "b" / "c")]) == 1
    assert "same folder" in capsys.readouterr().out
