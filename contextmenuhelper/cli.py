"""
The contextmenuhelper command.

    contextmenuhelper register        put every installed plugin's commands into the Python submenu
    contextmenuhelper unregister      take the menu back out of Explorer
    contextmenuhelper status          show the installed plugins, and what the menu holds
    contextmenuhelper preview PATH    show the menu as Explorer builds it for PATH
    contextmenuhelper scripts         open the folder for scripts of your own
    contextmenuhelper run ...         run a command on some paths, which is what clicking it in the menu does

`run` is on the menu's path, and Explorer starts one for every selected item, most of which only hand their path over
    to another and exit, so this module imports only what each action needs, as it needs it.
"""

# ruff: file-ignore[import-outside-top-level] - the imports inside functions are deliberate, as above

from __future__ import annotations

import io
import os
import sys

from pathlib import Path
from typing import TYPE_CHECKING

from contextmenuhelper.api import Target

if TYPE_CHECKING:
    import argparse

    from collections.abc import Iterable

    from contextmenuhelper.api import Command
    from contextmenuhelper.menu import Branch, Node

_PLACES = {
    Target.FOLDERS: "folders",
    Target.FILES: "files",
    Target.BACKGROUND: "folder backgrounds",
    Target.DRIVES: "drives",
}


def main(argv: list[str] | None = None) -> int:
    """
    Run the contextmenuhelper command.

    Args:
        argv: The arguments, without the program's name. By default, the command line's.

    Returns:
        The exit code.
    """
    argv = sys.argv[1:] if argv is None else argv
    match argv:
        # The command lines the menu runs, without argparse, since Explorer starts one for every selected item: building
        #   argparse's parser would slow each one down (on Python 3.14, it imports dataclasses, inspect and shutil)
        case ["run", "--collect", command, *paths] if _plain(command, *paths):
            return _run(command, paths, collect=True)
        case ["run", "--background", command, path] if _plain(command, path):
            return _run(command, [path], background=True)
        case ["run", command, *paths] if _plain(command, *paths):
            return _run(command, paths)

    args = _parser().parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        # A redirected or piped stdout is in a code page with no room for some of what a menu can hold, like "→", and
        #   printing that would raise an error
        sys.stdout.reconfigure(errors="replace")

    return args.handler(args)


def _plain(*args: str) -> bool:
    """Whether a run's arguments are a command and its paths, with nothing in them argparse would take for an option"""
    return len(args) > 1 and not any(arg.startswith("-") for arg in args)


def _parser() -> argparse.ArgumentParser:
    import argparse

    parser = argparse.ArgumentParser(
        prog="contextmenuhelper",
        description='A "Python" submenu in the Windows Explorer context menu, filled by plugins.',
    )
    actions = parser.add_subparsers(title="actions", metavar="ACTION", required=True)

    register = actions.add_parser("register", help="put every installed plugin's commands into the Python submenu")
    register.set_defaults(handler=_register)

    unregister = actions.add_parser("unregister", help="take the Python submenu back out of Explorer")
    unregister.set_defaults(handler=_unregister)

    status = actions.add_parser("status", help="show the installed plugins, and what the menu holds")
    status.set_defaults(handler=_status)

    preview = actions.add_parser("preview", help="show the menu as Explorer builds it for some items")
    preview.add_argument("paths", nargs="+", help="the items, which have to be in the same folder")
    preview.add_argument("--all", action="store_true", help="show the whole menu, not only the Python submenu")
    preview.add_argument("--shift", action="store_true", help="as if Shift were held down, as the menu opens")
    preview.set_defaults(handler=_preview)

    scripts = actions.add_parser("scripts", help="open the folder for scripts of your own, which go in the menu too")
    scripts.set_defaults(handler=_scripts)

    run = actions.add_parser("run", help="run a command on some paths, which is what clicking it in the menu does")
    how = run.add_mutually_exclusive_group()
    how.add_argument(
        "--collect",
        action="store_true",
        help="gather the runs Explorer starts for a selection, one per item, back into one run",
    )
    how.add_argument("--background", action="store_true", help="the path is the folder whose background was clicked")
    run.add_argument("command", help="the command's full id, as in folderextract.extract")
    run.add_argument("paths", nargs="+", help="the items to run it on")
    run.set_defaults(
        handler=lambda args: _run(args.command, args.paths, collect=args.collect, background=args.background),
    )
    return parser


