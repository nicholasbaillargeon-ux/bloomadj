"""Whole-market screen: one row of metrics for every live symbol in the lake, plus names and sectors.

Reading ~8,900 Parquet files takes most of a minute, so the app runs this as a low-priority child
process whenever the lake has a newer bar than the saved screen, and serves the saved file meanwhile.
"""
from __future__ import annotations

import os
import sys
import re
import time
from concurrent.futures import ThreadPoolExecutor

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


# Exchange-listed bonds and preferreds carry their issuer's market cap and would pose as mega-caps
DEBT = r"\d%|Notes?\b|Debenture|Preferred|Subordinated|ZONES|Warrants?\b|Trust Units"
EXCHANGES = ["NMS", "NGM", "NCM", "NYQ", "ASE", "PCX", "BTS"]
COLUMNS = ["name", "sector", "industry", "mcap", "country", "etf"]
COUNTRY_LOOKUPS = 250      # per refresh, biggest companies first; the rest wait for the next night


def _screen_all(q, keep) -> list:
    """Every match for a Yahoo screener query, 250 at a time."""
    import yfinance as yf

    from .feeds import _yahoo
    out, seen = [], 0
    while True:
        with _yahoo:
            r = yf.screen(q, size=250, offset=seen, sortField="ticker", sortAsc=True)
        out += [keep(x) for x in r["quotes"]]
        seen += len(r["quotes"])
        if seen >= r["total"]:
            return out
        if not r["quotes"]:
            raise RuntimeError(f"Yahoo sent {seen} of {r['total']} rows")


def _listed(query, *more):
    return query("and", [query("eq", ["region", "us"]), query("is-in", ["exchange", *EXCHANGES]), *more])


def _name(x: dict) -> str | None:
    return x.get("longName") or x.get("shortName")


def _funds() -> pd.Series:
    """Symbol -> name of every US-listed ETF and ETN."""
    from yfinance import ETFQuery
    rows = _screen_all(_listed(ETFQuery), lambda x: (x["symbol"], _name(x), x.get("quoteType")))
    return pd.Series({s: n for s, n, kind in rows if kind == "ETF"}, dtype=object)


def _companies() -> pd.DataFrame:
    """Name, sector, industry and market cap of every US-listed company. Yahoo's quotes leave the industry
    out, so each industry is asked for by name."""
    from yfinance import EquityQuery
    from yfinance.const import EQUITY_SCREENER_EQ_MAP

    def one(job):
        sector, industry = job
        return _screen_all(_listed(EquityQuery, EquityQuery("eq", ["industry", industry])),
                           lambda x: (x["symbol"], _name(x), sector, industry, x.get("marketCap")))

    jobs = [(s, i) for s, group in EQUITY_SCREENER_EQ_MAP["industry"].items() for i in sorted(group)]
    with ThreadPoolExecutor(4) as ex:
        rows = [r for part in ex.map(one, jobs) for r in part]
    d = pd.DataFrame(rows, columns=["symbol", "name", "sector", "industry", "mcap"]).drop_duplicates("symbol").set_index("symbol")
    d["mcap"] = pd.to_numeric(d["mcap"], errors="coerce").where(lambda v: v > 0)
    return d


def _country(sym: str) -> str:
    from yfinance.data import YfData

    from .feeds import _yahoo
    try:
        with _yahoo:
            j = YfData().get_raw_json(f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{sym}", params={"modules": "assetProfile"})
        return j["quoteSummary"]["result"][0]["assetProfile"].get("country") or ""
    except Exception:          # one company without a country is not a failed refresh
        return ""


def merge(companies: pd.DataFrame, funds: pd.Series, old: pd.DataFrame) -> pd.DataFrame:
    """One row per symbol. From the last list: countries, since head offices rarely move, and the names of bonds
    and preferreds, which Yahoo lists under their issuer's plain name (and without a market cap)."""
    d = companies.reindex(companies.index.union(funds.index).union(old.index))
    was = old["name"].reindex(d.index)
    d["name"] = d["name"].fillna(funds.reindex(d.index))
    bond = d["mcap"].isna() & was.fillna("").str.contains(DEBT, case=False, regex=True)
    d["name"] = d["name"].mask(bond, was).fillna(was).fillna("")
    d["etf"] = d.index.isin(funds.index) | old["etf"].reindex(d.index).fillna(False).astype(bool)
    d["country"] = old["country"].reindex(d.index).fillna("")
    return d[COLUMNS]


def names() -> pd.DataFrame:
    """Symbol -> name, sector, industry, market cap, country, ETF flag. Falls back to the last saved copy, and says so."""
    f = settings.data_dir / "names.parquet"
    old = pd.read_parquet(f) if f.exists() else pd.DataFrame(columns=COLUMNS)
    if len(old) and time.time() - f.stat().st_mtime < 20 * 3600:
        return old
    try:
        companies, funds = _companies(), _funds()
        if len(companies) < 3000 or len(funds) < 2000:
            raise RuntimeError(f"list looks truncated: {len(companies)} companies, {len(funds)} funds")
        d = merge(companies, funds, old)
        ask = d[(d["country"] == "") & d["mcap"].notna() & ~d["etf"]].nlargest(COUNTRY_LOOKUPS, "mcap").index
        with ThreadPoolExecutor(4) as ex:
            d.loc[ask, "country"] = list(ex.map(_country, ask))
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        d.to_parquet(tmp)
        tmp.replace(f)
        return d
    except Exception as ex:
        kept = f"using the list from {time.strftime('%Y-%m-%d', time.localtime(f.stat().st_mtime))}" if len(old) else "no saved list to fall back on"
        print(f"names: {type(ex).__name__}: {str(ex)[:160]}; {kept}", file=sys.stderr)
        return old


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
        d["debt"] = d["name"].str.contains(DEBT, case=False, regex=True)
        _mem = (m, d)
    return _mem[1]


FIELDS = {"last": "Price", "r1d": "1D", "r5d": "5D", "r1m": "1M", "r3m": "3M", "r6m": "6M", "r12m": "12M", "ytd": "YTD", "vol": "Volatility", "rsi": "RSI",
          "from_high": "Off 52w high", "from_low": "Above 52w low", "vs50": "vs 50d", "vs200": "vs 200d", "dollar_vol": "Dollar volume", "rel_vol": "Relative volume", "mcap": "Market cap"}
# Saved layouts may still hold the names Nasdaq used, before the list came from Yahoo
OLD_SECTORS = {"Finance": "Financial Services", "Health Care": "Healthcare", "Consumer Discretionary": "Consumer Cyclical",
               "Consumer Staples": "Consumer Defensive", "Telecommunications": "Communication Services"}
_RULE = re.compile(r"^(\w+)(>=|<=|>|<)(-?[\d.]+)$")


def query(rules: list[str], kind: str, sector: str, sort: str, desc: bool, limit: int) -> dict:
    from .config import BadInput
    df = table()
    if df is None:
        raise BadInput("the screen is still being built; try again in a minute")
    d = df
    if kind in ("stock", "etf"):
        d = d[(d["etf"] == (kind == "etf")) & ~(d["debt"] & ~d["etf"])]
    known = set(df["sector"].dropna()) - {""}
    if sector not in known:
        sector = OLD_SECTORS.get(sector, sector)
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
    return {"total": len(d), "universe": len(df), "as_of": df["as_of"].max(), "sector": sector, "sectors": sorted(known),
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
