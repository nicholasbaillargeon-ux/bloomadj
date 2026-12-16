"""HTTP API and static UI. Handlers are plain functions, so FastAPI runs them in worker threads."""
from __future__ import annotations

import asyncio
import json
import math
import secrets
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import alerts, ask, backtest, cache, demo, derivs, feeds, filings, indicators as ta, layouts, live, llm, public, risk, screen, sessions, stats, store, suite
from .cache import FeedError, clean
from .config import BadInput, norm_symbol, norm_symbols, settings
from .lake import bar_time, load, source_of
from .strategies import REGISTRY
from .stream import hub

STATIC = Path(__file__).parent / "static"
STARTED = time.time()
_screen_proc: subprocess.Popen | None = None
_live_proc: subprocess.Popen | None = None


def J(x, status: int = 200) -> Response:
    return Response(json.dumps(clean(x), allow_nan=False, separators=(",", ":")), status, media_type="application/json")


def local(data, source: str, as_of=None) -> Response:
    if settings.demo and source.startswith(("lake", "daily", "model")):
        source = "simulated data"
    return J({"data": data, "meta": {"source": source, "as_of": as_of or time.time(), "stale": False, "error": None}})


def _keep_screen_fresh() -> None:
    """Whenever the lake has a new bar: rebuild the market screen, and write down the forward test's signals."""
    global _screen_proc, _live_proc
    while True:
        try:
            t = screen.table()
            newest = load("SPY").index[-1]
            if (t is None or t["as_of"].max() < newest) and (_screen_proc is None or _screen_proc.poll() is not None):
                _screen_proc = subprocess.Popen([sys.executable, "-W", "ignore", "-m", "bloomadj.screen"])
        except Exception as ex:
            print("screen refresh:", ex, file=sys.stderr)
        try:
            newest = load("SPY").index[-1]
            have = {r["strategy"] for r in live.rows() if r["bar"] == newest.strftime("%Y-%m-%d")}
            started = bool(live.rows())
            # A late bar still gets its row, so a missed day shows; before the first on-time signal there is nothing to miss
            if len(have) < len(REGISTRY) and (started or time.time() < sessions.open_after(newest)) and (_live_proc is None or _live_proc.poll() is not None):
                _live_proc = subprocess.Popen([sys.executable, "-W", "ignore", "-m", "bloomadj.live"])
        except Exception as ex:
            print("forward test:", ex, file=sys.stderr)
        time.sleep(900)


def _watch_alerts() -> None:
    alerts.listeners.append(lambda row: hub.announce({"alert": row}))
    while True:
        # The public copy has no phone to push to, so it only checks for visitors who are there to see it
        for v in hub.visitors() if settings.public else [None]:
            public.visitor.set(v)
            try:
                alerts.check()
            except Exception as ex:
                print("alerts:", ex, file=sys.stderr)
        time.sleep(60)


def _prune_daily() -> None:
    while True:
        time.sleep(86400)
        cache.prune()
        public.prune()


@asynccontextmanager
async def lifespan(_: FastAPI):
    cache.prune()
    if settings.demo:
        await asyncio.to_thread(demo.build)
    if settings.public:
        public.prune()
        threading.Thread(target=_prune_daily, daemon=True).start()
    if not settings.offline:
        if not settings.public:             # the public copy is sent the finished screen and ledger
            threading.Thread(target=_keep_screen_fresh, daemon=True).start()
        threading.Thread(target=_watch_alerts, daemon=True).start()
    loop = asyncio.create_task(hub.run())
    yield
    loop.cancel()
    for p in (_screen_proc, _live_proc):
        if p and p.poll() is None:
            p.terminate()


app = FastAPI(title="bloomadj", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)


DEMO_POST = {"/api/option", "/api/bond", "/api/backtest"}       # calculations that store nothing


