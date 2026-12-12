"""
contextmenuhelper: a "Python" submenu in the Windows Explorer context menu, filled by plugins.

A plugin is an installed distribution that names its menu under the "contextmenuhelper.plugins" entry point group: a
    Command subclass, or a list of them, with Separator() and Submenu among them. `contextmenuhelper register` puts
    every installed plugin's commands into the menu, each plugin in a section of its own.
"""

from contextmenuhelper.api import Command, CommandError, MenuItem, Separator, Submenu, Target

__all__ = ["Command", "CommandError", "MenuItem", "Separator", "Submenu", "Target"]
