"""Write the files a public copy needs, and nothing else: `python -m bloomadj.publish FOLDER`.

An explicit list on purpose. The database also holds the owner's watchlist, positions, alerts and layouts, so only
the forward-test rows leave it.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from . import live, repair, screen, suite

FILES = (screen.path, suite.path, repair.path)


def publish(to: Path) -> list[str]:
    to.mkdir(parents=True, exist_ok=True)
    to.chmod(0o755)                         # the public copy runs as another user
    done = []
    for src in (f() for f in FILES):
        if src.exists():
            shutil.copyfile(src, to / (src.name + ".tmp"))
            done.append(src.name)
    (to / "live.json.tmp").write_text(json.dumps(live.rows()))
    done.append("live.json")
    for n in done:
        (to / (n + ".tmp")).chmod(0o644)
        (to / (n + ".tmp")).replace(to / n)
    return done


if __name__ == "__main__":
    print("published", ", ".join(publish(Path(sys.argv[1]))))