def _register(_args: argparse.Namespace) -> int:
    from contextmenuhelper import menu, registry
    from contextmenuhelper.plugins import discover

    _log_to_terminal()
    menus = menu.layout(discover())
    if not menus:
        removed = registry.unregister()
        print("No installed plugin has a command, so there's no menu to register", end="")
        print(", and the old one has been taken out." if removed else ".")
        return 1

    before = _pythons(registry.registered())
    registry.register(menus)
    print(f'The "{menu.TITLE}" menu, for the current user, now holds:')
    _print_menus(menus)
    moved = [str(python) for python in before if python != menu.interpreter()]
    if moved:
        print("  Until now, they ran", " and ".join(moved))

    for target, entry in registry.unhidden(menus):
        print(f"  {entry.title} shows on {_PLACES[target]} without Shift too, where Windows can only hide a whole menu")

    problems = _try_out(menus)
    if problems:
        print("\nBut it won't work:", *problems, sep="\n  ")
        return 1

    return 0


def _unregister(_args: argparse.Namespace) -> int:
    from contextmenuhelper import menu, registry

    if registry.unregister():
        print(f'Took the "{menu.TITLE}" menu out of Explorer.')
    else:
        print(f'There was no "{menu.TITLE}" menu to take out.')

    return 0


def _status(_args: argparse.Namespace) -> int:
    from importlib.metadata import version

    from contextmenuhelper import menu, registry, report
    from contextmenuhelper.plugins import discover

    _log_to_terminal()
    print(f"contextmenuhelper {version('contextmenuhelper')}, installed in {sys.prefix}")

    plugins = discover()
    print("\nPlugins:")
    for plugin in plugins:
        source = plugin.dist if plugin.is_script else f"{plugin.dist} {plugin.version}"
        print(f"  {plugin.id}, from {source}")
        for command in plugin.commands():
            shift = ", with Shift held down" if command.shift_only else ""
            print(f"    {command.title} (on {', '.join(_places(command))}{shift})")

    if not plugins:
        print("  none")

    menus = registry.registered()
    print(f'\nThe "{menu.TITLE}" menu:')
    _print_menus(menus)

    problems = _try_out(menus)
    elsewhere = [python for python in _pythons(menus) if python != menu.interpreter()]
    if elsewhere:
        # Another Python's plugins are its own business: _try_out() has checked its commands are all there
        print("  That isn't this Python, so the plugins above, which are this one's, may not be the menu's.")
    elif menus != menu.layout(plugins, *_pythons(menus)):  # This Python, spelled as the menu has it, like c:\ for C:\
        problems.append("The menu doesn't match the plugins installed here.")

    if problems:
        fix = _register_command(elsewhere[0] if len(elsewhere) == 1 else None)
        print("\n" + "\n".join(problems), f"Run {fix} to fix it.")

    print(f"\nLog: {report.log_file()}")
    return 1 if problems else 0


def _preview(args: argparse.Namespace) -> int:
    from contextmenuhelper import menu
    from contextmenuhelper.preview import context_menu, render

    paths = [Path(path) for path in args.paths]
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        print("Not there:", ", ".join(missing))
        return 1

    try:
        lines = context_menu(paths, shift=args.shift)
    except ValueError as exc:
        print(exc)
        return 1

    if not args.all:
        lines = tuple(line for line in lines if line.text == menu.TITLE)
        if not lines:
            print(f'Explorer shows no "{menu.TITLE}" menu for {"these items" if len(paths) > 1 else "that"}.')
            return 1

    print("\n".join(render(lines)))
    return 0


def _scripts(_args: argparse.Namespace) -> int:
    from contextmenuhelper.plugins import scripts_folder

    folder = scripts_folder()
    folder.mkdir(parents=True, exist_ok=True)
    print(f"Scripts of your own go in {folder}.")
    print("Run register again after adding one, to put it in the menu.")
    os.startfile(folder)
    return 0


