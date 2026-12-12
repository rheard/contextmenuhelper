from __future__ import annotations

import logging
import re
import sys

from pathlib import Path

import pytest

from contextmenuhelper import Separator, Submenu, Target
from contextmenuhelper.plugins import PluginError, discover, find, load

ONE_AND_TWO = """
    from contextmenuhelper import Command, Separator, Submenu, Target

    class One(Command):
        title = "One"

        def run(self, paths):
            pass

    class Two(One):
        title = "Two"
        targets = (Target.FILES,)

    menu = [One, Separator(), Submenu("More", [Two])]
"""

# A command to subclass in the menus below, with everything but a title
BASE = "from contextmenuhelper import Command, Submenu, Target\nclass Base(Command):\n    def run(self, paths): pass\n"


def test_a_plugin_is_found_without_being_imported_first(install):
    install("fakeplugin", ONE_AND_TWO)
    assert "fakeplugin" not in sys.modules
    plugins = {plugin.id: plugin for plugin in discover()}
    assert "fakeplugin" in sys.modules

    fake = plugins["fakeplugin"]
    assert (fake.dist, fake.version) == ("fakeplugin", "1.0")
    one, two = fake.commands()
    assert fake.menu == (one, Separator(), Submenu("More", [two]))
    assert (one.id, two.id) == ("one", "two")


def test_a_plugin_knows_its_folder(install):
    """Which is where the icon files it ships are"""
    install("fakeplugin", ONE_AND_TWO)
    assert load("fakeplugin").folder == Path(sys.modules["fakeplugin"].__file__).parent


def test_a_plugin_can_be_a_single_command(install):
    install("single", ONE_AND_TWO, target="One")
    assert [command.title for command in load("single").commands()] == ["One"]


def test_find_a_command(install):
    install("fakeplugin", ONE_AND_TWO)
    plugin, command = find("fakeplugin.two")
    assert (plugin.id, command.title) == ("fakeplugin", "Two")


def test_find_what_isnt_there(install):
    install("fakeplugin", ONE_AND_TWO)
    with pytest.raises(PluginError, match='No installed plugin is called "nope"'):
        find("nope.one")

    with pytest.raises(PluginError, match='has no "three" command'):
        find("fakeplugin.three")


def test_a_broken_plugin_is_left_out(install, caplog):
    install("fakeplugin", ONE_AND_TWO)
    install("broken", "raise ImportError('this plugin is broken')")
    with caplog.at_level(logging.WARNING):
        plugins = {plugin.id for plugin in discover()}

    assert "fakeplugin" in plugins
    assert "broken" not in plugins
    assert "this plugin is broken" in caplog.text


@pytest.mark.parametrize(
    ("code", "problem"),
    [
        ("menu = 'nope'", "isn't a Command subclass or a list of menu items"),
        ("menu = [print]", "isn't a Command subclass, Separator() or Submenu"),
        ("from contextmenuhelper import Separator\nmenu = [Separator]", "isn't a Command subclass, Separator()"),
        ("class Untitled(Base): pass\nmenu = [Untitled]", "has a command, Untitled, that has no title"),
        ("class A(Base):\n    title = 'A'\n    id = 1\nmenu = [A]", "has an id, 1, that can't be used"),
        ("class A(Base):\n    title = 'A'\n    id = 'a.b'\nmenu = [A]", "can't be used"),
        ("class A(Base):\n    title = 'A'\n    targets = ()\nmenu = [A]", "needs at least one target"),
        ("class A(Base):\n    title = 'A'\n    targets = ('FOLDERS',)\nmenu = [A]", "targets that aren't all Targets"),
        (
            "class A(Base): title = 'A'\nclass B(Base):\n    id = 'a'\n    title = 'B'\nmenu = [A, B]",
            'two commands with the id "a"',
        ),
        ("class A(Base):\n    title = 'A'\n    file_types = 3\nmenu = [A]", "needs its file types as extensions"),
        (
            "class A(Base):\n    title = 'A'\n    targets = Target.FILES\n    file_types = '.tar.gz'\nmenu = [A]",
            "has a file type, '.tar.gz', that Explorer can't match",
        ),
        (
            "class A(Base):\n    title = 'A'\n    file_types = '.jpg'\nmenu = [A]",
            "has file types, which only narrow down a command for files, but isn't for files",
        ),
        ("class A(Base):\n    title = 'A'\n    icon = 4\nmenu = [A]", "has an icon that isn't a file or resource name"),
        ("class A(Command): title = 'A'\nmenu = [A]", "has a command, A, that has no run()"),
        ("class A(Base):\n    title = 'A'\n    shift_only = 'yes'\nmenu = [A]", "has shift_only = 'yes'"),
        ("class A(Base): title = 'A'\nmenu = [Submenu('S', [A], icon=4)]", "has a submenu with an icon that can't be"),
        ("class A(Base): title = 'A'\nmenu = [Submenu(3, [A])]", "has a submenu whose title can't be used: 3"),
    ],
)
def test_a_menu_that_isnt_usable_is_refused(install, code, problem):
    install("odd", BASE + code)
    with pytest.raises(PluginError, match=re.escape(problem)):
        load("odd")


def test_lists_will_do_for_tuples(install):
    code = "class A(Base):\n    title = 'A'\n    targets = [Target.FILES]\n    file_types = ['jpg']\nmenu = [A]"
    install("lists", BASE + code)
    (command,) = load("lists").commands()
    assert (command.targets, command.file_types) == ((Target.FILES,), (".jpg",))


def test_a_plugin_name_that_isnt_usable_is_refused(install):
    install("fakeplugin", ONE_AND_TWO, plugin="has.dot")
    with pytest.raises(PluginError, match="has a name that can't be used"):
        load("has.dot")


def test_two_plugins_with_one_name(install, caplog):
    """The first one found wins, and the other is left out, with a warning"""
    install("first", ONE_AND_TWO, plugin="same")
    install("second", ONE_AND_TWO, plugin="same")
    with caplog.at_level(logging.WARNING):
        same = [plugin for plugin in discover() if plugin.id == "same"]

    assert [plugin.dist for plugin in same] == ["first"]
    assert "already has that name" in caplog.text


def test_two_plugins_with_one_name_when_the_first_is_broken(install, caplog):
    """The menu mustn't offer the second one's commands, which a click would look for in the first, and not find"""
    install("first", "raise ImportError('this plugin is broken')", plugin="same")
    install("second", ONE_AND_TWO, plugin="same")
    with caplog.at_level(logging.WARNING):
        assert [plugin for plugin in discover() if plugin.id == "same"] == []

    assert "this plugin is broken" in caplog.text
    assert "already has that name" in caplog.text
    assert "second" not in sys.modules
    with pytest.raises(PluginError, match="this plugin is broken"):
        find("same.one")


def test_running_a_command_never_touches_other_plugins(install):
    """The menu's run path loads only the plugin it needs, so another plugin that's broken can't break it"""
    install("fakeplugin", ONE_AND_TWO)
    install("broken", "raise ImportError('this plugin is broken')")
    plugin, command = find("fakeplugin.one")
    assert (plugin.id, command.title) == ("fakeplugin", "One")
    assert "broken" not in sys.modules