@app.middleware("http")
async def headers(req: Request, call_next):
    # State lives behind POST/DELETE with no login, so refuse writes another website tries to make
    origin = req.headers.get("origin")
    if req.method not in ("GET", "HEAD", "OPTIONS") and origin and origin.split("://", 1)[-1] != req.headers.get("host"):
        return J({"error": "cross-origin write refused"}, 403)
    if settings.demo and req.method not in ("GET", "HEAD", "OPTIONS") and req.url.path not in DEMO_POST and not req.url.path.startswith("/api/stream/"):
        return J({"error": "The public demo is read-only. Run your own copy to save things."}, 403)
    if settings.public:
        public.address.set(public.client_address(req.headers, req.client.host if req.client else ""))
        public.visitor.set(public.valid(req.cookies.get(public.COOKIE)))
        try:
            if req.url.path.startswith("/api/"):
                public.limit("api")
                if req.method not in ("GET", "HEAD", "OPTIONS") and not req.url.path.startswith("/api/stream/"):
                    public.limit("write")
        except public.TooMany as ex:
            return J({"error": str(ex)}, 429)
    r = await call_next(req)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    if not req.url.path.startswith("/api/docs"):
        r.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                                "object-src 'none'; base-uri 'none'; frame-ancestors 'self'")
    if not req.url.path.startswith("/static/fonts"):
        r.headers["Cache-Control"] = "private, no-cache" if settings.public else "no-cache"
    return r


@app.exception_handler(BadInput)
async def _bad(_, ex):
    return J({"error": str(ex)}, 400)


@app.exception_handler(public.TooMany)
async def _slow_down(_, ex):
    return J({"error": str(ex)}, 429)


@app.exception_handler(FeedError)
async def _down(_, ex):
    return J({"error": str(ex), "feed": True}, 503)


@app.exception_handler(RequestValidationError)
async def _invalid(_, ex):
    e = ex.errors()[0]
    return J({"error": f"{e['loc'][-1]}: {e['msg']}"}, 400)


@app.exception_handler(Exception)
async def _crash(_, ex):
    return J({"error": f"internal error: {type(ex).__name__}"}, 500)


# ---------------------------------------------------------------- shell

@app.get("/")
def index(req: Request):
    if settings.public:
        r = Response((STATIC / "index.html").read_text().replace("<html", "<html data-public", 1), media_type="text/html")
        # No path: the browser scopes it to wherever the terminal is mounted
        r.set_cookie(public.COOKIE, public.visitor.get() or secrets.token_hex(16), max_age=400 * 86400, path=None, httponly=True, samesite="lax",
                     secure="https" in req.headers.get("cf-visitor", ""))
        return r
    if settings.demo:         # tells the page before it draws, so no pane opens on a function the demo lacks
        return Response((STATIC / "index.html").read_text().replace("<html", "<html data-demo", 1).replace("AAPL GP", "NVLO GP"), media_type="text/html")
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    t = screen.table()
    try:
        bar = load("SPY").index[-1]
    except Exception:
        bar = None
    return J({"ok": bar is not None, "uptime": time.time() - STARTED, "lake_bar": bar, "screen_symbols": 0 if t is None else len(t),
              "suite": suite.path().exists(), "demo": settings.demo, "public": settings.public, "llm": llm.ready(), "push": bool(settings.ntfy_topic), "feeds": list(cache.feed_log.values())})


@app.get("/api/search")
def search(q: str = Query(min_length=1, max_length=40)):
    hits = screen.lookup(q.strip())
    known = {h["symbol"] for h in hits}
    u = q.strip().upper()
    hits = [{"symbol": s, "name": n, "type": "Market", "exchange": ""} for s, n in feeds.NAMES.items()
            if s not in known and (s.startswith(u) or u in n.upper())][:4] + hits
    if len(hits) < 3 and len(u) >= 2:
        try:
            hits += [h for h in feeds.search(q.strip())["data"] if h["symbol"] not in {x["symbol"] for x in hits}]
        except (FeedError, BadInput):
            pass
    return J({"data": hits[:10]})


# ---------------------------------------------------------------- market data

@app.get("/api/quotes")
def quotes(symbols: str = Query(max_length=1500)):
    return J(feeds.quotes(norm_symbols(symbols, 100)))


@app.get("/api/board/{bid}")
def board(bid: str):
    return J(feeds.board(bid.upper()))