def _run(command_id: str, paths: list[str], *, collect: bool = False, background: bool = False) -> int:
    """Run a command, as the menu does. Returns the exit code"""
    from contextmenuhelper import report

    report.dpi_aware()
    # Made absolute by normpath(), which keeps every name as it is, unlike abspath(): that drops a dot or a space from
    #   the end of each name, as Windows does, which would make Data.\Foo into Data\Foo, a different folder. (And not
    #   resolve(), which would swap a link for its target.)
    paths = [os.path.normpath(Path.cwd() / path) for path in paths]
    try:
        if not collect:
            # Uncollected, each selected item gets a run of its own, so an item the command isn't for is no news: the
            #   items it is for are in runs of their own. A background's run has the whole of it, though
            return _run_batch(command_id, paths, background=background, whole=background)

        from contextmenuhelper.collector import gather

        return gather(command_id, paths, lambda batch: _run_batch(command_id, batch)) or 0
    except Exception as exc:  # ruff: ignore[catch-exception-or-base-exception] - logged with its traceback, below
        # Before the command could even start, which would otherwise end with nothing to show for it
        report.logger(__name__).exception("Couldn't start %s on %s", command_id, paths)
        report.show(command_id, f"{type(exc).__name__}: {exc}\n\nThe details are in {report.log_file()}")
        return 1


def _run_batch(command_id: str, paths: list[str], *, background: bool = False, whole: bool = True) -> int:
    """
    Run a command on some paths, telling the user about any problem.

    Args:
        command_id: The command's full id.
        paths: The paths, made absolute.
        background: Whether the path is the folder whose background was right-clicked.
        whole: Whether the paths are the whole selection, rather than one item of it.

    Returns:
        The exit code.
    """
    from contextmenuhelper import report
    from contextmenuhelper.api import CommandError
    from contextmenuhelper.fileops import unusable_name
    from contextmenuhelper.plugins import PluginError, find

    log = report.logger(__name__)
    log.info("Running %s on %d path(s): %s", command_id, len(paths), paths)
    try:
        _plugin, command = find(command_id)
    except PluginError as exc:
        log.warning("%s: %s", command_id, exc)
        message = f"{exc}\n\nIf that's from the menu, run {_register_command()} to bring the menu up to date."
        report.show(command_id, message)
        return 1

    unusable = [path for path in paths if unusable_name(path)]
    if unusable:
        log.warning("%s: names Windows can't work with in %s", command_id, unusable)
        message = "Windows can't work with a name that ends in a dot or a space, so nothing was done:"
        report.show(command.title, "\n".join([message, *unusable]), error=False)
        return 1

    mine = _matching(command, paths, background=background)
    if not mine:
        log.warning("%s: nothing it works on in %s", command_id, paths)
        if any(Path(path).exists() for path in paths):
            message = f"{command.title} works on {' or '.join(_places(command))}, and nothing selected is one."
        else:
            message = f"Not there anymore: {', '.join(paths)}"

        report.show(command.title, message, error=False, box=whole)
        return 1

    try:
        command().run(mine)
    except CommandError as exc:
        log.warning("%s: %s", command_id, exc)
        report.show(command.title, str(exc), error=False)
        return 1
    except Exception as exc:
        log.exception("%s failed", command_id)
        report.show(command.title, f"{type(exc).__name__}: {exc}\n\nThe details are in {report.log_file()}")
        return 1

    log.info("%s finished", command_id)
    return 0


def _places(command: type[Command]) -> list[str]:
    """What a command works on, for a message: "folders", or ".jpg, .png files", and so on"""
    places = [_PLACES[target] for target in command.targets]
    if command.file_types and Target.FILES in command.targets:
        places[command.targets.index(Target.FILES)] = f"{', '.join(command.file_types)} files"

    return places


