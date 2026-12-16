"""Whole-market screen: one row of metrics for every live symbol in the lake, plus names and sectors.

Reading ~8,900 Parquet files takes most of a minute, so the app runs this as a low-priority child
process whenever the lake has a newer bar than the saved screen, and serves the saved file meanwhile.
"""
from __future__ import annotations

import io
import os
import sys
import re
import time

import numpy as np
import pandas as pd

from . import indicators as ta
from . import repair
from .config import settings
from .lake import adjust


def path():
    return settings.shared_dir / "screen.parquet"


def metrics(df: pd.DataFrame) -> dict | None:
    c, rc, v = df["close"], df["raw_close"], df["volume"]
    if len(c) < 30:
        return None
    ret = lambda n: float(c.iloc[-1] / c.iloc[-1 - n] - 1) if len(c) > n else np.nan
    yr = c.iloc[-252:]
    r = c.pct_change(fill_method=None)
    ma = lambda n: float(c.iloc[-1] / c.iloc[-n:].mean() - 1) if len(c) >= n else np.nan
    this_year = c[c.index.year < c.index[-1].year]
    vol20 = v.iloc[-21:-1].mean()
    return {"as_of": c.index[-1], "last": float(rc.iloc[-1]), "r1d": ret(1), "r5d": ret(5), "r1m": ret(21), "r3m": ret(63), "r6m": ret(126),
            "r12m": ret(252), "ytd": float(c.iloc[-1] / this_year.iloc[-1] - 1) if len(this_year) else np.nan,
            "vol": float(r.iloc[-63:].std() * np.sqrt(252)), "rsi": float(ta.rsi(c.iloc[-200:]).iloc[-1]), "from_high": float(c.iloc[-1] / yr.max() - 1),
            "from_low": float(c.iloc[-1] / yr.min() - 1), "vs50": ma(50), "vs200": ma(200), "dollar_vol": float((rc * v).iloc[-20:].mean()),
            "rel_vol": float(v.iloc[-1] / vol20) if vol20 > 0 else np.nan}


def names() -> pd.DataFrame:
    """Symbol -> name, sector, industry, market cap, ETF flag. Falls back to the last saved copy."""
    from .feeds import _get
    f = settings.data_dir / "names.parquet"
    if f.exists() and time.time() - f.stat().st_mtime < 20 * 3600:
        return pd.read_parquet(f)
    try:
        rows = _get("https://api.nasdaq.com/api/screener/stocks?tableonly=false&download=true", timeout=60).json()["data"]["rows"]
        s = pd.DataFrame(rows)
        s["symbol"] = s["symbol"].str.strip().str.replace("/", "-", regex=False)
        s["mcap"] = pd.to_numeric(s["marketCap"], errors="coerce")
        s = s.drop_duplicates("symbol").set_index("symbol")[["name", "sector", "industry", "mcap", "country"]]
        t = pd.read_csv(io.StringIO(_get("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt", timeout=60).text), sep="|")
        t = t[t["Symbol"].notna() & (t["Test Issue"] == "N")]
        t["symbol"] = t["Symbol"].str.replace(".", "-", regex=False)
        t = t.drop_duplicates("symbol").set_index("symbol")
        d = s.reindex(s.index.union(t.index))
        d["name"] = d["name"].fillna(t["Security Name"])
        d["etf"] = (t["ETF"] == "Y").reindex(d.index).fillna(False).astype(bool)
        d["name"] = d["name"].astype(str).str.replace(r"\s+(- )?(Common Stock|Common Shares|Ordinary Shares?|Class [A-C] Common Stock).*$", "", regex=True).str.strip()
        if len(d) < 3000:
            raise RuntimeError("symbol directory looks truncated")
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        d.to_parquet(f)
        return d
    except Exception:
        if f.exists():
            return pd.read_parquet(f)
        return pd.DataFrame(columns=["name", "sector", "industry", "mcap", "country", "etf"])


