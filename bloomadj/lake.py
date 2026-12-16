"""Daily bars: market-lab's Parquet lake first, Yahoo for anything the lake does not hold.

Everything is split- and dividend-adjusted by scaling O/H/L by adj_close/close, so returns
computed from these frames are total returns. `raw_close` is kept for display and dollar volume.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import repair
from .config import BadInput, norm_symbol, settings

COLS = ["open", "high", "low", "close", "raw_close", "volume"]
_EXT_TTL = 6 * 3600
_ext_lock = threading.Lock()


def normal(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    idx = pd.to_datetime(df.index)
    df.index = (idx.tz_localize(None) if idx.tz is not None else idx).normalize()
    return df[~df.index.duplicated(keep="last")].sort_index()


def adjust(df: pd.DataFrame, fixes: list | None = None) -> pd.DataFrame:
    df = normal(df)
    if fixes:
        df = repair.apply(df, fixes)
    f = (df["adj_close"] / df["close"]).replace([np.inf, -np.inf], np.nan).ffill()
    out = pd.DataFrame({
        "open": df["open"] * f, "high": df["high"] * f, "low": df["low"] * f,
        "close": df["adj_close"], "raw_close": df["close"], "volume": df["volume"],
    })
    # Yahoo occasionally publishes a bar with a zero or missing open; trade it at the close instead
    out["open"] = out["open"].where(out["open"] > 0, out["close"])
    return out[out["close"] > 0].dropna(subset=["close"])


def bar_time(day) -> float:
    """Epoch for a daily bar. Midnight UTC would display as the previous day in New York."""
    return (pd.Timestamp(day) + pd.Timedelta(hours=21)).timestamp()


def in_lake(sym: str) -> bool:
    return (settings.lake_dir / f"symbol={sym}").is_dir()


def _from_yahoo(sym: str) -> pd.DataFrame:
    path = settings.data_dir / "ext" / f"{sym}.parquet"
    fresh = path.exists() and time.time() - path.stat().st_mtime < _EXT_TTL
    if not fresh and not settings.offline:
        with _ext_lock:
            try:
                import yfinance as yf
                raw = yf.Ticker(sym).history(start="2010-01-01", interval="1d", auto_adjust=False)
                if len(raw):
                    df = raw.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close",
                                             "Adj Close": "adj_close", "Volume": "volume"})
                    df = df[["open", "high", "low", "close", "adj_close", "volume"]]
                    df.index = df.index.tz_localize(None).normalize()
                    path.parent.mkdir(parents=True, exist_ok=True)
                    df.to_parquet(path)
            except Exception:
                if not path.exists():
                    raise
    if not path.exists():
        raise BadInput(f"no price history for {sym}")
    return adjust(pd.read_parquet(path))


def load(sym: str) -> pd.DataFrame:
    sym = norm_symbol(sym)
    if in_lake(sym):
        df = adjust(pd.read_parquet(settings.lake_dir / f"symbol={sym}"), repair.known().get(sym))
        if len(df):
            return df
    return _from_yahoo(sym)


def source_of(sym: str) -> str:
    return "lake" if in_lake(sym) else "yahoo"


@dataclass
class Panel:
    """Aligned wide frames, one column per symbol. NaN before a symbol lists."""
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame

    @property
    def symbols(self) -> list[str]:
        return list(self.close.columns)

    @property
    def index(self) -> pd.DatetimeIndex:
        return self.close.index

    def upto(self, n: int) -> "Panel":
        """First n bars only: what a strategy standing at bar n-1 could have seen."""
        return Panel(*(getattr(self, c).iloc[:n] for c in ("open", "high", "low", "close", "volume")))


def is_247(sym: str) -> bool:
    return sym.endswith("-USD")


def build_panel(frames: dict[str, pd.DataFrame]) -> Panel:
    """Align on exchange days. A 24/7 asset must not add weekend rows to an equity book."""
    listed = [s for s in frames if not is_247(s)] or list(frames)
    idx = pd.DatetimeIndex(sorted(set().union(*[frames[s].index for s in listed])))

    def wide(col: str) -> pd.DataFrame:
        w = pd.DataFrame({s: f[col].reindex(idx) for s, f in frames.items()}, index=idx)
        # Bridge brief holiday gaps. Never back-fill: that would hand the past a future price.
        return w.ffill(limit=3) if col != "volume" else w

    return Panel(wide("open"), wide("high"), wide("low"), wide("close"), wide("volume"))


_panel_lock = threading.Lock()
_panels: dict[tuple, tuple[float, Panel]] = {}


def panel(symbols: list[str]) -> Panel:
    key = tuple(symbols)
    with _panel_lock:
        hit = _panels.get(key)
        if hit and time.time() - hit[0] < 1800:
            return hit[1]
    p = build_panel({s: load(s) for s in symbols})
    with _panel_lock:
        _panels[key] = (time.time(), p)
        while len(_panels) > 12:  # this host has little spare memory
            _panels.pop(next(iter(_panels)))
    return p


def risk_free(index: pd.DatetimeIndex) -> tuple[pd.Series, str]:
    """Annualised 13-week T-bill yield as a decimal on `index`, lagged one bar so it was known."""
    try:
        y = load("^IRX")["raw_close"] / 100.0
        s = y.reindex(index.union(y.index)).ffill().shift(1).reindex(index).fillna(0.0)
        return s, "^IRX 13-week T-bill"
    except Exception:
        return pd.Series(0.0, index=index), "zero (T-bill series unavailable)"