@app.get("/api/sectors")
def sectors():
    q = feeds.quotes([s for s, _ in feeds.SECTOR_ETFS])
    t = screen.table()
    rows = []
    for s, n in feeds.SECTOR_ETFS:
        if s in q["data"]:
            x = {} if t is None or s not in t.index else t.loc[s][["r5d", "r1m", "r3m", "ytd", "r12m"]].to_dict()
            rows.append({**q["data"][s], "name": n, **x})
    return J({"data": rows, "meta": q["meta"]})


@app.get("/api/heatmap")
def heatmap(n: int = Query(120, ge=20, le=250), span: str = Query("r1d", pattern="^(r1d|r5d|r1m|r3m|ytd|r12m)$")):
    t = screen.table()
    if t is None:
        raise BadInput("the market screen is still being built; try again in two minutes")
    d = t[(~t["etf"]) & (t["sector"] != "") & (t["country"] == "United States") & ~t["debt"]].sort_values("mcap", ascending=False)
    d = d[~d.index.isin(["GOOG", "BRK-A", "FOX", "NWS"])].head(n)      # one share class each
    meta = {"source": "lake (last close)", "as_of": bar_time(d["as_of"].max()), "stale": False, "error": None}
    live = {}
    if span == "r1d":
        try:
            q = feeds.quotes(list(d.index))
            live, meta = q["data"], q["meta"]
        except FeedError:
            pass
    return J({"data": [{"symbol": s, "name": r["name"], "sector": r["sector"], "mcap": r["mcap"],
                        "pct": live[s]["pct"] if s in live else r[span] * 100} for s, r in d.iterrows()], "meta": meta})


@app.get("/api/movers/{kind}")
def movers(kind: str):
    return J(feeds.movers(kind))