def _matching(command: type[Command], paths: Iterable[str], *, background: bool) -> list[Path]:
    """
    The paths a command works on.

    Explorer picks the commands it shows from the item that was right-clicked, but hands over everything selected, so a
        command for folders is given the files in a selection that holds both, and a command for .jpg files is given
        the other files selected with them.

    Returns:
        A background's folder, if the command is for backgrounds. Otherwise, the drives among the paths if the command
            is for drives, the folders if it's for folders, and the files if it's for files, of its file types if it has
            any.
    """
    if background:
        return [Path(path) for path in paths if Target.BACKGROUND in command.targets]

    def matches(path: Path) -> bool:
        if path.parent == path:  # The root of a drive, like C:\, which is no folder a command for folders should get
            return Target.DRIVES in command.targets and path.is_dir()

        if path.is_dir():
            return Target.FOLDERS in command.targets

        if not path.is_file() or Target.FILES not in command.targets:
            return False

        # As Explorer sees it: from the last dot on, even in a name like .jpg, where pathlib sees no suffix at all
        extension = path.name[path.name.rfind(".") :].lower() if "." in path.name else ""
        return not command.file_types or extension in command.file_types

    return [path for path in map(Path, paths) if matches(path)]


def _register_command(python: Path | None = None) -> str:
    """The command that registers the menu for a Python, by default the one running this, to put in a message"""
    python = python or Path(sys.executable)
    console = python.with_name("python.exe")  # Rather than pythonw.exe, which the menu runs, and which prints nothing
    return f'"{console if console.is_file() else python}" -m contextmenuhelper register'


def _try_out(menus: dict[Target, Branch]) -> list[str]:
    """
    Start each Python the menu runs the way the menu does, and find each of the menu's commands in it.

    Returns:
        What went wrong, if anything: a Python that isn't there, or that can't import contextmenuhelper, load a plugin,
            or find a command.
    """
    import subprocess

    from contextmenuhelper import menu

    commands = sorted({entry.id for entry in menu.entries(menus.values())})
    code = "import sys\nfrom contextmenuhelper.plugins import find\nfor command in sys.argv[1:]:\n    find(command)"
    problems = []
    for python in _pythons(menus):
        if not python.is_file():
            problems.append(f"The menu runs {python}, which isn't there anymore.")
            continue

        try:
            result = subprocess.run(
                [python, *menu.FLAGS, "-c", code, *commands], capture_output=True, text=True, timeout=60, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            problems.append(f"The menu runs {python}, which won't start: {exc}")
            continue

        if result.returncode:
            error = result.stderr.strip().splitlines()[-1:] or [f"it exited with {result.returncode}"]
            problems.append(f"The menu runs {python}, which can't load the menu's commands: {error[0]}")

    return problems


def _print_menus(menus: dict[Target, Branch]) -> None:
    from contextmenuhelper import registry

    if not menus:
        print("  isn't registered")
        return

    crowded = False
    for target, root in menus.items():
        left_out = registry.left_out(target, root)
        crowded |= bool(left_out)
        print(f"  On {_PLACES[target]}:")
        _print_nodes(root.items, "    ", left_out)

    print("  Its commands run", " and ".join(str(python) for python in _pythons(menus)))
    if crowded:
        print(f"  Explorer only shows the first {registry.MAX_ITEMS} items, counting submenus and what's in them")


def _pythons(menus: dict[Target, Branch]) -> list[Path]:
    """The Pythons a menu's commands run"""
    from contextmenuhelper import menu

    return sorted({menu.interpreter_of(entry.command) for entry in menu.entries(menus.values())})


def _print_nodes(nodes: tuple[Node, ...], indent: str, left_out: dict[str, list[str]]) -> None:
    """Print some of a menu, marking the commands in left_out, as registry.left_out() gives them"""
    from contextmenuhelper import menu

    for node in nodes:
        if node.separator_before:
            print(f"{indent}-----")

        shift = "  (with Shift)" if node.shift_only else ""
        if isinstance(node, menu.Branch):
            print(f"{indent}{node.title} >{shift}")
            _print_nodes(node.items, f"{indent}  ", left_out)
            continue

        note = ""
        if node.id in left_out:
            file_types = left_out[node.id]
            note = "  (left out)" if "" in file_types else f"  (left out on {', '.join(file_types)} files)"

        print(f"{indent}{node.title}  [{node.id}]{shift}{note}")


def _log_to_terminal() -> None:
    """Show warnings, like a plugin that won't load, on the terminal"""
    import logging

    logging.basicConfig(level=logging.WARNING, format="%(message)s")
