"""Alerts: checked by a background thread, shown in the terminal and pushed to a phone through ntfy.

Every alert fires on the way in, not while it stays true: a price alert re-arms only after the price has
gone back across the line, a percent-move alert fires once a session, a screen alert names only newcomers.
"""
from __future__ import annotations

import json
import time

import httpx
import pandas as pd

from . import feeds, indicators as ta, screen, store
from .config import BadInput, norm_symbol, settings
from .lake import load

KINDS = {"price": "Price", "move": "Move today, %", "rsi": "RSI 14", "screen": "Screener"}
listeners: list = []            # callables given each fired alert (the streaming hub registers one)


def listing() -> dict:
    with store.db() as c:
        a = [dict(r) | {"state": None} | {"armed": json.loads(r["state"] or "{}").get("armed")} for r in c.execute("SELECT * FROM alerts ORDER BY id DESC")]
        log = [dict(r) for r in c.execute("SELECT * FROM alert_log ORDER BY id DESC LIMIT 40")]
    return {"alerts": a, "log": log, "push": {"on": bool(settings.ntfy_topic), "server": settings.ntfy_server, "topic": settings.ntfy_topic}, "public": settings.public}


def describe(a: dict) -> str:
    if a["kind"] == "screen":
        return f"New on screen: {a['rules']}"
    side = "above" if a["op"] == ">" else "below"
    return {"price": f"{a['symbol']} {side} {a['value']:g}", "move": f"{a['symbol']} moves {a['value']:g}% in a day", "rsi": f"{a['symbol']} RSI {side} {a['value']:g}"}[a["kind"]]


def add(kind: str, symbol: str | None, op: str, value: float | None, rules: str) -> dict:
    if kind not in KINDS:
        raise BadInput("alert must be price, move, rsi or screen")
    most = 20 if settings.public else 100
    with store.db() as c:
        if c.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] >= most:
            raise BadInput(f"{most} alerts is the limit; remove one first")
    if kind == "screen":
        rules = ",".join(r.strip() for r in rules.split(",") if r.strip())
        if not rules:
            raise BadInput("give the screen at least one rule, such as rsi<30")
        screen.query(rules.split(","), "stock", "", "mcap", True, 1)      # raises on a rule it cannot read
        symbol, op, value = None, "", None
    else:
        symbol, rules = norm_symbol(symbol or ""), ""
        load(symbol)
        if value is None or (kind != "move" and op not in (">", "<")):
            raise BadInput("an alert needs a level")
        if kind == "rsi" and not 0 < value < 100:
            raise BadInput("RSI runs from 0 to 100")
        if kind in ("move", "price") and value <= 0:
            raise BadInput("the level must be above zero")
        op = "" if kind == "move" else op
    with store.db(write=True) as c:
        i = c.execute("INSERT INTO alerts(kind,symbol,op,value,rules,state,created) VALUES(?,?,?,?,?,?,?)", (kind, symbol, op, value, rules, "{}", time.time())).lastrowid
    return {"id": i}


def remove(i: int) -> None:
    with store.db(write=True) as c:
        c.execute("DELETE FROM alerts WHERE id=?", (i,))


def push(title: str, body: str) -> tuple[bool, str]:
    if not settings.ntfy_topic:
        return False, "on screen only" if settings.public else "phone push is not set up"
    if settings.offline:
        return False, "offline"
    try:
        # JSON form: header values would have to be ASCII
        httpx.post(settings.ntfy_server, json={"topic": settings.ntfy_topic, "title": title, "message": body, "tags": ["chart_with_upwards_trend"]}, timeout=15).raise_for_status()
        return True, ""
    except Exception as ex:
        return False, f"{type(ex).__name__}: {str(ex)[:120]}"


def fire(alert_id: int | None, title: str, body: str) -> dict:
    ok, why = push(title, body)
    row = {"at": time.time(), "alert": alert_id, "title": title, "body": body, "pushed": int(ok), "note": why}
    with store.db(write=True) as c:
        c.execute("INSERT INTO alert_log(at,alert,title,body,pushed,note) VALUES(?,?,?,?,?,?)", tuple(row.values()))
        c.execute("DELETE FROM alert_log WHERE id <= (SELECT MAX(id) FROM alert_log) - 500")
        if alert_id:
            c.execute("UPDATE alerts SET fired=?, fires=fires+1 WHERE id=?", (row["at"], alert_id))
    for f in listeners:
        f(row)
    return row


def live_rsi(sym: str, last: float, day: str) -> float:
    c = load(sym)["close"].iloc[-250:]
    if pd.Timestamp(day) > c.index[-1]:
        c = pd.concat([c, pd.Series([last], index=[pd.Timestamp(day)])])
    return float(ta.rsi(c).iloc[-1])


def judge(a: dict, q: dict | None, hits: list[str] | None, as_of: str | None) -> tuple[dict, tuple[str, str] | None]:
    """Pure decision: (new state, message or None). `q` is a fresh quote, `hits` the symbols on the screen."""
    st = json.loads(a["state"] or "{}")
    if a["kind"] == "screen":
        if hits is None or st.get("as_of") == as_of:
            return st, None
        new = [s for s in hits if s not in st["seen"]] if "seen" in st else []
        msg = (describe(a), f"{len(new)} new: {', '.join(new[:12])}{' and more' if len(new) > 12 else ''}") if new else None
        return {"as_of": as_of, "seen": hits, "armed": True}, msg
    if not q or q.get("last") is None:
        return st, None
    day = pd.Timestamp(q["time"], unit="s", tz="America/New_York").strftime("%Y-%m-%d") if q.get("time") else ""
    now = f"{a['symbol']} {q['last']:,.2f} ({q.get('pct') or 0:+.2f}% today)"
    if a["kind"] == "move":
        today = pd.Timestamp.now(tz="America/New_York").strftime("%Y-%m-%d")      # before the open, Yahoo still reports yesterday's move
        hit = day == today and abs(q.get("pct") or 0) >= a["value"] and st.get("day") != day
        return {"day": day if hit else st.get("day"), "armed": hit is False and st.get("day") != day}, (f"{a['symbol']} moved {q['pct']:+.1f}%", now) if hit else None
    x = q["last"] if a["kind"] == "price" else live_rsi(a["symbol"], q["last"], day)
    true = x > a["value"] if a["op"] == ">" else x < a["value"]
    msg = (describe(a), now + (f", RSI {x:.0f}" if a["kind"] == "rsi" else "")) if true and st.get("armed") else None
    return {"armed": not true}, msg


def check() -> int:
    """One pass over every alert. A stale quote can neither fire nor arm anything."""
    with store.db() as c:
        al = [dict(r) for r in c.execute("SELECT * FROM alerts")]
    if not al:
        return 0
    syms, q = sorted({a["symbol"] for a in al if a["symbol"]}), {}
    if syms:
        r = feeds.quotes(syms)
        q = {} if r["meta"]["stale"] else r["data"]
    fired = 0
    for a in al:
        try:
            hits = as_of = None
            if a["kind"] == "screen" and screen.table() is not None:
                d = screen.query(a["rules"].split(","), "stock", "", "mcap", True, 500)
                hits, as_of = [x["symbol"] for x in d["rows"]], str(d["as_of"])
            st, msg = judge(a, q.get(a["symbol"]), hits, as_of)
            with store.db() as c:
                c.execute("UPDATE alerts SET state=?, checked=? WHERE id=?", (json.dumps(st), time.time(), a["id"]))
            if msg:
                fire(a["id"], *msg)
                fired += 1
        except Exception as ex:
            print("alert", a["id"], type(ex).__name__, ex, flush=True)
    return fired