def with_today(sym: str, d: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    """Add the session the lake has not stored yet. Charts only: backtests never see a live bar."""
    if source_of(sym) != "lake":
        return d, False
    try:
        q = feeds.quotes([sym])["data"][sym]
        day = pd.Timestamp(q["time"], unit="s", tz="America/New_York").tz_localize(None).normalize()
        if q.get("state") == "EOD" or day <= d.index[-1] or not all(q.get(k) for k in ("open", "high", "low", "last")):
            return d, False
        # adjusted prices equal raw prices on the newest bar, so the live bar joins without rescaling
        d = d.copy()
        d.loc[day, ["open", "high", "low", "close", "raw_close", "volume"]] = [q["open"], q["high"], q["low"], q["last"], q["last"], q.get("volume") or 0]
        return d, True
    except (FeedError, BadInput, KeyError):
        return d, False


@app.get("/api/bars/{sym}")
def bars(sym: str, span: str = Query("1Y", pattern="^(1D|5D|1M|6M|YTD|1Y|3Y|5Y|MAX)$"), adjusted: bool = True):
    sym = norm_symbol(sym)
    if span in feeds.INTERVALS:
        r = feeds.intraday(sym, span)
        return J({"data": {"symbol": sym, "intraday": True, "bars": r["data"], "overlays": {}}, "meta": r["meta"]})
    d, live_bar = with_today(sym, load(sym))
    last = d.index[-1]
    start = {"6M": last - pd.DateOffset(months=6), "YTD": pd.Timestamp(last.year, 1, 1), "1Y": last - pd.DateOffset(years=1),
             "3Y": last - pd.DateOffset(years=3), "5Y": last - pd.DateOffset(years=5), "MAX": d.index[0]}[span]
    if not adjusted:
        f = d["raw_close"] / d["close"]
        d = d.assign(open=d["open"] * f, high=d["high"] * f, low=d["low"] * f, close=d["raw_close"])
    c = d["close"]
    lo, mid, hi = ta.bollinger(c)
    line, sig, hist = ta.macd(c)
    over = {"sma50": ta.sma(c, 50), "sma200": ta.sma(c, 200), "ema20": ta.ema(c, 20), "bb_lo": lo, "bb_hi": hi, "rsi": ta.rsi(c),
            "macd": line, "macd_signal": sig, "macd_hist": hist}
    v = d.loc[start:]
    days = [t.strftime("%Y-%m-%d") for t in v.index]
    return J({"data": {"symbol": sym, "intraday": False, "adjusted": adjusted,
                       "bars": [{"time": t, "open": o, "high": h, "low": l, "close": k, "volume": q} for t, o, h, l, k, q in
                                zip(days, v["open"], v["high"], v["low"], v["close"], v["volume"])],
                       "overlays": {k: s.loc[start:].round(5).tolist() for k, s in over.items()}},
              "meta": {"source": "simulated data" if settings.demo else source_of(sym) + (" + live quote" if live_bar else ""), "as_of": time.time() if live_bar else bar_time(last), "stale": False, "error": None}})


@app.get("/api/company/{sym}/{what}")
def company(sym: str, what: str, quarterly: bool = False, expiry: str | None = Query(None, max_length=10)):
    sym = norm_symbol(sym)
    fn = {"profile": feeds.profile, "analysts": feeds.analysts, "holders": feeds.holders, "filings": feeds.filings, "news": feeds.company_news,
          "financials": lambda s: feeds.financials(s, quarterly), "options": lambda s: feeds.option_chain(s, expiry)}.get(what)
    if not fn:
        raise BadInput(f"nothing called '{what[:20]}'")
    return J(fn(sym))


@app.get("/api/news")
def news():
    return J(feeds.news())


@app.get("/api/calendar/{kind}")
def calendar(kind: str):
    if kind not in ("eco", "ern"):
        raise BadInput("calendar must be eco or ern")
    return J(feeds.econ_calendar() if kind == "eco" else feeds.earnings_calendar())


@app.get("/api/treasury")
def treasury():
    return J(feeds.treasury())


@app.get("/api/regime")
def regime():
    d = risk.regime()
    return local(d, "lake (last close)", bar_time(d["as_of"]))


# ---------------------------------------------------------------- analytics

@app.get("/api/screen")
def run_screen(rules: str = Query("", max_length=600), kind: str = "stock", sector: str = Query("", max_length=40), sort: str = "mcap", desc: bool = True,
               limit: int = Query(100, ge=1, le=500)):
    d = screen.query([r for r in rules.split(",") if r.strip()], kind, sector, sort, desc, limit)
    return local(d, "lake (last close)", bar_time(d["as_of"]))


@app.get("/api/corr")
def corr(symbols: str = Query(max_length=400), days: int = Query(252, ge=30, le=2500)):
    d = risk.correlation(norm_symbols(symbols, 30), days)
    return local(d, "daily closes", bar_time(d["to"]))


@app.get("/api/compare")
def compare(symbols: str = Query(max_length=200), years: float = Query(3, gt=0, le=20)):
    syms = norm_symbols(symbols, 6)
    d = risk.compare(syms, (pd.Timestamp.now() - pd.Timedelta(days=int(years * 365.25))).strftime("%Y-%m-%d"))
    return local(d, "daily closes", bar_time(d["dates"][-1]))


@app.get("/api/optimise")
def optimise(symbols: str = Query(max_length=300), lookback: int = Query(252, ge=60, le=1260)):
    d = risk.optimise(norm_symbols(symbols, 20), lookback)
    return local(d, "daily closes", bar_time(d["to"]))


class OptionIn(BaseModel):
    spot: float = Field(gt=0, le=1e7, allow_inf_nan=False)
    strike: float = Field(gt=0, le=1e7, allow_inf_nan=False)
    days: float = Field(gt=0, le=7300, allow_inf_nan=False)
    vol: float = Field(gt=0, le=800, allow_inf_nan=False)          # percent
    rate: float = Field(ge=-10, le=100, allow_inf_nan=False)
    div: float = Field(0, ge=0, le=100, allow_inf_nan=False)
    call: bool = True
    market: float | None = Field(None, gt=0, allow_inf_nan=False)


@app.post("/api/option")
def price_option(o: OptionIn):
    T, v, r, q = o.days / 365, o.vol / 100, o.rate / 100, o.div / 100
    g = derivs.bsm(o.spot, o.strike, T, r, v, q, o.call)
    try:
        amer = derivs.binomial(o.spot, o.strike, T, r, v, q, o.call)
    except BadInput:
        amer = None
    sd = v * math.sqrt(T)
    grid = [o.spot * math.exp(sd * z / 8) for z in range(-24, 25)]
    return local({"european": g, "american": amer, "early_exercise": max(amer - g["price"], 0) if amer is not None else None,
                  "implied_vol": derivs.implied_vol(o.market, o.spot, o.strike, T, r, q, o.call) if o.market else None,
                  "breakeven": o.strike + (1 if o.call else -1) * g["price"],
                  "curve": [{"spot": s, "now": derivs.bsm(s, o.strike, T, r, v, q, o.call)["price"], "half": derivs.bsm(s, o.strike, T / 2, r, v, q, o.call)["price"],
                             "expiry": max((s - o.strike) * (1 if o.call else -1), 0), "delta": derivs.bsm(s, o.strike, T, r, v, q, o.call)["delta"]} for s in grid]}, "model")


class BondIn(BaseModel):
    coupon: float = Field(ge=0, le=100, allow_inf_nan=False)
    years: float = Field(gt=0, le=100, allow_inf_nan=False)
    yld: float | None = Field(None, ge=-20, le=200, allow_inf_nan=False)
    price: float | None = Field(None, gt=0, le=10000, allow_inf_nan=False)


@app.post("/api/bond")
def price_bond(b: BondIn):
    return local(derivs.bond(b.coupon / 100, b.years, None if b.yld is None else b.yld / 100, b.price), "model")


# ---------------------------------------------------------------- backtesting

@app.get("/api/strategies")
def strategies():
    return J({"data": [{"id": s.id, "name": s.name, "family": s.family, "blurb": s.blurb, "symbols": s.symbols, "source": s.source, "min_symbols": s.min_symbols,
                        "params": [{"name": p.name, "label": p.label, "default": p.default, "lo": p.lo, "hi": p.hi, "integer": p.integer} for p in s.params]}
                       for s in REGISTRY.values()]})


def suite_trials() -> list[float]:
    """The report's search happened on this data too; leaving it out would flatter every later run."""
    try:
        return json.loads(suite.path().read_text())["trial_sharpes_daily"]
    except (OSError, ValueError, KeyError):
        return []


class BacktestIn(BaseModel):
    strategy: str
    symbols: list[str] | None = Field(None, max_length=40)
    params: dict[str, float] = {}
    start: str | None = Field("2016-01-01", max_length=10)
    end: str | None = Field(None, max_length=10)
    cost_bps: float = Field(5.0, ge=0, le=500)


_bt_slots = threading.BoundedSemaphore(2)    # four cores, and everything else here needs some


@app.post("/api/backtest")
def run_backtest(b: BacktestIn):
    if settings.demo and b.strategy.startswith("ml_"):
        raise BadInput("the machine-learning strategies are too heavy for the public demo; see BTR for their results")
    public.limit("backtest")
    if not _bt_slots.acquire(timeout=20):
        raise BadInput("two backtests are already running; try again in a moment")
    try:
        d = backtest.report(b.strategy, b.symbols, b.params, b.start or None, b.end or None, b.cost_bps)
    finally:
        _bt_slots.release()
    ex = d.pop("_excess")
    if b.strategy != "buy_hold":
        store.record_trial(b.strategy, {"symbols": d["symbols"], "params": d["params"], "start": b.start, "end": b.end, "cost": b.cost_bps}, d["sharpe_daily"])
    tr = suite_trials() + store.trial_sharpes()
    d["evidence"] = {"trials": len(tr), "dsr": stats.dsr(ex, tr), "psr": stats.psr(ex), "luck_bar": stats.expected_max_sharpe(tr) * math.sqrt(252)}
    return local(d, "daily closes", bar_time(d["end"]))


@app.get("/api/suite")
def suite_report():
    if not suite.path().exists():
        raise BadInput("no report yet; run `bloomadj-suite` on the server")
    d = json.loads(suite.path().read_text())
    return local(d, "bloomadj-suite", pd.Timestamp(d["generated"]).timestamp())


# ---------------------------------------------------------------- watchlist and portfolio

@app.get("/api/watch")
def watch():
    syms = store.watchlist()
    if not syms:
        return local([], "yahoo quotes")
    q = feeds.quotes(syms)
    t = screen.table()
    out = []
    for s in syms:
        x = {} if t is None or s not in t.index else t.loc[s][["r5d", "r1m", "ytd", "rsi", "vs200"]].to_dict()
        out.append({**q["data"].get(s, {"symbol": s, "name": "No quote"}), **x})
    return J({"data": out, "meta": q["meta"]})


@app.put("/api/watch/{sym}")
def watch_add(sym: str):
    s = norm_symbol(sym)
    load(s)                                  # refuse symbols that do not exist
    store.watch_add(s)
    return J({"ok": True})


@app.delete("/api/watch/{sym}")
def watch_del(sym: str):
    store.watch_remove(norm_symbol(sym))
    return J({"ok": True})


SAMPLE = demo.HOLD if settings.demo else {"SPY": 60, "QQQ": 25, "AAPL": 40, "JPM": 35, "XOM": 60, "TLT": 120, "GLD": 30}


@app.get("/api/portfolio")
def portfolio():
    pos, sample = store.positions(), False
    if not pos:
        sample = True
        pos = [{"symbol": s, "qty": q, "cost": float(load(s)["raw_close"].iloc[-252])} for s, q in SAMPLE.items()]
    q = feeds.quotes([p["symbol"] for p in pos])
    rows = []
    for p in pos:
        x = q["data"].get(p["symbol"], {})
        last = x.get("last") or float(load(p["symbol"])["raw_close"].iloc[-1])
        rows.append({**p, "name": x.get("name", p["symbol"]), "last": last, "pct": x.get("pct"), "value": last * p["qty"], "day": (x.get("chg") or 0) * p["qty"],
                     "pnl": (last - p["cost"]) * p["qty"], "pnl_pct": (last / p["cost"] - 1) * (1 if p["qty"] > 0 else -1) if p["cost"] else None})
    gross = sum(abs(r["value"]) for r in rows)
    for r in rows:
        r["weight"] = r["value"] / gross
    try:
        rk = risk.portfolio({r["symbol"]: r["weight"] for r in rows}, gross)
    except BadInput as ex:
        rk = {"error": str(ex)}
    return J({"data": {"sample": sample, "positions": rows, "value": sum(r["value"] for r in rows), "gross": gross, "day": sum(r["day"] for r in rows),
                       "pnl": sum(r["pnl"] for r in rows), "risk": rk}, "meta": q["meta"]})


class PositionIn(BaseModel):
    symbol: str = Field(max_length=15)
    qty: float = Field(allow_inf_nan=False, ge=-1e9, le=1e9)
    cost: float = Field(0, ge=0, le=1e7, allow_inf_nan=False)


@app.post("/api/portfolio")
def set_position(p: PositionIn):
    s = norm_symbol(p.symbol)
    if p.qty:
        last = float(load(s)["raw_close"].iloc[-1])
        store.position_set(s, p.qty, p.cost or last)
    else:
        store.position_set(s, 0, 0)
    return J({"ok": True})


# ---------------------------------------------------------------- forward test

@app.get("/api/live")
def live_track():
    if settings.demo:
        raise FeedError(demo.OFF)
    algo, note = None, None
    if settings.algo_url:
        try:
            algo = feeds.algo_track()["data"]
        except FeedError as ex:
            note = str(ex)
    try:
        bt = {s["id"]: s["default"]["full"]["sharpe"] for s in json.loads(suite.path().read_text())["strategies"]}
    except (OSError, ValueError, KeyError):
        bt = {}
    d = live.track(bt, algo, settings.algo_name)
    return local({**d, "algo_error": note, "next_open": sessions.upcoming_open(time.time())}, "signal ledger, daily closes", bar_time(d["lake_bar"]))


# ---------------------------------------------------------------- rates, peers, events, filings

@app.get("/api/wirp")
def wirp():
    return J(feeds.fed_path())


@app.get("/api/peers/{sym}")
def peers(sym: str, symbols: str = Query("", max_length=150)):
    return J(feeds.peers(norm_symbol(sym), norm_symbols(symbols, 9) if symbols.strip() else []))


@app.get("/api/events/{sym}")
def events(sym: str):
    return J(feeds.events(norm_symbol(sym)))


_FID = Query(pattern=r"^\d{10}-\d{2}-\d{6}$")


@app.get("/api/filing/{sym}")
def filing(sym: str, id: str = _FID):
    r = filings.changes(norm_symbol(sym), id)
    return J({**r, "llm": llm.ready()})


@app.get("/api/filing/{sym}/summary")
def filing_summary(sym: str, id: str = _FID):
    if not llm.ready():
        raise BadInput(llm.SETUP.replace("ASK needs", "Summaries need"))
    with _llm_slots:
        return J(filings.summary(norm_symbol(sym), id))


# ---------------------------------------------------------------- ask

class Turn(BaseModel):
    q: str = Field(max_length=600)
    a: str = Field(max_length=6000)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=600)
    history: list[Turn] = Field([], max_length=6)


