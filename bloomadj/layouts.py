"""Named workspaces: how many panes, the command in each, and which panes are linked."""
from __future__ import annotations

import json
import re
import time

from . import store
from .config import BadInput, settings

BUILT_IN = {
    "Morning": {"count": 6, "cmds": ["HOME", "FUT", "TOP", "ECO", "WIRP", "W"], "links": ["", "", "", "", "", ""]},
    "Earnings": {"count": 4, "cmds": ["ERN", "AAPL GP", "AAPL ANR", "AAPL CN"], "links": ["A", "A", "A", "A"]},
    "One stock": {"count": 6, "cmds": ["AAPL DES", "AAPL GP", "AAPL RV", "AAPL FA", "AAPL OMON", "AAPL CF"], "links": ["A"] * 6},
    "Rates": {"count": 4, "cmds": ["GC", "WIRP", "ECO", "TLT GP"], "links": ["", "", "", ""]},
    "Research": {"count": 4, "cmds": ["BTR", "LIVE", "BT", "EQS"], "links": ["", "", "", ""]},
}


def listing() -> list[dict]:
    with store.db() as c:
        mine = [{"name": r["name"], "mine": True, **json.loads(r["body"])} for r in c.execute("SELECT name, body FROM layouts ORDER BY name")]
    sym = "NVLO" if settings.demo else "AAPL"
    swap = {"TOP": "MOST", "ECO": "SECT", "WIRP": "GC", "ERN": "MOST", "LIVE": "IMAP", f"{sym} CF": f"{sym} HP", f"{sym} CN": f"{sym} RV", f"{sym} ANR": f"{sym} FA", "GC": "WEI"} if settings.demo else {}
    cmds = lambda b: [swap.get(c, c) if c != "GC" or "WIRP" in b["cmds"] else c for c in (x.replace("AAPL", sym) for x in b["cmds"])]       # the demo has no news, calendars or filings
    return mine + [{"name": n, "mine": False, **b, "cmds": cmds(b)} for n, b in BUILT_IN.items() if n.lower() not in {m["name"].lower() for m in mine}]


def save(name: str, count: int, cmds: list[str], links: list[str]) -> None:
    name = re.sub(r"\s+", " ", name).strip()
    if not re.fullmatch(r"[\w &+\-]{1,24}", name):
        raise BadInput("a layout name is 1 to 24 letters, numbers or spaces")
    if count not in (1, 2, 4, 6) or len(cmds) != count:
        raise BadInput("a layout has 1, 2, 4 or 6 panes")
    body = {"count": count, "cmds": [x[:300] for x in cmds], "links": [x if x in ("A", "B", "C") else "" for x in (links + [""] * count)[:count]]}
    with store.db(write=True) as c:
        if c.execute("SELECT COUNT(*) FROM layouts").fetchone()[0] >= 50:
            raise BadInput("50 saved layouts is the limit")
        c.execute("DELETE FROM layouts WHERE name=? COLLATE NOCASE", (name,))
        c.execute("INSERT INTO layouts VALUES(?,?,?)", (name, json.dumps(body), time.time()))


def remove(name: str) -> None:
    with store.db(write=True) as c:
        c.execute("DELETE FROM layouts WHERE name=? COLLATE NOCASE", (name,))
