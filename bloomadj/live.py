"""Forward test: every strategy, default settings, signals written down before the open they trade at.

The rows are append-only and each carries the hash of the one before it, so an edited or deleted signal
breaks the chain. A signal recorded after the bell it needed is marked late and never traded: no back-fill.
P&L is not stored. It is recomputed from the recorded signals by the same engine the backtests use.

Run as `python -m bloomadj.live`; the app does that in a child process whenever the lake has a new bar.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import sessions, stats, store
from .config import settings
from .engine import Costs, run
from .lake import load, panel, risk_free
from .strategies import REGISTRY

COST_BPS = 5.0
_CODE = ["strategies.py", "ml.py", "indicators.py", "optimize.py"]


def code_hash() -> str:
    here = Path(__file__).parent
    return hashlib.sha256(b"".join((here / f).read_bytes() for f in _CODE)).hexdigest()[:10]


def _digest(r: dict) -> str:
    return hashlib.sha256(json.dumps([r[k] for k in ("strategy", "bar", "at", "on_time", "config", "weights", "code", "prev")]).encode()).hexdigest()


def rows() -> list[dict]:
    if settings.public:                     # a read-only copy of the owner's ledger, not a second one
        try:
            return json.loads((settings.shared_dir / "live.json").read_text())
        except (OSError, ValueError):
            return []
    with store.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM live ORDER BY id")]


def chain_ok(rs: list[dict]) -> bool:
    prev = ""
    for r in rs:
        if r["prev"] != prev or r["hash"] != _digest(r):
            return False
        prev = r["hash"]
    return True


def _append(strategy, bar, at, on_time, config, weights, code) -> None:
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        last = c.execute("SELECT hash FROM live ORDER BY id DESC LIMIT 1").fetchone()
        r = {"strategy": strategy, "bar": bar, "at": at, "on_time": int(on_time), "config": config, "weights": weights, "code": code, "prev": last["hash"] if last else ""}
        try:
            c.execute("INSERT INTO live(strategy,bar,at,on_time,config,weights,code,prev,hash) VALUES(?,?,?,?,?,?,?,?,?)", (*r.values(), _digest(r)))
        except sqlite3.IntegrityError:
            pass                            # another process wrote this bar first


def record(now: float | None = None, only: list[str] | None = None) -> list[str]:
    """Write today's signal for each strategy that does not have one. Returns what happened, for the log."""
    now, code, out = now or time.time(), code_hash(), []
    newest = load("SPY").index[-1]
    bar, on_time = newest.strftime("%Y-%m-%d"), now < sessions.open_after(newest)
    done: dict[str, list[dict]] = {}
    for r in rows():
        done.setdefault(r["strategy"], []).append(r)
    for s in REGISTRY.values():
        mine = done.get(s.id, [])
        if (only and s.id not in only) or any(r["bar"] == bar for r in mine):
            continue
        if not on_time:
            if mine:                        # before the first on-time signal there is nothing to be late for
                _append(s.id, bar, now, False, mine[-1]["config"], None, code)
                out.append(f"{s.id}: late")
            continue
        p = panel(s.symbols)
        if any(load(x).index[-1] != newest for x in s.symbols):
            out.append(f"{s.id}: waiting for prices")      # the nightly download is still running
            continue
        q = s.resolve(None)
        tg = s.fn(p, q)
        live = np.flatnonzero(~tg.isna().all(axis=1).to_numpy())
        if not len(live):
            continue
        good = [r for r in mine if r["on_time"]]
        gap = not good or sessions.next_session(good[-1]["bar"]) != newest or good[-1]["id"] != mine[-1]["id"]
        # After a gap, or on day one, take the position the strategy already holds; otherwise only act when it acts
        i = live[-1] if gap or live[-1] == len(tg) - 1 else None
        w = None if i is None else json.dumps({k: round(float(v), 8) for k, v in tg.iloc[i].fillna(0).items() if abs(v) > 1e-9}, sort_keys=True)
        cfg = json.dumps({"symbols": s.symbols, "params": q, "cost_bps": COST_BPS}, sort_keys=True)
        _append(s.id, bar, now, True, cfg, w, code)
        out.append(f"{s.id}: {'hold' if w is None else w}")
    return out