_llm_slots = threading.BoundedSemaphore(2)


@app.post("/api/ask")
def ask_question(a: AskIn):
    """Newline-delimited JSON: a line for each panel it opens, then the answer."""
    if not llm.ready():
        raise BadInput(llm.SETUP)
    public.model_call()

    def lines():
        with _llm_slots:
            try:
                for x in ask.answer(a.question.strip(), [t.model_dump() for t in a.history]):
                    yield json.dumps(clean(x)) + "\n"
            except Exception as ex:
                yield json.dumps({"error": str(ex) if isinstance(ex, (FeedError, BadInput)) else f"internal error: {type(ex).__name__}"}) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- alerts

class AlertIn(BaseModel):
    kind: str = Field(max_length=10)
    symbol: str | None = Field(None, max_length=15)
    op: str = Field("", max_length=1)
    value: float | None = Field(None, allow_inf_nan=False, le=1e9)
    rules: str = Field("", max_length=400)


@app.get("/api/alerts")
def alert_list():
    if settings.demo:
        raise FeedError(demo.OFF)
    return local(alerts.listing(), "terminal")


@app.post("/api/alerts")
def alert_add(a: AlertIn):
    return J(alerts.add(a.kind, a.symbol, a.op, a.value, a.rules))


@app.post("/api/alerts/test")
def alert_test():
    return J(alerts.fire(None, "Test alert", "If this is on your phone, push works."))


