# contextmenuhelper

contextmenuhelper adds a "Python" submenu to the Windows Explorer right-click menu,
    and lets Python packages add their own commands to it.
Every plugin's commands land in the same submenu, so the right-click menu doesn't fill up with Python things.

![The Python submenu on a folder, with the folderextract plugin's command](https://github.com/rheard/markdown/blob/main/contextmenuhelper/menu.png?raw=true)

## Install

```bash
python -m pip install contextmenuhelper contextmenuhelper-folderextract
python -m contextmenuhelper register
```

`register` adds the menu for the current user, so it doesn't need admin rights.
Run it again whenever you install, upgrade or remove a plugin, or upgrade contextmenuhelper.

The menu runs the Python that `register` ran from, which is why it's run with `python -m` above.
If that Python is uninstalled, the menu stops working until you install contextmenuhelper somewhere else
    and register again. `python -m contextmenuhelper status` will tell you if that's happened.
If you install tools with pipx or `uv tool`, plugins have to go in the same environment as contextmenuhelper,
    as with `pipx inject contextmenuhelper contextmenuhelper-folderextract`.

To uninstall, take the menu out first:

```bash
python -m contextmenuhelper unregister
python -m pip uninstall contextmenuhelper contextmenuhelper-folderextract
```

If contextmenuhelper is already gone, its menu is still there, doing nothing. This takes it out:

```bash
reg delete "HKCU\Software\Classes\Directory\shell\ContextMenuHelper" /f
reg delete "HKCU\Software\Classes\*\shell\ContextMenuHelper" /f
reg delete "HKCU\Software\Classes\Directory\Background\shell\ContextMenuHelper" /f
reg delete "HKCU\Software\Classes\Drive\shell\ContextMenuHelper" /f
reg delete "HKCU\Software\Classes\Folder\shell\ContextMenuHelper" /f
reg delete "HKCU\Software\Classes\AllFilesystemObjects\shell\ContextMenuHelper" /f
```

Not every menu has all six keys, so some lines may say they can't find theirs, which is fine.
Its log is in `%LOCALAPPDATA%\contextmenuhelper`, which can go too.

## Usage

Right-click some folders, files or drives, or the empty space in a folder,
    and the plugins' commands are under "Python".
Windows 11 puts it under "Show more options" (Shift+right-click goes straight there),
    unless you've switched back to the classic menu.
Explorer leaves it out when more than 100 items are selected.
It also only shows the first 16 items in it, counting submenus and what's in them.
`register` and `status` mark any commands that are left out.

```bash
python -m contextmenuhelper status                 # what's installed, what the menu holds, and whether it works
python -m contextmenuhelper preview PATH           # the menu Explorer would show for PATH, without right-clicking
python -m contextmenuhelper run COMMAND PATH...    # run a command from the terminal, which prints any problems
python -m contextmenuhelper scripts                # open the folder for scripts of your own
```

## Plugins

* [contextmenuhelper-folderextract](https://github.com/rheard/contextmenuhelper-folderextract): Extract folder(s) here,
    which empties the selected folders into the folder they're in, like 7-Zip's "Extract Here".

### Scripts of your own

A command that's just for you doesn't need a package. Save it as a `.py` file in the folder that `scripts` opens,
    which is `%APPDATA%\contextmenuhelper\scripts`, and `register` again:

```python
from datetime import date

from contextmenuhelper import Command, Target


class Today(Command):
    title = "New folder for today"
    targets = (Target.BACKGROUND,)

    def run(self, paths):
        (paths[0] / str(date.today())).mkdir(exist_ok=True)


menu = Today
```

A script is the same as a plugin's module, so everything below goes for scripts too.
They share the first section of the menu.
A click runs the file as it is at the time, so after changing a `run()` there's nothing more to do.
    After changing the menu itself, like a `title` or its `targets`, `register` again.
`register` and `status` import every script to see what's in its menu, so keep the work inside `run()`.
A script can only import what's installed in the Python that the menu runs.
One whose name starts with `_` isn't in the menu, so it can hold code for the others to share,
    with `from contextmenuhelper.scripts import _shared`.

### Writing a plugin

A plugin is any package with an entry point in the `contextmenuhelper.plugins` group,
    pointing at its menu: a `Command` subclass, or a list of them.

```toml
[project.entry-points."contextmenuhelper.plugins"]
tidy = "contextmenuhelper_tidy:menu"
```

```python
from contextmenuhelper import Command, CommandError, Separator, Submenu, Target


class Flatten(Command):
    title = "Flatten"
    icon = "imageres.dll,-5339"

    def run(self, paths):
        ...  # raise CommandError("...") to show the user a message


class ByDate(Command):
    title = "By date"
    targets = (Target.FOLDERS, Target.BACKGROUND)

    def run(self, paths):
        ...


class Shrink(Command):
    title = "Shrink"
    targets = (Target.FILES,)
    file_types = (".jpg", ".png")

    def run(self, paths):
        ...


menu = [Flatten, Separator(), Submenu("More", [ByDate, Shrink], icon="tidy.ico")]
```

Each plugin gets its own section of the menu, with a line between plugins.
Within its section, a plugin can use `Separator()` and `Submenu` however it likes.
Once it's installed, `python -m contextmenuhelper run tidy.flatten SOME_FOLDER` tries a command out,
    before it's even in the menu.

#### Notes
 * `targets` is what a command works on, which is also where it shows up: `Target.FOLDERS` (the default),
    `Target.FILES`, `Target.BACKGROUND` (right-clicking the empty space in a folder),
    or `Target.DRIVES` (right-clicking a drive itself, like C: or a USB stick, which `run()` gets as `C:\`).
    Explorer picks which commands to show from the item that was right-clicked,
    and `run()` is only given the selected items that match its targets, or for a background, its folder.
 * To find the folder a command was run in, look at what it was given: it's `paths[0].parent` for a selection,
    or `paths[0]` itself for a background. The working directory won't tell you: the menu starts every command in
    `C:\Windows\System32`, since Windows won't let a folder be renamed or deleted while it's a program's working directory.
 * `file_types` narrows a command on files down to some extensions.
    Explorer itself hides the command for other files, and hides a submenu,
    or the whole Python submenu, when nothing in it is for the file that was right-clicked.
    Explorer only sees what's after a name's last dot, so `.tar.gz` can't be one.
 * `icon` (and `Submenu`'s `icon=`) is an `.ico` file in your package, relative to the module your entry point names,
    or an icon inside a Windows file, like `shell32.dll,4` (the fifth icon) or `imageres.dll,-5339` (resource 5339).
    An `.ico` file has to be listed in your package data to be installed with it,
    as in `[tool.setuptools.package-data]`'s `contextmenuhelper_tidy = ["*.ico"]`.
    `register` warns about one that's missing, and `preview` marks the items that got an icon with `*`.
 * `shift_only = True` keeps a command out of the menu until Shift is held down as it opens,
    the way "Copy as path" was before Windows 11: for a command that's seldom wanted, or best not clicked by mistake.
    On a folder's background and on drives, Windows can only do that for a whole menu,
    so there it only works if every command is.
    `preview --shift` shows the menu as it is with Shift held down.
 * When several items are selected, `run()` is called once with all of them, in the order Explorer sorts their names in.
    Set `collect = False` to have it called once for each item instead, each in a process of its own.
 * `id` defaults to the class name in lowercase. It's saved in the registry, so keep it the same between versions.
 * The menu runs Python without a console, so `print()` goes nowhere. Raise `CommandError` to tell the user something,
    and use `logging` for the rest: problems pop up in a message box, and everything goes to
    `%LOCALAPPDATA%\contextmenuhelper\contextmenuhelper.log`.
 * `run()` can open windows of its own, to ask the user something or to show how it went:
    a message box through ctypes, or tkinter or Qt for anything more.
 * `contextmenuhelper.fileops.FileOperation` moves, copies, renames and deletes using Explorer's own copy engine,
    so you get its progress bar, its "Replace or Skip" prompts, and one Ctrl+Z to undo all of it, for free.
    `fileops.is_special_folder()` says whether a folder is one of Windows' own, like Documents or AppData, or holds one.
 * Depend on the versions of contextmenuhelper you've tried, as in `dependencies = ["contextmenuhelper>=0.1.0,<0.2"]`.
