"""The public demo: simulated prices and invented companies, so nothing here republishes a vendor's data or makes
claims about a real firm. ETF and index tickers keep their names because the strategies refer to them; their
prices are a random factor model. The Treasury curve is a real, public-domain snapshot, dated as such.
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import feeds
from .cache import FeedError
from .config import BadInput, settings

OFF = "This function needs a live feed, so it is switched off in the public demo."
# ticker: name, sector, industry, market cap in billions, price
COMPANIES = {
    "NVLO": ("Novalo Semiconductors", "Technology", "Semiconductors", 1480, 212), "QBIT": ("Qubitra Systems", "Technology", "Semiconductors", 310, 88),
    "LUMA": ("Lumaform Devices", "Technology", "Semiconductors", 140, 61), "CLDR": ("Cloudreach Software", "Technology", "Software", 890, 340),
    "SYNQ": ("Synqora", "Technology", "Software", 205, 127), "ARBO": ("Arbor Data", "Technology", "Software", 96, 54),
    "HLTX": ("Heliotrex Pharma", "Health Care", "Pharmaceuticals", 420, 178), "BIOV": ("Biovanta", "Health Care", "Pharmaceuticals", 130, 73),
    "MEDQ": ("Medquarry Devices", "Health Care", "Medical devices", 88, 141), "FNBK": ("First Northbank", "Finance", "Banks", 510, 186),
    "CRDT": ("Credentia Financial", "Finance", "Banks", 170, 49), "INSR": ("Insurwell Group", "Finance", "Insurance", 92, 233),
    "PTRX": ("Petronax Energy", "Energy", "Oil and gas", 360, 97), "SHLE": ("Shaleworks", "Energy", "Oil and gas", 74, 38),
    "SOLR": ("Solarine Power", "Utilities", "Electric utilities", 66, 71), "GRID": ("Gridline Utilities", "Utilities", "Electric utilities", 98, 64),
    "SHOP2": ("Shopwell Stores", "Consumer Discretionary", "Retail", 640, 92), "AUTX": ("Autonixa Motors", "Consumer Discretionary", "Automobiles", 280, 205),
    "FOOD": ("Harvestline Foods", "Consumer Staples", "Food", 155, 58), "SODA": ("Sparkwell Beverages", "Consumer Staples", "Food", 190, 66),
    "AERO": ("Aeronimbus", "Industrials", "Aerospace", 135, 244), "RAIL": ("Transrail Freight", "Industrials", "Rail", 112, 83),
    "MINE": ("Orewell Mining", "Basic Materials", "Mining", 70, 45), "TELC": ("Telcora Networks", "Telecommunications", "Telecom", 165, 41),
}
WATCH = ["SPY", "QQQ", "NVLO", "CLDR", "HLTX", "FNBK", "SHOP2", "PTRX", "GLD", "TLT", "BTC-USD"]
HOLD = {"SPY": 60, "QQQ": 25, "NVLO": 40, "FNBK": 35, "PTRX": 60, "TLT": 120, "GLD": 30}
YIELDS = {"^IRX": 4.3, "^FVX": 4.4, "^TNX": 4.6, "^TYX": 4.9}
LEVEL = {"^GSPC": 6000, "^NDX": 21000, "^RUT": 2300, "^DJI": 43000, "^IXIC": 19000, "^N225": 39000, "^FTSE": 8300, "^STOXX50E": 5000, "BTC-USD": 60000, "GC=F": 2600, "CL=F": 72,
         "DX-Y.NYB": 104, "EURUSD=X": 1.08, "GBPUSD=X": 1.27, "USDJPY=X": 150, "^VIX": 18, "ES=F": 6010, "NQ=F": 21050, "ETH-USD": 3000, "SPY": 600, "QQQ": 510, "TLT": 92, "GLD": 240, "IWM": 228}
BETA = {"TLT": -0.25, "IEF": -0.12, "LQD": 0.1, "TIP": 0.02, "SHY": 0.0, "GLD": 0.05, "SLV": 0.25, "DBC": 0.3, "QQQ": 1.2, "IWM": 1.15, "XLU": 0.5, "XLP": 0.55, "XLE": 0.9, "VNQ": 0.9}


def _rng(*k) -> np.random.Generator:
    return np.random.default_rng(int(hashlib.sha256("|".join(map(str, k)).encode()).hexdigest()[:12], 16))


def build() -> None:
    """Write the simulated lake, names and market screen. Deterministic apart from the end date."""
    from . import screen
    from .strategies import WIDE
    mark = settings.data_dir / "demo-built"
    if mark.exists() and time.time() - mark.stat().st_mtime < 20 * 3600:
        return
    shutil.rmtree(settings.lake_dir, ignore_errors=True)
    end = pd.Timestamp.now(tz="America/New_York").tz_localize(None).normalize()
    idx = pd.bdate_range(end=end - pd.offsets.BDay(1), periods=2900, tz="UTC", name="ts")
    g = _rng("market")
    vol = np.exp(np.convolve(g.normal(0, 1, len(idx) + 60), np.exp(-np.arange(61) / 15), "valid") * 0.16)
    mkt = g.standard_t(5, len(idx)) / 1.29 * 0.0088 * vol / vol.mean() + 0.00035
    sector = {s: _rng("sector", s).normal(0, 0.006, len(idx)) for s in {c[1] for c in COMPANIES.values()}}
    for sym in dict.fromkeys([*WIDE, *feeds.NAMES, *COMPANIES, *YIELDS]):
        r, co = _rng("sym", sym), COMPANIES.get(sym)
        if sym in YIELDS or sym == "^VIX":
            mid = YIELDS.get(sym, 18.0)
            x = np.zeros(len(idx))
            for t in range(1, len(x)):
                x[t] = 0.985 * x[t - 1] + r.normal(0, 0.012 if sym in YIELDS else 0.05) - (2.5 * mkt[t] if sym == "^VIX" else 0)
            c = mid * np.exp(x)
        else:
            fx = sym.endswith("=X") or sym.startswith("DX")
            beta = BETA.get(sym, 0.0 if fx else r.uniform(0.75, 1.35))
            own = 0.0 if sym in ("SPY", "^GSPC", "ES=F") else 0.0035 if fx or sym in BETA else 0.011 if co else 0.03 if sym.endswith("-USD") else 0.006
            ret = beta * mkt + r.normal(0.0001, own or 1e-5, len(idx)) + (sector[co[1]] if co else 0)
            c = np.exp(np.cumsum(np.log1p(np.clip(ret, -0.4, 0.5))))
            c = c / c[-1] * (co[4] if co else LEVEL.get(sym, 40 + int(hashlib.sha256(sym.encode()).hexdigest()[:4], 16) % 180))
        o = np.r_[c[0], c[:-1]] * np.exp(r.normal(0, 0.0025, len(c)))
        base = co[3] * 1e9 / co[4] * 0.004 if co else 8e6
        d = settings.lake_dir / f"symbol={sym}"
        d.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"open": o, "high": np.maximum(o, c) * (1 + abs(r.normal(0, 0.003, len(c)))), "low": np.minimum(o, c) * (1 - abs(r.normal(0, 0.003, len(c)))), "close": c, "adj_close": c,
                      "volume": base * np.exp(r.normal(0, 0.35, len(c)))}, index=idx).to_parquet(d / "bars.parquet")
    n = pd.DataFrame.from_dict({s: {"name": c[0], "sector": c[1], "industry": c[2], "mcap": c[3] * 1e9, "country": "United States", "etf": False} for s, c in COMPANIES.items()}
                               | {s: {"name": feeds.NAMES.get(s, s + " fund"), "sector": "", "industry": "", "mcap": np.nan, "country": "", "etf": True} for s in WIDE + [x for x, _ in feeds.SECTOR_ETFS]}, orient="index")
    n.to_parquet(settings.data_dir / "names.parquet")
    t = screen.build()
    t[t["name"] != ""].to_parquet(screen.path())
    shipped = Path(__file__).parent / "demo_suite.json"
    if shipped.exists():
        shutil.copy(shipped, settings.data_dir / "suite.json")
    mark.touch()


def _quote(sym: str) -> dict | None:
    from .lake import in_lake, load
    if not in_lake(sym):
        return None
    d = load(sym).iloc[-253:]
    c, co = float(d["close"].iloc[-1]), COMPANIES.get(sym)
    # a smooth wander around a simulated session, so the streaming quotes have something to show
    t, ph = time.time(), _rng("phase", sym).uniform(0, 6.28, 4)
    sd = float(d["close"].pct_change().std())
    w = sum(math.sin(t / p + a) * k for p, a, k in zip((5200, 900, 170, 31), ph, (0.55, 0.25, 0.1, 0.05)))
    last, op = c * (1 + sd * w), float(c * (1 + sd * 0.2 * math.sin(ph[0])))
    return {"symbol": sym, "name": co[0] if co else feeds.NAMES.get(sym, sym), "last": last, "prev": c, "chg": last - c, "pct": (last / c - 1) * 100, "open": op,
            "high": max(last, op, c) * (1 + sd * 0.2), "low": min(last, op, c) * (1 - sd * 0.2), "volume": float(d["volume"].iloc[-20:].mean()), "adv": float(d["volume"].mean()),
            "mcap": co[3] * 1e9 * last / co[4] if co else None, "hi52": float(d["high"].max()), "lo52": float(d["low"].min()), "ccy": "USD", "exchange": "Simulated",
            "state": "SIM", "type": "EQUITY" if co else "ETF", "time": t, "pe": _funda(sym)["trailingPE"] if co else None}


def _funda(sym: str) -> dict:
    n, sec, ind, cap, px = COMPANIES[sym]
    r = _rng("funda", sym)
    pe, nm, gm = r.uniform(12, 38), r.uniform(0.08, 0.28), r.uniform(0.35, 0.72)
    ni = cap * 1e9 / pe
    rev = ni / nm
    return {"longName": n, "sector": sec, "industry": ind, "quoteType": "EQUITY", "currency": "USD", "financialCurrency": "USD", "country": "Invented", "marketCap": cap * 1e9, "enterpriseValue": cap * 1.04e9, "trailingPE": pe,
            "forwardPE": pe * r.uniform(0.78, 0.97), "enterpriseToEbitda": pe * r.uniform(0.55, 0.75), "priceToSalesTrailing12Months": cap * 1e9 / rev, "priceToBook": r.uniform(1.5, 12), "totalRevenue": rev,
            "revenueGrowth": r.uniform(-0.04, 0.3), "earningsGrowth": r.uniform(-0.1, 0.45), "grossMargins": gm, "operatingMargins": nm * 1.25, "profitMargins": nm, "returnOnEquity": r.uniform(0.08, 0.42),
            "freeCashflow": ni * r.uniform(0.7, 1.2), "totalCash": rev * 0.2, "totalDebt": rev * r.uniform(0.1, 0.6), "beta": r.uniform(0.7, 1.4), "dividendYield": r.uniform(0, 3), "netIncome": ni}


def _financials(sym: str, quarterly: bool) -> dict:
    f, r = _funda(sym), _rng("fin", sym, quarterly)
    k, g = (4, f["revenueGrowth"] / 4) if quarterly else (1, f["revenueGrowth"])
    end = pd.Timestamp.now().normalize() - pd.offsets.QuarterEnd(1) if quarterly else pd.Timestamp(pd.Timestamp.now().year - 1, 12, 31)
    per = [(end - pd.offsets.QuarterEnd(i)) if quarterly else end - pd.DateOffset(years=i) for i in (3, 2, 1, 0)]
    rev = [f["totalRevenue"] / k / (1 + g) ** i * r.uniform(0.97, 1.03) for i in (3, 2, 1, 0)]
    m = lambda x: [v * x * r.uniform(0.96, 1.04) for v in rev]
    row = lambda n, v: {"label": n, "values": v}
    d = [p.strftime("%Y-%m-%d") for p in per]
    gp, op, ni = m(f["grossMargins"]), m(f["operatingMargins"]), m(f["profitMargins"])
    return {"income": {"periods": d, "rows": [row("Total Revenue", rev), row("Cost Of Revenue", [a - b for a, b in zip(rev, gp)]), row("Gross Profit", gp), row("Operating Income", op), row("Net Income", ni)]},
            "balance": {"periods": d, "rows": [row("Cash Cash Equivalents And Short Term Investments", m(0.2 * k)), row("Total Debt", m(0.35 * k)), row("Stockholders Equity", m(0.8 * k))]},
            "cash": {"periods": d, "rows": [row("Operating Cash Flow", m(f["profitMargins"] * 1.3)), row("Capital Expenditure", m(-f["profitMargins"] * 0.3)), row("Free Cash Flow", m(f["profitMargins"]))]}}


def _options(sym: str, expiry: str | None) -> dict:
    from . import derivs
    from .lake import load
    today = pd.Timestamp.now().normalize()
    exps = [(today + pd.offsets.Week(i, weekday=4)).strftime("%Y-%m-%d") for i in (2, 4, 8, 13, 26)]
    exp = expiry if expiry in exps else exps[1]
    spot, T, rf = _quote(sym)["last"], (pd.Timestamp(exp) - today).days / 365, 0.043
    vol = float(load(sym)["close"].iloc[-126:].pct_change().std() * math.sqrt(252))
    step = 10 ** math.floor(math.log10(spot)) / 20
    ks, r = [round(round(spot / step) * step + i * step, 2) for i in range(-15, 16)], _rng("oi", sym, exp)

    def leg(k, call):
        iv = vol * (1 + 0.45 * max(-math.log(k / spot), 0) / math.sqrt(T) * 0.5 + 0.1 * max(math.log(k / spot), 0))
        g = derivs.bsm(spot, k, T, rf, iv, 0, call)
        p, oi = g["price"], int(r.integers(50, 9000) * math.exp(-abs(math.log(k / spot)) * 8))
        return {"bid": round(p * 0.985, 2), "ask": round(p * 1.015 + 0.01, 2), "mid": p, "last": round(p, 2), "iv": iv, "volume": oi // 6, "oi": oi, **{x: g[x] for x in ("delta", "gamma", "theta", "vega")}}
    c, p = {k: leg(k, True) for k in ks}, {k: leg(k, False) for k in ks}
    tot = lambda d, x: sum(v[x] for v in d.values())
    atm = c[min(ks, key=lambda k: abs(k - spot))]["iv"]
    return {"symbol": sym, "expiry": exp, "expiries": exps, "spot": spot, "T": T, "rate": rf, "div_yield": 0, "atm_iv": atm, "expected_move": spot * atm * math.sqrt(T), "max_pain": feeds._max_pain(ks, c, p),
            "pc_oi": tot(p, "oi") / tot(c, "oi"), "pc_volume": tot(p, "volume") / max(tot(c, "volume"), 1), "rows": [{"strike": k, "call": c[k], "put": p[k]} for k in ks]}


def _company(sym: str) -> str:
    if sym not in COMPANIES:
        raise BadInput(f"the demo has no fundamentals for {sym}; try NVLO, CLDR or HLTX")
    return sym


def answer(key: str):
    """Stand in for an upstream, by cache key."""
    kind, _, rest = key.partition(":")
    if kind == "quotes":
        out = {s: q for s in rest.split(",") if (q := _quote(s))}
        if not out:
            raise BadInput("that symbol is not in the demo; type HELP to look around")
        return out
    if kind == "treasury":
        return json.loads((Path(__file__).parent / "demo_treasury.json").read_text())
    if kind == "movers":
        q = sorted((_quote(s) for s in COMPANIES), key=lambda x: x["pct"] if rest == "losers" else -x["volume"] if rest == "active" else -x["pct"])
        return q[:12]
    if kind == "profile":
        return _funda(_company(rest)) | {"symbol": rest, "officers": [], "longBusinessSummary": f"{COMPANIES[rest][0]} is an invented company. Every figure on this page is simulated."}
    if kind == "fin":
        s, _, q = rest.partition(":")
        return _financials(_company(s), q == "True")
    if kind == "omon":
        s, _, e = rest.partition(":")
        return _options(_company(s) if s not in LEVEL else s, e)
    if kind == "events":
        return []
    raise FeedError(OFF)
