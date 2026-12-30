"""
One of the processes Explorer starts for a selection, for test_collector.

Usage: collector_child.py SPOOL OUT ITEM PATIENCE LATE [GO]. It takes LATE seconds to get going. Whenever it's the
    leader, it appends each batch it runs to OUT as a line of JSON, first waiting for the file GO to turn up, if it's
    given one, like a command that takes a while.
"""

import json
import sys
import time

from pathlib import Path

from contextmenuhelper.collector import gather

spool, out, item, patience, late, *go = sys.argv[1:]


def run(batch: list[str]) -> int:
    while go and not Path(go[0]).exists():
        time.sleep(0.05)

    with Path(out).open("a", encoding="utf-8") as file:
        file.write(json.dumps(batch) + "\n")

    return 0


time.sleep(float(late))
gather("test", [item], run, spool=Path(spool), patience=float(patience))