def build() -> pd.DataFrame:
    rows, fixes = {}, repair.known()
    for d in sorted(settings.lake_dir.glob("symbol=*")):
        try:
            m = metrics(adjust(pd.read_parquet(d), fixes.get(d.name.split("=", 1)[1])))
        except Exception:
            continue
        if m:
            rows[d.name.split("=", 1)[1]] = m
    df = pd.DataFrame.from_dict(rows, orient="index")
    # Symbols whose last bar is old have delisted or been renamed; they are not screenable today
    df = df[df["as_of"] >= df["as_of"].max() - pd.Timedelta(days=7)]
    df = df.join(names())
    for col in ("name", "sector", "industry"):
        df[col] = df[col].fillna("")
    df["etf"] = df["etf"].fillna(False).astype(bool)
    df.index.name = "symbol"
    return df


def main() -> None:
    os.nice(10)
    t = time.time()
    if not settings.offline:
        try:
            repair.refresh()
        except Exception as ex:
            print("repair:", ex, file=sys.stderr)
    df = build()
    tmp = path().with_suffix(".tmp")
    path().parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(tmp)
    tmp.replace(path())
    print(f"screen: {len(df)} symbols, as of {df['as_of'].max():%Y-%m-%d}, {time.time() - t:.0f}s")


_mem: tuple[float, pd.DataFrame] | None = None


def table() -> pd.DataFrame | None:
    global _mem
    if not path().exists():
        return None
    m = path().stat().st_mtime
    if _mem is None or _mem[0] != m:
        d = pd.read_parquet(path())
        # Exchange-listed bonds and preferreds carry their issuer's market cap and would pose as mega-caps
        d["debt"] = d["name"].str.contains(r"\d%|Notes?\b|Debenture|Preferred|Subordinated|ZONES|Warrants?\b|Trust Units", case=False, regex=True)
        _mem = (m, d)
    return _mem[1]


FIELDS = {"last": "Price", "r1d": "1D", "r5d": "5D", "r1m": "1M", "r3m": "3M", "r6m": "6M", "r12m": "12M", "ytd": "YTD", "vol": "Volatility", "rsi": "RSI",
          "from_high": "Off 52w high", "from_low": "Above 52w low", "vs50": "vs 50d", "vs200": "vs 200d", "dollar_vol": "Dollar volume", "rel_vol": "Relative volume", "mcap": "Market cap"}
_RULE = re.compile(r"^(\w+)(>=|<=|>|<)(-?[\d.]+)$")


def query(rules: list[str], kind: str, sector: str, sort: str, desc: bool, limit: int) -> dict:
    from .config import BadInput
    df = table()
    if df is None:
        raise BadInput("the screen is still being built; try again in a minute")
    d = df
    if kind in ("stock", "etf"):
        d = d[(d["etf"] == (kind == "etf")) & ~(d["debt"] & ~d["etf"])]
    if sector:
        d = d[d["sector"] == sector]
    for r in rules:
        m = _RULE.match(r.replace(" ", ""))
        if not m or m[1] not in FIELDS:
            raise BadInput(f"cannot read the rule '{r[:40]}'")
        f, op, v = m[1], m[2], float(m[3])
        col = d[f]
        d = d[{">": col > v, "<": col < v, ">=": col >= v, "<=": col <= v}[op]]
    if sort not in FIELDS:
        raise BadInput("cannot sort by that column")
    d = d.sort_values(sort, ascending=not desc, na_position="last")
    return {"total": len(d), "universe": len(df), "as_of": df["as_of"].max(), "sectors": sorted(x for x in df["sector"].dropna().unique() if x),
            "rows": d.head(limit).reset_index().drop(columns=["as_of", "country", "debt"]).to_dict("records")}


def lookup(q: str, n: int = 8) -> list[dict]:
    """Symbol prefix first, then name; the biggest company wins a tie."""
    df = table()
    if df is None:
        return []
    u = q.upper()
    nm = df["name"].str.upper()
    score = np.select([df.index == u, df.index.str.startswith(u), nm.str.startswith(u), nm.str.contains(u, regex=False)], [4, 3, 2, 1], 0)
    d = df.assign(score=score)
    d = d[d["score"] > 0].assign(size=lambda x: x["mcap"].fillna(0) + x["dollar_vol"]).sort_values(["score", "size"], ascending=False).head(n)
    return [{"symbol": s, "name": r["name"], "type": "ETF" if r["etf"] else "Stock", "exchange": r["sector"] or ""} for s, r in d.iterrows()]


if __name__ == "__main__":
    main()