@app.delete("/api/alerts/{i}")
def alert_del(i: int):
    alerts.remove(i)
    return J({"ok": True})


# ---------------------------------------------------------------- layouts

class LayoutIn(BaseModel):
    count: int
    cmds: list[str] = Field(max_length=6)
    links: list[str] = Field([], max_length=6)


@app.get("/api/layouts")
def layout_list():
    return local(layouts.listing(), "terminal")


@app.put("/api/layouts/{name}")
def layout_save(name: str, b: LayoutIn):
    layouts.save(name, b.count, b.cmds, b.links)
    return J({"ok": True})


@app.delete("/api/layouts/{name}")
def layout_del(name: str):
    layouts.remove(name)
    return J({"ok": True})


# ---------------------------------------------------------------- streaming quotes

_CID = r"^[a-z0-9]{8,40}$"


class WatchIn(BaseModel):
    symbols: str = Field(max_length=4000)


@app.get("/api/stream")
async def stream(id: str = Query(pattern=_CID), symbols: str = Query(max_length=4000)):
    return StreamingResponse(hub.feed(id, norm_symbols(symbols, 300), public.visitor.get(), public.address.get()), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@app.put("/api/stream/{cid}")
async def stream_watch(cid: str, w: WatchIn):
    return J({"ok": hub.watch(cid, norm_symbols(w.symbols, 300))})


app.mount("/static", StaticFiles(directory=STATIC), name="static")


def main() -> None:
    import uvicorn
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=3)     # open streams never finish on their own


if __name__ == "__main__":
    main()