def _measure(eq: pd.Series, rf: pd.Series | None = None) -> dict:
    r = eq.pct_change().dropna()
    n = len(r)
    ex = (r - (rf.reindex(r.index).fillna(0) if rf is not None else 0)).to_numpy()
    ok = n >= 20 and np.std(ex) > 1e-12
    return {"days": n, "ret": float(eq.iloc[-1] / eq.iloc[0] - 1) if n else None, "max_dd": float(stats.drawdown(eq).min()) if n else None,
            "sharpe": float(stats.sharpe(ex)) if ok else None, "psr": float(stats.psr(ex)) if ok and n >= 60 else None}


def track(backtest: dict[str, float] | None = None, algo: list[dict] | None = None, algo_name: str = "") -> dict:
    rs = rows()
    by: dict[str, list[dict]] = {}
    for r in rs:
        by.setdefault(r["strategy"], []).append(r)
    spy = load("SPY")
    out = []
    for sid, mine in by.items():
        s = REGISTRY.get(sid)
        if not s:
            continue
        syms = json.loads(mine[0]["config"])["symbols"]
        p = panel(syms)
        first = pd.Timestamp(next(r["bar"] for r in mine if r["on_time"]))
        o, c = p.open.loc[first:], p.close.loc[first:]
        tg = pd.DataFrame(np.nan, index=c.index, columns=syms)
        for r in mine:
            d = pd.Timestamp(r["bar"])
            if r["on_time"] and r["weights"] is not None and d in tg.index:
                tg.loc[d] = pd.Series(json.loads(r["weights"])).reindex(syms).fillna(0.0)
        res = run(o, c, tg, risk_free(p.index)[0].loc[first:], Costs(trade_bps=json.loads(mine[0]["config"])["cost_bps"]))
        b = spy["close"].reindex(c.index).ffill() / spy["open"].reindex(c.index).iloc[1] if len(c) > 1 else pd.Series(1.0, index=c.index)
        if len(b):
            b.iloc[0] = 1.0                 # both books buy at the first open after the first signal
        wt = {k: float(v) for k, v in res.weights.iloc[-1].items() if abs(v) > 1e-4}
        last = next(r for r in reversed(mine) if r["on_time"])
        out.append({"id": sid, "name": s.name, "family": s.family, "since": first.strftime("%Y-%m-%d"), "dates": [d.strftime("%Y-%m-%d") for d in c.index],
                    "equity": res.equity.round(6).tolist(), "spy": b.round(6).tolist(), **_measure(res.equity, res.rf), "spy_ret": float(b.iloc[-1] - 1),
                    "backtest_sharpe": (backtest or {}).get(sid), "late": sum(not r["on_time"] for r in mine), "signals": sum(r["on_time"] for r in mine),
                    "codes": len({r["code"] for r in mine}), "holding": wt, "next": json.loads(last["weights"]) if last["weights"] and last["bar"] == c.index[-1].strftime("%Y-%m-%d") else None})
    a = None
    if algo:
        e = pd.Series([x["value"] for x in algo], index=pd.to_datetime([x["date"] for x in algo]))
        b = spy["close"].reindex(e.index).ffill()
        a = {"id": "algo", "name": algo_name, "family": "Outside account", "since": algo[0]["date"], "dates": [x["date"] for x in algo], "equity": (e / e.iloc[0]).round(6).tolist(),
             "spy": (b / b.iloc[0]).round(6).tolist() if b.notna().all() else None, **_measure(e), "spy_ret": float(b.iloc[-1] / b.iloc[0] - 1) if b.notna().all() else None}
    newest = spy.index[-1]
    return {"strategies": out, "algo": a, "chain_ok": chain_ok(rs), "head": rs[-1]["hash"][:16] if rs else None, "rows": len(rs), "lake_bar": newest, "cost_bps": COST_BPS,
            "log": [{k: r[k] for k in ("strategy", "bar", "at", "on_time", "weights", "code")} for r in rs[-40:]][::-1]}


def main() -> None:
    os.nice(10)
    for line in record():
        print("live:", line)


if __name__ == "__main__":
    main()
