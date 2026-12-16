"""Undo half-applied splits in the price lake.

The lake is topped up with a rolling window of recent bars. When a stock splits, Yahoo restates its whole
history but the top-up only replaces the window, so the two halves sit on different scales and the seam
looks like a crash. After each new bar this compares every large jump with Yahoo's own history and
records a factor where Yahoo shows no such jump. The lake itself is never written to.
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from .config import settings

UP, DOWN, LOOKBACK, BATCH = 1.4, 0.72, 400, 100        # 3-for-2 is the smallest common split
_mem: tuple[float, dict] = (0.0, {})


def path():
    return settings.shared_dir / "repairs.json"


def known() -> dict:
    """{symbol: [[date, the jump the lake shows, factor for everything before it], ...]}"""
    global _mem
    try:
        m = path().stat().st_mtime
        if _mem[0] != m:
            _mem = (m, json.loads(path().read_text()))
    except (OSError, ValueError):
        return {}
    return _mem[1]


def jumps(df: pd.DataFrame) -> pd.Series:
    r = (df["adj_close"] / df["adj_close"].shift()).tail(LOOKBACK)
    return r[(r > UP) | (r < DOWN) & (r > 0)]


def apply(df: pd.DataFrame, fixes: list) -> pd.DataFrame:
    """Raw lake bars in, bars on one scale out. A fix is skipped once its jump has gone, so a refreshed lake is safe."""
    df = df.copy()
    for day, jump, factor in fixes:
        i = int(df.index.searchsorted(pd.Timestamp(day)))
        if not 0 < i < len(df) or abs(df["adj_close"].iloc[i] / df["adj_close"].iloc[i - 1] / jump - 1) > 0.03:
            continue
        before = df.index[:i]
        for c in ("open", "high", "low", "close", "adj_close"):
            df[c] = df[c].astype(float)
            df.loc[before, c] *= factor
        df["volume"] = df["volume"].astype(float)
        df.loc[before, "volume"] /= factor
    return df


def judge(lake: pd.Series, yahoo: pd.Series, splits: pd.Series | None = None) -> list:
    """Compare each jump with the same two days at Yahoo, then with the splits Yahoo lists, which its prices sometimes lag."""
    out = []
    for day, jump in lake.items():
        y = yahoo.dropna()
        i = int(y.index.searchsorted(day))
        if not 0 < i < len(y) or y.index[i] != day or y.iloc[i - 1] <= 0:
            continue                        # Yahoo cannot confirm it, so leave the lake as it is
        real = float(y.iloc[i] / y.iloc[i - 1])
        if abs(np.log(jump / real)) > np.log(1.25):
            out.append([f"{day:%Y-%m-%d}", float(jump), float(jump / real)])
            continue
        for on, ratio in (splits.items() if splits is not None else ()):
            if ratio > 0 and abs((day - on).days) <= 4 and abs(np.log(jump * ratio)) < np.log(1.2):
                out.append([f"{day:%Y-%m-%d}", float(jump), float(1 / ratio)])
                break
    return out


def refresh(log=print) -> dict:
    """Find every suspicious jump in the lake and ask Yahoo about the ones not yet judged the same way."""
    import yfinance as yf
    from .lake import normal
    found = {}
    for d in sorted(settings.lake_dir.glob("symbol=*")):
        try:
            j = jumps(normal(pd.read_parquet(d)))
        except Exception:
            continue
        if len(j):
            found[d.name.split("=", 1)[1]] = j
    old, out, syms = known(), {}, list(found)
    start = (pd.Timestamp.now() - pd.Timedelta(days=LOOKBACK * 1.6)).strftime("%Y-%m-%d")
    for k in range(0, len(syms), BATCH):
        part = syms[k:k + BATCH]
        try:
            y = yf.download(part, start=start, interval="1d", auto_adjust=False, actions=True, progress=False, group_by="ticker", threads=4)
        except Exception as ex:
            log("repair:", type(ex).__name__)
            y = None
        for s in part:
            try:
                t = y[s].copy()
                t.index = t.index.tz_localize(None).normalize() if t.index.tz is not None else t.index.normalize()
                px = t["Adj Close"].dropna()
                assert len(px)
                fix = judge(found[s], px, t["Stock Splits"][t["Stock Splits"] > 0])       # a split can sit on a day with no price
            except Exception:
                fix = old.get(s, [])        # no answer this time: keep what was known
            if fix:
                out[s] = fix
    tmp = path().with_suffix(".tmp")
    tmp.write_text(json.dumps(out))
    tmp.replace(path())
    log(f"repair: {sum(map(len, found.values()))} jumps in {len(found)} symbols, {len(out)} symbols rescaled")
    return out


if __name__ == "__main__":
    refresh(lambda *a: print(*a, file=sys.stderr))
