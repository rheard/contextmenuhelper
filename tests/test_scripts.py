from __future__ import annotations

import logging
import os
import subprocess
import sys

import pytest

from contextmenuhelper import Target, menu
from contextmenuhelper.cli import main
from contextmenuhelper.plugins import PluginError, discover, find, load, scripts_folder

HELLO = """
    from contextmenuhelper import Command

    class Hello(Command):
        title = "Say hello"

        def run(self, paths):
            pass

    menu = Hello
"""


def mine() -> list[str]:
    """The ids of the scripts among the plugins"""
    return [plugin.id for plugin in discover() if plugin.is_script]


def test_a_script_is_a_plugin(script):
    script("hello", HELLO)
    assert mine() == ["hello"]
    plugin, command = find("hello.hello")
    assert command.title == "Say hello"
    assert plugin.dist == str(scripts_folder() / "hello.py")
    assert plugin.folder == scripts_folder()  # Where any icons of its own are


def test_no_scripts_folder():
    assert not scripts_folder().exists()
    assert mine() == []


@pytest.mark.parametrize("name", ["json", "os", "say-hello"])
def test_a_script_can_be_called_anything(script, name):
    """Even the name of a module, which it's never imported in place of"""
    script(name, HELLO)
    module = sys.modules.get(name)
    assert mine() == [name]
    assert mine() == [name]  # Once it's been imported, too
    assert sys.modules.get(name) is module


def test_scripts_can_share_code(script):
    """From a file whose name starts with _, which isn't a plugin itself"""
    script("_shared", "TITLE = 'Shared'")
    script("hello", HELLO.replace('"Say hello"', "TITLE").replace(
        "import Command", "import Command\n    from contextmenuhelper.scripts._shared import TITLE",
    ))
    assert mine() == ["hello"]
    assert find("hello.hello")[1].title == "Shared"


@pytest.mark.parametrize(
    ("name", "code", "problem"),
    [
        ("backup", "print('just a script')", "has no attribute 'menu'"),
        ("broken", "this isn't Python", "won't load: SyntaxError"),
        ("my script", HELLO, "has a name that can't be used"),
    ],
)
def test_a_script_that_isnt_usable_is_left_out(script, caplog, name, code, problem):
    script("hello", HELLO)
    script(name, code)
    with caplog.at_level(logging.WARNING):
        assert mine() == ["hello"]

    assert problem in caplog.text
    assert f"{name}.py" in caplog.text


def test_a_script_has_the_name_of_a_plugin(script, install, caplog):
    """So it's the one the menu gets, and the one a click finds"""
    install("hello", HELLO)
    script("hello", HELLO)
    with caplog.at_level(logging.WARNING):
        assert [plugin.is_script for plugin in discover() if plugin.id == "hello"] == [True]

    assert "already has that name" in caplog.text
    assert load("hello").is_script


def test_a_command_that_isnt_in_the_script_anymore(script):
    script("hello", HELLO)
    with pytest.raises(PluginError, match=r'hello\.py, has no "goodbye" command'):
        find("hello.goodbye")


def test_scripts_come_first_with_no_lines_between_them(script, install):
    install("a_plugin", HELLO)
    script("tidy", HELLO)
    script("hello", HELLO)
    plugins = [plugin for plugin in discover() if plugin.id in {"a_plugin", "tidy", "hello"}]
    items = menu.layout(plugins)[Target.FOLDERS].items
    assert [(item.id, item.separator_before) for item in items] == [
        ("hello.hello", False),
        ("tidy.hello", False),
        ("a_plugin.hello", True),
    ]


def test_opening_the_scripts_folder(monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append)
    assert main(["scripts"]) == 0
    assert opened == [scripts_folder()]
    assert scripts_folder().is_dir()
    assert str(scripts_folder()) in capsys.readouterr().out


@pytest.mark.usefixtures("classes")
def test_status_says_where_a_script_is(script, capsys):
    script("hello", HELLO)
    main(["status"])
    assert f"  hello, from {scripts_folder() / 'hello.py'}\n" in capsys.readouterr().out


def test_a_click_runs_a_script(script, tmp_path):
    """In a process of its own, with the menu's command line, so under pythonw, which has no stdout or stderr"""
    script("note", """
        from contextmenuhelper import Command

        class Note(Command):
            title = "Note"

            def run(self, paths):
                (paths[0] / "note.txt").write_text(__name__)

        menu = Note
    """)
    command = menu.command_line("note.note", Target.FOLDERS, collect=True).replace("%1", str(tmp_path))
    subprocess.run(command, check=True, timeout=30)
    assert (tmp_path / "note.txt").read_text() == "contextmenuhelper.scripts.note"
