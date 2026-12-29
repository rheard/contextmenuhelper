r"""
The user's own scripts: plugins without a package, each a .py file in %APPDATA%\contextmenuhelper\scripts.

This module stands for that folder, as a package: its __path__ is where Python looks for the modules in it, so that
    tidy.py is imported as contextmenuhelper.scripts.tidy. That keeps the folder off sys.path, where a script called
    json.py would be imported by everything that needs the real one.

There's no more to it than that, since importing a script puts its name in here, over anything already using it.
"""

import os

from pathlib import Path

# In the same AppData folder as Windows' own Send To folder, which works the same way: what's in it is in the menu
__path__ = [str(Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming", "contextmenuhelper", "scripts"))]
