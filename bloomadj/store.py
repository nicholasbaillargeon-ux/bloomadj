"""SQLite state: watchlist, portfolio positions, and the ledger of every backtest ever tried here."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import public
from .config import settings

_lock = threading.RLock()
DEFAULT_WATCH = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "JPM", "XOM", "GLD", "TLT", "BTC-USD"]


@contextmanager
def db(write: bool = False):
    """`write` matters only to the public copy, which gives a visitor a file the first time they save something."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with _lock:
        path = public.database(write) or ":memory:" if settings.public else settings.data_dir / "terminal.sqlite3"
        c = sqlite3.connect(path, timeout=15)
        c.row_factory = sqlite3.Row
        try:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS watch(symbol TEXT PRIMARY KEY, pos INTEGER);
              CREATE TABLE IF NOT EXISTS positions(symbol TEXT PRIMARY KEY, qty REAL NOT NULL, cost REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
              CREATE TABLE IF NOT EXISTS trials(hash TEXT PRIMARY KEY, at REAL, strategy TEXT, config TEXT,
                                                sharpe_daily REAL, runs INTEGER DEFAULT 1);
              CREATE TABLE IF NOT EXISTS layouts(name TEXT PRIMARY KEY, body TEXT NOT NULL, at REAL);
              CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, symbol TEXT, op TEXT, value REAL, rules TEXT,
                                                state TEXT, created REAL, checked REAL, fired REAL, fires INTEGER DEFAULT 0);
              CREATE TABLE IF NOT EXISTS alert_log(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, alert INTEGER, title TEXT, body TEXT, pushed INTEGER, note TEXT);
              CREATE TABLE IF NOT EXISTS live(id INTEGER PRIMARY KEY AUTOINCREMENT, strategy TEXT NOT NULL, bar TEXT NOT NULL, at REAL NOT NULL,
                                              on_time INTEGER NOT NULL, config TEXT NOT NULL, weights TEXT, code TEXT, prev TEXT, hash TEXT, UNIQUE(strategy, bar));""")
            with c:
                yield c
        finally:
            c.close()


def _seed(c) -> None:
    if not c.execute("SELECT 1 FROM kv WHERE k='watch_seeded'").fetchone():
        c.executemany("INSERT OR IGNORE INTO watch VALUES(?,?)", [(s, i) for i, s in enumerate(DEFAULT_WATCH)])
        c.execute("INSERT INTO kv VALUES('watch_seeded','1')")


def watchlist() -> list[str]:
    if settings.demo:
        from .demo import WATCH
        return WATCH
    with db() as c:
        _seed(c)
        return [r["symbol"] for r in c.execute("SELECT symbol FROM watch ORDER BY pos, symbol")]


def watch_add(sym: str) -> None:
    with db(write=True) as c:
        _seed(c)
        n = c.execute("SELECT COALESCE(MAX(pos),0)+1 FROM watch").fetchone()[0]
        c.execute("INSERT OR IGNORE INTO watch VALUES(?,?)", (sym, n))


def watch_remove(sym: str) -> None:
    with db(write=True) as c:
        _seed(c)
        c.execute("DELETE FROM watch WHERE symbol=?", (sym,))


def positions() -> list[dict]:
    if settings.demo:
        return []
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM positions ORDER BY symbol")]


def position_set(sym: str, qty: float, cost: float) -> None:
    with db(write=True) as c:
        if qty == 0:
            c.execute("DELETE FROM positions WHERE symbol=?", (sym,))
        else:
            c.execute("INSERT INTO positions VALUES(?,?,?) ON CONFLICT(symbol) DO UPDATE SET qty=excluded.qty, cost=excluded.cost", (sym, qty, cost))


def record_trial(strategy: str, config: dict, sharpe_daily: float) -> None:
    """Re-running an identical configuration is not a new trial; changing any input is."""
    if settings.demo or (settings.public and not public.visitor.get()):
        return                  # strangers share the demo; one visitor's tries are not another's
    blob = json.dumps({"s": strategy, **config}, sort_keys=True, default=str)
    h = hashlib.sha1(blob.encode()).hexdigest()
    with db(write=True) as c:
        c.execute("INSERT INTO trials(hash,at,strategy,config,sharpe_daily) VALUES(?,?,?,?,?) "
                  "ON CONFLICT(hash) DO UPDATE SET runs=runs+1, sharpe_daily=excluded.sharpe_daily", (h, time.time(), strategy, blob, sharpe_daily))


def trial_sharpes() -> list[float]:
    with db() as c:
        return [r[0] for r in c.execute("SELECT sharpe_daily FROM trials WHERE sharpe_daily IS NOT NULL")]
