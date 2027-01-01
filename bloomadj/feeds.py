"""Live, free, keyless data. Each function returns {"data": ..., "meta": ...} from cache.cached."""
from __future__ import annotations

import html
import io
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pandas as pd
from defusedxml import ElementTree

from . import derivs
from .cache import cached
from .config import BadInput, settings
from .lake import bar_time, load, source_of

BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
NY = ZoneInfo("America/New_York")
_yahoo = threading.BoundedSemaphore(4)     # Yahoo answers bursts with 429

QUOTES = "simulated data" if settings.demo else "yahoo quotes"
BOARDS = {
    "WEI": ("World equity indices", [
        ("Americas", [("^GSPC", "S&P 500"), ("^DJI", "Dow Jones"), ("^IXIC", "Nasdaq Comp"), ("^NDX", "Nasdaq 100"),
                      ("^RUT", "Russell 2000"), ("^VIX", "VIX"), ("^GSPTSE", "S&P/TSX"), ("^BVSP", "Ibovespa"), ("^MXX", "IPC Mexico")]),
        ("EMEA", [("^STOXX50E", "Euro Stoxx 50"), ("^FTSE", "FTSE 100"), ("^GDAXI", "DAX"), ("^FCHI", "CAC 40"),
                  ("^IBEX", "IBEX 35"), ("^SSMI", "SMI"), ("^AEX", "AEX"), ("^OMX", "OMX Stockholm 30")]),
        ("Asia/Pacific", [("^N225", "Nikkei 225"), ("^HSI", "Hang Seng"), ("000001.SS", "Shanghai Comp"), ("^KS11", "KOSPI"),
                          ("^TWII", "Taiwan TAIEX"), ("^BSESN", "Sensex"), ("^AXJO", "S&P/ASX 200"), ("^STI", "Straits Times")])]),
    "FXC": ("Currencies", [
        ("Majors", [("DX-Y.NYB", "Dollar index"), ("EURUSD=X", "EUR/USD"), ("GBPUSD=X", "GBP/USD"), ("USDJPY=X", "USD/JPY"),
                    ("USDCHF=X", "USD/CHF"), ("USDCAD=X", "USD/CAD"), ("AUDUSD=X", "AUD/USD"), ("NZDUSD=X", "NZD/USD")]),
        ("Crosses", [("EURGBP=X", "EUR/GBP"), ("EURJPY=X", "EUR/JPY"), ("GBPJPY=X", "GBP/JPY"), ("EURCHF=X", "EUR/CHF")]),
        ("Emerging", [("USDCNY=X", "USD/CNY"), ("USDINR=X", "USD/INR"), ("USDMXN=X", "USD/MXN"), ("USDBRL=X", "USD/BRL"),
                      ("USDKRW=X", "USD/KRW"), ("USDZAR=X", "USD/ZAR")])]),
    "GLCO": ("Commodity futures", [
        ("Energy", [("CL=F", "WTI crude"), ("BZ=F", "Brent crude"), ("NG=F", "Natural gas"), ("RB=F", "Gasoline"), ("HO=F", "Heating oil")]),
        ("Metals", [("GC=F", "Gold"), ("SI=F", "Silver"), ("HG=F", "Copper"), ("PL=F", "Platinum"), ("PA=F", "Palladium")]),
        ("Agriculture", [("ZC=F", "Corn"), ("ZW=F", "Wheat"), ("ZS=F", "Soybeans"), ("KC=F", "Coffee"), ("SB=F", "Sugar"),
                         ("CC=F", "Cocoa"), ("CT=F", "Cotton"), ("LE=F", "Live cattle")])]),
    "CRYP": ("Crypto", [("US dollar pairs", [(f"{c}-USD", n) for c, n in [
        ("BTC", "Bitcoin"), ("ETH", "Ethereum"), ("SOL", "Solana"), ("XRP", "XRP"), ("BNB", "BNB"), ("ADA", "Cardano"),
        ("DOGE", "Dogecoin"), ("AVAX", "Avalanche"), ("LINK", "Chainlink"), ("DOT", "Polkadot"), ("LTC", "Litecoin"), ("BCH", "Bitcoin Cash")]])]),
    "FUT": ("Index and rate futures", [
        ("Equity index", [("ES=F", "S&P 500 e-mini"), ("NQ=F", "Nasdaq 100 e-mini"), ("YM=F", "Dow e-mini"), ("RTY=F", "Russell 2000 e-mini")]),
        ("Treasury", [("ZT=F", "2-year note"), ("ZF=F", "5-year note"), ("ZN=F", "10-year note"), ("ZB=F", "30-year bond")]),
        ("Yields", [("^IRX", "13-week bill"), ("^FVX", "5-year yield"), ("^TNX", "10-year yield"), ("^TYX", "30-year yield")])]),
}
SECTOR_ETFS = [("XLK", "Technology"), ("XLF", "Financials"), ("XLV", "Health care"), ("XLY", "Cons. discretionary"),
               ("XLC", "Communication"), ("XLI", "Industrials"), ("XLP", "Cons. staples"), ("XLE", "Energy"),
               ("XLU", "Utilities"), ("XLRE", "Real estate"), ("XLB", "Materials")]
NAMES = {s: n for _, groups in BOARDS.values() for _, rows in groups for s, n in rows} | dict(SECTOR_ETFS)


def _get(url: str, timeout: float = 20, **kw) -> httpx.Response:
    r = httpx.get(url, headers={"User-Agent": BROWSER_UA, "Accept": "*/*"}, timeout=timeout, follow_redirects=True, **kw)
    r.raise_for_status()
    return r


def _nothing(why: str) -> Exception:
    """An empty answer means "no such thing" only if Yahoo is talking to us. When it refuses a session token, yfinance
    returns empty results and keeps the refusal text as the token; say that instead."""
    from yfinance.data import YfData
    if "Too Many" in (YfData()._crumb or ""):
        return RuntimeError("Yahoo is limiting requests from this server; try again in a few minutes")
    return BadInput(why)


# ---------------------------------------------------------------- quotes

QUOTE_FIELDS = {
    "regularMarketPrice": "last", "regularMarketChange": "chg", "regularMarketChangePercent": "pct",
    "regularMarketPreviousClose": "prev", "regularMarketOpen": "open", "regularMarketDayHigh": "high",
    "regularMarketDayLow": "low", "regularMarketVolume": "volume", "averageDailyVolume3Month": "adv",
    "marketCap": "mcap", "trailingPE": "pe", "forwardPE": "fpe", "dividendYield": "dy",
    "fiftyTwoWeekHigh": "hi52", "fiftyTwoWeekLow": "lo52", "bid": "bid", "ask": "ask", "currency": "ccy",
    "fullExchangeName": "exchange", "marketState": "state", "quoteType": "type", "regularMarketTime": "time",
    "exchangeDataDelayedBy": "delay", "postMarketPrice": "post", "postMarketChangePercent": "post_pct",
    "preMarketPrice": "pre", "preMarketChangePercent": "pre_pct",
}


def _yahoo_quotes(symbols: list[str]) -> dict:
    from yfinance.data import YfData
    out = {}
    for i in range(0, len(symbols), 100):
        with _yahoo:
            j = YfData().get_raw_json("https://query1.finance.yahoo.com/v7/finance/quote",
                                      params={"symbols": ",".join(symbols[i:i + 100]), "formatted": "false"})
        for q in j["quoteResponse"]["result"]:
            if q.get("regularMarketPrice") is not None:
                out[q["symbol"]] = {"symbol": q["symbol"],
                                    "name": NAMES.get(q["symbol"]) or q.get("longName") or q.get("shortName") or q["symbol"],
                                    **{v: q.get(k) for k, v in QUOTE_FIELDS.items()}}
    if not out and len(symbols) > 1:
        raise RuntimeError("no quotes returned")
    return out


LATEST: dict[str, tuple[float, dict]] = {}     # filled by the streaming loop, so panes need not ask Yahoo again


def tick(symbols: list[str]) -> dict:
    """One batched call for every symbol any open terminal is showing."""
    syms = sorted(set(symbols))
    r = cached("quotes:" + ",".join(syms), 4, QUOTES, lambda: _yahoo_quotes(syms), persist=False)
    if not r["meta"]["stale"]:
        LATEST.update({s: (r["meta"]["as_of"], q) for s, q in r["data"].items()})
    return r


def quotes(symbols: list[str]) -> dict:
    syms = sorted(set(symbols))
    hit = [LATEST.get(s) for s in syms]
    if all(hit) and time.time() - min(h[0] for h in hit) < 20:
        return {"data": {s: h[1] for s, h in zip(syms, hit)}, "meta": {"source": QUOTES, "as_of": min(h[0] for h in hit), "stale": False, "error": None}}
    try:
        return cached("quotes:" + ",".join(syms), 15, QUOTES, lambda: _yahoo_quotes(syms), persist=len(syms) > 1)
    except BadInput:
        raise
    except Exception as ex:
        out = {}
        for s in syms:                      # last resort: closing prices we already hold
            if source_of(s) != "lake":
                continue
            d = load(s)["raw_close"]
            if len(d) > 1:
                out[s] = {"symbol": s, "name": NAMES.get(s, s), "last": float(d.iloc[-1]), "prev": float(d.iloc[-2]),
                          "chg": float(d.iloc[-1] - d.iloc[-2]), "pct": float(d.iloc[-1] / d.iloc[-2] - 1) * 100,
                          "state": "EOD", "time": bar_time(d.index[-1])}
        if not out:
            raise
        return {"data": out, "meta": {"source": "lake (last close)", "as_of": max(q["time"] for q in out.values()),
                                      "stale": True, "error": str(ex)[:200]}}


def board(bid: str) -> dict:
    if bid not in BOARDS:
        raise BadInput(f"no board called {bid[:10]}")
    title, groups = BOARDS[bid]
    q = quotes([s for _, rows in groups for s, _ in rows])
    return {"data": {"title": title, "groups": [
        {"name": g, "rows": [q["data"][s] for s, _ in rows if s in q["data"]]} for g, rows in groups]}, "meta": q["meta"]}


# ---------------------------------------------------------------- charts

INTERVALS = {"1D": ("1d", "5m"), "5D": ("5d", "15m"), "1M": ("1mo", "60m")}


def intraday(sym: str, span: str) -> dict:
    if span not in INTERVALS:
        raise BadInput("intraday range must be 1D, 5D or 1M")

    def go():
        import yfinance as yf
        period, iv = INTERVALS[span]
        with _yahoo:
            h = yf.Ticker(sym).history(period=period, interval=iv, auto_adjust=False)
        if h.empty:
            raise BadInput(f"no intraday prices for {sym}")
        # The chart library draws UTC; shift to exchange-local so the axis reads in market time
        local = h.index.tz_localize(None)
        return [{"time": int(t.timestamp()), "open": o, "high": hi, "low": lo, "close": c, "volume": v}
                for t, o, hi, lo, c, v in zip(local, h["Open"], h["High"], h["Low"], h["Close"], h["Volume"]) if c == c]
    return cached(f"intra:{sym}:{span}", 60, "yahoo chart", go, persist=False)


# ---------------------------------------------------------------- company

PROFILE = ["longName", "shortName", "sector", "industry", "country", "city", "state", "website", "fullTimeEmployees",
           "longBusinessSummary", "quoteType", "currency", "financialCurrency", "exchange", "fundFamily", "category", "totalAssets", "marketCap",
           "enterpriseValue", "trailingPE", "forwardPE", "pegRatio", "trailingPegRatio", "priceToBook",
           "priceToSalesTrailing12Months", "enterpriseToEbitda", "enterpriseToRevenue", "profitMargins", "operatingMargins",
           "grossMargins", "returnOnEquity", "returnOnAssets", "revenueGrowth", "earningsGrowth", "totalRevenue", "ebitda",
           "freeCashflow", "totalCash", "totalDebt", "debtToEquity", "currentRatio", "dividendRate", "dividendYield",
           "payoutRatio", "beta", "sharesOutstanding", "floatShares", "sharesShort", "shortRatio", "shortPercentOfFloat",
           "heldPercentInsiders", "heldPercentInstitutions", "trailingEps", "forwardEps", "netExpenseRatio", "yield",
           "earningsTimestampStart", "exDividendDate"]


def profile(sym: str) -> dict:
    def go():
        import yfinance as yf
        with _yahoo:
            i = yf.Ticker(sym).info
        if not i or not (i.get("longName") or i.get("shortName")):
            raise _nothing(f"Yahoo has no record of {sym}")
        officers = [{"name": o.get("name"), "title": o.get("title"), "pay": o.get("totalPay")}
                    for o in (i.get("companyOfficers") or [])[:6]]
        return {k: i.get(k) for k in PROFILE} | {"officers": officers, "symbol": sym}
    return cached(f"profile:{sym}", 6 * 3600, "yahoo fundamentals", go)


STATEMENTS = {
    "income": ("income_stmt", "quarterly_income_stmt", [
        "Total Revenue|Operating Revenue", "Cost Of Revenue", "Gross Profit", "Research And Development", "Selling General And Administration",
        "Operating Income", "EBITDA", "Interest Expense", "Pretax Income", "Tax Provision", "Net Income", "Diluted EPS",
        "Diluted Average Shares"]),
    "balance": ("balance_sheet", "quarterly_balance_sheet", [
        "Cash Cash Equivalents And Short Term Investments", "Accounts Receivable", "Inventory", "Current Assets",
        "Net PPE", "Goodwill", "Total Assets", "Current Liabilities", "Total Debt", "Net Debt",
        "Total Liabilities Net Minority Interest", "Stockholders Equity", "Working Capital", "Ordinary Shares Number"]),
    "cash": ("cashflow", "quarterly_cashflow", [
        "Operating Cash Flow", "Capital Expenditure", "Free Cash Flow", "Depreciation And Amortization",
        "Stock Based Compensation", "Change In Working Capital", "Investing Cash Flow", "Financing Cash Flow",
        "Repurchase Of Capital Stock", "Cash Dividends Paid", "Issuance Of Debt", "Repayment Of Debt"]),
}


def financials(sym: str, quarterly: bool) -> dict:
    def go():
        import yfinance as yf
        t, out = yf.Ticker(sym), {}
        for key, (a, qn, rows) in STATEMENTS.items():
            with _yahoo:
                df = getattr(t, qn if quarterly else a)
            if df is None or df.empty:
                out[key] = {"periods": [], "rows": []}
                continue
            df = df[sorted(df.columns)]
            df = df.loc[:, df.notna().mean() > 0.4]     # Yahoo pads with a near-empty oldest column
            out[key] = {"periods": [c.strftime("%Y-%m-%d") for c in df.columns],
                        "rows": [{"label": names[0], "values": df.loc[hit].tolist()} for names in (r.split("|") for r in rows)
                                 if (hit := next((n for n in names if n in df.index), None))]}
        if not any(v["rows"] for v in out.values()):
            raise _nothing(f"no financial statements for {sym}; funds, indices and currencies do not file them")
        return out
    return cached(f"fin:{sym}:{quarterly}", 12 * 3600, "yahoo fundamentals", go)


def analysts(sym: str) -> dict:
    def go():
        import yfinance as yf
        t = yf.Ticker(sym)
        with _yahoo:
            tgt, rec, upg = t.analyst_price_targets, t.recommendations_summary, t.upgrades_downgrades
            est, hist = t.earnings_estimate, t.earnings_history
        if not tgt and (rec is None or len(rec) == 0):
            raise _nothing(f"no analyst coverage for {sym}")
        recs = lambda df, n: df.reset_index().head(n).to_dict("records") if df is not None and len(df) else []
        return {"targets": tgt, "ratings": recs(rec, 4), "changes": recs(upg, 25), "estimates": recs(est, 4), "history": recs(hist, 8)}
    return cached(f"anr:{sym}", 6 * 3600, "yahoo fundamentals", go)


def holders(sym: str) -> dict:
    def go():
        import yfinance as yf
        t = yf.Ticker(sym)
        with _yahoo:
            m, i = t.major_holders, t.institutional_holders
        if i is None or not len(i):
            raise _nothing(f"no institutional holders on record for {sym}")
        return {"major": {str(k): v for k, v in m.iloc[:, -1].items()} if m is not None and len(m) else {},
                "institutions": i.head(20).to_dict("records")}
    return cached(f"hds:{sym}", 24 * 3600, "yahoo fundamentals", go)


def _accession(url) -> str | None:
    m = re.search(r"\d{10}-\d{2}-\d{6}", url or "")
    return m[0] if m else None


def filings(sym: str) -> dict:
    def go():
        import yfinance as yf
        with _yahoo:
            f = yf.Ticker(sym).sec_filings
        if not f:
            raise _nothing(f"no SEC filings for {sym}")
        return [{"date": x.get("date"), "type": x.get("type"), "title": x.get("title"), "url": x.get("edgarUrl"),
                 "id": _accession(x.get("edgarUrl")), "doc": (x.get("exhibits") or {}).get(x.get("type"))} for x in f[:80]]
    return cached(f"cf:{sym}", 6 * 3600, "yahoo filings", go)


def search(q: str) -> dict:
    def go():
        import yfinance as yf
        with _yahoo:
            r = yf.Search(q, max_results=8, news_count=0).quotes
        return [{"symbol": x["symbol"], "name": x.get("longname") or x.get("shortname") or "", "type": x.get("typeDisp", ""),
                 "exchange": x.get("exchDisp", "")} for x in r if "symbol" in x]
    return cached(f"search:{q.lower()}", 24 * 3600, "yahoo search", go, persist=False)


# ---------------------------------------------------------------- options

def option_chain(sym: str, expiry: str | None) -> dict:
    def go():
        import yfinance as yf
        t = yf.Ticker(sym)
        with _yahoo:
            exps = list(t.options)
        if not exps:
            raise _nothing(f"no listed options for {sym}")
        # Default to an expiry at least a week out: today's options have no usable implied vol
        today = date.today()
        exp = expiry or next((e for e in exps if (date.fromisoformat(e) - today).days >= 7), exps[-1])
        if exp not in exps:
            raise BadInput(f"{sym} has no {exp[:12]} expiry")
        with _yahoo:
            ch = t.option_chain(exp)
        spot = float((ch.underlying or {}).get("regularMarketPrice") or load(sym)["raw_close"].iloc[-1])
        q = min(float((ch.underlying or {}).get("trailingAnnualDividendYield") or 0.0), 0.2)
        T = max(((datetime.fromisoformat(exp) + timedelta(hours=21)) - datetime.now(timezone.utc).replace(tzinfo=None))
                .total_seconds() / (365 * 86400), 1 / (365 * 24))
        r = short_rate(T)

        def side(df, call):
            rows = {}
            for x in df.to_dict("records"):
                bid, ask = x.get("bid") or 0, x.get("ask") or 0
                mid = (bid + ask) / 2 if bid > 0 and ask >= bid else None
                iv = derivs.implied_vol(mid, spot, x["strike"], T, r, q, call) if mid else None
                g = derivs.bsm(spot, x["strike"], T, r, iv, q, call) if iv else {}
                num = lambda v: 0 if v is None or v != v else int(v)
                rows[x["strike"]] = {"bid": bid, "ask": ask, "mid": mid, "last": x.get("lastPrice"), "iv": iv,
                                     "volume": num(x.get("volume")), "oi": num(x.get("openInterest")),
                                     **{k: g.get(k) for k in ("delta", "gamma", "theta", "vega")}}
            return rows
        c, p = side(ch.calls, True), side(ch.puts, False)
        strikes = sorted(set(c) | set(p))
        pain = _max_pain(strikes, c, p)
        atm = min(strikes, key=lambda k: abs(k - spot))
        ivs = [v for v in (c.get(atm, {}).get("iv"), p.get(atm, {}).get("iv")) if v]
        atm_iv = float(np.mean(ivs)) if ivs else None
        oi = lambda d, k: sum(v[k] for v in d.values())
        return {"symbol": sym, "expiry": exp, "expiries": exps, "spot": spot, "T": T, "rate": r, "div_yield": q,
                "atm_iv": atm_iv, "expected_move": spot * atm_iv * np.sqrt(T) if atm_iv else None, "max_pain": pain,
                "pc_oi": oi(p, "oi") / oi(c, "oi") if oi(c, "oi") else None,
                "pc_volume": oi(p, "volume") / oi(c, "volume") if oi(c, "volume") else None,
                "rows": [{"strike": k, "call": c.get(k), "put": p.get(k)} for k in strikes]}
    return cached(f"omon:{sym}:{expiry}", 300, "yahoo options", go)


def _max_pain(strikes, c, p):
    if not strikes:
        return None
    owed = lambda s: sum(max(s - k, 0) * v["oi"] for k, v in c.items()) + sum(max(k - s, 0) * v["oi"] for k, v in p.items())
    return min(strikes, key=owed) if any(v["oi"] for v in [*c.values(), *p.values()]) else None


# ---------------------------------------------------------------- rates

TENORS = {"1 Mo": 1 / 12, "1.5 Month": 0.125, "2 Mo": 1 / 6, "3 Mo": 0.25, "4 Mo": 1 / 3, "6 Mo": 0.5, "1 Yr": 1.0, "2 Yr": 2.0,
          "3 Yr": 3.0, "5 Yr": 5.0, "7 Yr": 7.0, "10 Yr": 10.0, "20 Yr": 20.0, "30 Yr": 30.0}


def parse_treasury(text: str) -> pd.DataFrame:
    df = pd.read_csv(io.StringIO(text))
    df["Date"] = pd.to_datetime(df["Date"], format="%m/%d/%Y")
    df = df.set_index("Date").sort_index()
    return df[[c for c in TENORS if c in df.columns]].apply(pd.to_numeric, errors="coerce")


def treasury() -> dict:
    def go():
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all"
               "?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
        y = date.today().year
        frames = []
        for yr in (y - 1, y):
            try:
                txt = _get(url.format(y=yr)).text
            except httpx.HTTPStatusError as ex:
                if yr == y and ex.response.status_code == 404:   # early January: no file until the year's first rates
                    continue
                raise
            if txt.strip().startswith("Date") and txt.count("\n") > 1:   # or there is one, still empty
                frames.append(parse_treasury(txt))
        df = pd.concat(frames).sort_index()
        last = df.index[-1]
        if df.index[0] > last - pd.Timedelta(days=365):   # around New Year, "1 year ago" is in the file before those
            df = pd.concat([parse_treasury(_get(url.format(y=y - 2)).text), df]).sort_index()

        def curve(d):
            row = df.loc[:d].iloc[-1].dropna()
            return {"date": row.name.strftime("%Y-%m-%d"), "tenors": [TENORS[c] for c in row.index],
                    "labels": [c.replace(" Month", "M").replace(" Mo", "M").replace(" Yr", "Y") for c in row.index], "yields": row.tolist()}
        now = curve(last)
        sp = pd.DataFrame({"2s10s": df["10 Yr"] - df["2 Yr"], "3m10y": df["10 Yr"] - df["3 Mo"], "5s30s": df["30 Yr"] - df["5 Yr"]}).dropna() * 100
        return {"curves": [{"label": n, **curve(last - pd.Timedelta(days=k))} for n, k in
                           [("Latest", 0), ("1 week ago", 7), ("1 month ago", 30), ("1 year ago", 365)]],
                "fit": derivs.fit_curve(now["tenors"], now["yields"]), "zeros": derivs.zero_curve(now["tenors"], now["yields"]),
                "spreads": {"dates": [d.strftime("%Y-%m-%d") for d in sp.index], **{c: sp[c].round(1).tolist() for c in sp}}}
    return cached("treasury", 3 * 3600, "US Treasury", go)


def short_rate(T: float) -> float:
    """Continuously compounded Treasury rate for an option of T years."""
    try:
        c = treasury()["data"]["curves"][0]
        y = float(np.interp(T, c["tenors"], c["yields"])) / 100
    except Exception:
        y = 0.04
    return 2 * float(np.log(1 + y / 2))


# ---------------------------------------------------------------- calendars

COUNTRIES = {k: v for k, v in (p.split(":") for p in (
    "AE:United Arab Emirates|AR:Argentina|AT:Austria|AU:Australia|BE:Belgium|BH:Bahrain|BR:Brazil|CA:Canada|CH:Switzerland|CL:Chile|CN:China|"
    "CO:Colombia|CZ:Czech Republic|DE:Germany|DK:Denmark|EE:Estonia|EG:Egypt|ES:Spain|EU:Euro Zone|FI:Finland|FR:France|GB:United Kingdom|"
    "GH:Ghana|GR:Greece|HK:Hong Kong|HU:Hungary|ID:Indonesia|IE:Ireland|IL:Israel|IN:India|IS:Iceland|IT:Italy|JP:Japan|KE:Kenya|KR:South Korea|"
    "KW:Kuwait|LT:Lithuania|LV:Latvia|MX:Mexico|MY:Malaysia|NA:Namibia|NG:Nigeria|NL:Netherlands|NO:Norway|NZ:New Zealand|OM:Oman|PE:Peru|"
    "PH:Philippines|PL:Poland|PT:Portugal|QA:Qatar|RO:Romania|RU:Russia|SA:Saudi Arabia|SE:Sweden|SG:Singapore|SK:Slovakia|TH:Thailand|"
    "TR:Turkey|TW:Taiwan|UA:Ukraine|UG:Uganda|US:United States|VN:Vietnam|ZA:South Africa|ZM:Zambia").split("|"))}
_CAL_URL = "https://query1.finance.yahoo.com/v1/finance/visualization"
_CAL_PAGE = 100       # Yahoo's ceiling for one answer


def _yahoo_calendar(kind: str, fields: list[str], start: date, end: date, extra: list[dict] = ()) -> list[list]:
    """Every row from start up to midnight UTC on end, oldest first. Asked for directly and not through
    yfinance's Calendars, which turns a genuine 0.0 reading into a missing one."""
    from yfinance.data import YfData
    op = lambda o, *a: {"operator": o, "operands": list(a)}
    query = op("AND", op("GTE", "startdatetime", start.isoformat()), op("LTE", "startdatetime", end.isoformat()), *extra)

    def page(offset: int) -> tuple[int, list[list]]:
        with _yahoo:
            r = YfData().post(_CAL_URL, params={"lang": "en-US", "region": "US"}, body={
                "sortType": "ASC", "sortField": "startdatetime", "entityIdType": kind, "includeFields": fields,
                "size": _CAL_PAGE, "offset": offset, "query": query})
        r.raise_for_status()
        res = ((r.json().get("finance") or {}).get("result") or [None])[0]
        if not res:
            raise RuntimeError("Yahoo refused the calendar request")
        return res.get("total") or 0, (res.get("documents") or [{}])[0].get("rows") or []

    total, rows = page(0)
    with ThreadPoolExecutor(3) as ex:
        for _, more in ex.map(page, range(_CAL_PAGE, total, _CAL_PAGE)):
            rows += more
    if len(rows) < total * 0.98:          # rows can move between pages; a missing page cannot be passed off as a quiet week
        raise RuntimeError(f"Yahoo sent {len(rows)} of {total} calendar rows")
    return rows


def _ny(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(NY)


def _txt(v) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", str(v or ""))).replace("\xa0", " ").strip()


def _weekdays(n: int) -> list[date]:
    d, out = date.today(), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def parse_econ(rows: list[list], days: list[date]) -> list[dict]:
    """[release, country, UTC time, period, actual, previous, revised-from] -> the ECO screen's rows."""
    out, seen = [], set()
    for name, cc, stamp, period, actual, previous, revised in rows:
        if not stamp:
            continue
        # Midnight UTC exactly is how Yahoo writes "this date, no time given"
        timed = "T00:00:00" not in stamp
        d, at = (_ny(stamp).date(), _ny(stamp).strftime("%H:%M")) if timed else (date.fromisoformat(stamp[:10]), "")
        event = re.sub(r"\s*\*\s*$", "", _txt(name))
        event = re.sub(r"\b(MM|QQ|YY)\b", lambda m: {"MM": "MoM", "QQ": "QoQ", "YY": "YoY"}[m[0]], event) + (f" ({_txt(period)})" if period else "")
        row = {"date": d.isoformat(), "time": at, "country": COUNTRIES.get(cc, _txt(cc)), "event": event, "actual": _txt(actual),
               "previous": _txt(previous), "revised": _txt(revised), "about": ""}
        key = (row["date"], at, cc, event)
        if d in days and key not in seen:
            seen.add(key)
            out.append(row)
    return sorted(out, key=lambda r: (r["date"], r["time"] or "99"))


def econ_calendar() -> dict:
    def go():
        days = _weekdays(5)
        return parse_econ(_yahoo_calendar("economic_event", ["econ_release", "country_code", "startdatetime", "period", "after_release_actual",
                                                             "prior_release_actual", "originally_reported_actual"], days[0], days[-1] + timedelta(days=2)), days)
    return cached("eco", 1800, "yahoo calendar", go, background=True)


def parse_earnings(rows: list[list], days: list[date], listed: pd.DataFrame | None) -> list[dict]:
    """[symbol, name, market cap, UTC time, timing code, EPS forecast, reported EPS] -> the ERN screen's rows.
    With `listed`, only symbols on a US exchange: Yahoo mixes in hundreds of over-the-counter ones."""
    eps, out = lambda v: "" if v is None else f"{v:.2f}", {}
    for sym, name, cap, stamp, code, forecast, reported in rows:
        if not sym or not stamp or (listed is not None and sym not in listed.index):
            continue
        t = _ny(stamp)
        if t.date() not in days:
            continue
        clock = "Before open" if (t.hour, t.minute) < (9, 30) else "After close" if t.hour >= 16 else "During market"
        r = {"date": t.date().isoformat(), "when": {"BMO": "Before open", "AMC": "After close", "TAS": clock}.get(code, "Not stated"), "symbol": sym,
             "name": _txt(name) or (_txt(listed.loc[sym, "name"]) if listed is not None else ""), "mcap": int(cap) if cap else None,
             "eps": eps(forecast), "reported": eps(reported)}
        key = (r["date"], sym)            # a forecast row and a results row can both exist for one day
        if key not in out or (r["reported"] and not out[key]["reported"]):
            out[key] = r
    return sorted(out.values(), key=lambda r: (r["date"], -(r["mcap"] or 0)))


def earnings_calendar() -> dict:
    def go():
        from . import screen
        days, eq = _weekdays(5), lambda k, v: {"operator": "EQ", "operands": [k, v]}
        rows = _yahoo_calendar("sp_earnings", ["ticker", "companyshortname", "intradaymarketcap", "startdatetime", "startdatetimetype", "epsestimate", "epsactual"],
                               days[0], days[-1] + timedelta(days=2),
                               [eq("region", "us"), {"operator": "OR", "operands": [eq("eventtype", "EAD"), eq("eventtype", "ERA")]}])
        return parse_earnings(rows, days, screen.table())
    return cached("ern", 3 * 3600, "yahoo calendar", go, background=True)


# ---------------------------------------------------------------- news

NEWS = [("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
        ("CNBC Markets", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
        ("CNBC Economy", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
        ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
        ("Seeking Alpha", "https://seekingalpha.com/market_currents.xml"),
        ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml"),
        ("ECB", "https://www.ecb.europa.eu/rss/press.html"),
        ("SEC", "https://www.sec.gov/news/pressreleases.rss")]
NEWS = [n for i, n in enumerate(NEWS) if n[1] not in [m[1] for m in NEWS[:i]]]


def parse_rss(source: str, text: str) -> list[dict]:
    root = ElementTree.fromstring(text)
    out = []
    for it in root.iter("item"):
        g = lambda t: (it.findtext(t) or "").strip()
        link = g("link")
        if not g("title") or not link.startswith(("http://", "https://")):
            continue
        try:
            d = parsedate_to_datetime(g("pubDate"))
            ts = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError, TypeError):
            continue
        out.append({"source": source, "title": _txt(g("title")), "url": link, "time": ts, "summary": _txt(g("description"))[:400]})
    return out


def news() -> dict:
    def go():
        items, failed = [], []
        for name, url in NEWS:
            try:
                items += parse_rss(name, _get(url, timeout=10).text)
            except Exception:
                failed.append(name)
        if not items:
            raise RuntimeError("every news feed failed")
        seen, out = set(), []
        for i in sorted(items, key=lambda i: -i["time"]):
            k = re.sub(r"\W+", "", i["title"].lower())[:70]
            if k not in seen:
                seen.add(k)
                out.append(i)
        return {"items": out[:150], "failed": failed}
    return cached("news", 180, "news wires", go)


def company_news(sym: str) -> dict:
    def go():
        import yfinance as yf
        with _yahoo:
            raw = yf.Ticker(sym).get_news(count=40)
        out = []
        for n in raw:
            c = n.get("content") or {}
            url = ((c.get("canonicalUrl") or {}).get("url")) or ((c.get("clickThroughUrl") or {}).get("url")) or ""
            if c.get("title") and url.startswith("http") and c.get("pubDate"):
                out.append({"source": (c.get("provider") or {}).get("displayName", ""), "title": _txt(c["title"]), "url": url,
                            "time": pd.Timestamp(c["pubDate"]).timestamp(), "summary": _txt(c.get("summary"))[:400]})
        return {"items": sorted(out, key=lambda i: -i["time"]), "failed": []}
    return cached(f"cn:{sym}", 300, "yahoo news", go)


# ---------------------------------------------------------------- movers

def movers(kind: str) -> dict:
    ids = {"gainers": "day_gainers", "losers": "day_losers", "active": "most_actives"}
    if kind not in ids:
        raise BadInput("movers must be gainers, losers or active")

    def go():
        import yfinance as yf
        with _yahoo:
            q = yf.screen(ids[kind], count=40)["quotes"]
        return [{"symbol": x["symbol"], "name": x.get("shortName") or "", "last": x.get("regularMarketPrice"), "pct": x.get("regularMarketChangePercent"),
                 "chg": x.get("regularMarketChange"), "volume": x.get("regularMarketVolume"), "adv": x.get("averageDailyVolume3Month"),
                 "mcap": x.get("marketCap")} for x in q]
    return cached(f"movers:{kind}", 60, "yahoo screener", go)


# ---------------------------------------------------------------- chart events

def events(sym: str) -> dict:
    """Dividends, splits and earnings dates for the chart. Funds have no earnings; that is not an error."""
    def go():
        import yfinance as yf
        t = yf.Ticker(sym)
        with _yahoo:
            a = t.history(period="max", interval="1d", auto_adjust=False, actions=True)
            try:
                e = t.earnings_dates
            except Exception:
                e = None
        day = lambda ts: pd.Timestamp(ts).strftime("%Y-%m-%d")
        col = lambda c: a[c][a[c] != 0] if c in a else pd.Series(dtype=float)
        out = [{"date": day(d), "kind": "dividend", "value": float(v)} for d, v in col("Dividends").items()]
        out += [{"date": day(d), "kind": "split", "value": float(v)} for d, v in col("Stock Splits").items()]
        for d, r in (e.iterrows() if e is not None else ()):
            out.append({"date": day(d), "kind": "earnings", "after_close": pd.Timestamp(d).hour >= 16, "estimate": r.get("EPS Estimate"),
                        "value": r.get("Reported EPS"), "surprise": r.get("Surprise(%)")})
        return sorted(out, key=lambda x: x["date"])
    return cached(f"events:{sym}", 12 * 3600, "yahoo fundamentals", go)


# ---------------------------------------------------------------- relative value

def peers(sym: str, chosen: list[str]) -> dict:
    """Same-industry companies by size, or whatever the caller names, with valuation and growth side by side."""
    from . import screen
    how = "chosen by you"
    if not chosen:
        t = screen.table()
        if t is not None and sym in t.index and t.loc[sym, "industry"]:
            d = t[(t["industry"] == t.loc[sym, "industry"]) & ~t["etf"] & ~t["debt"]].sort_values("mcap", ascending=False)
            d = d[~d["name"].str.lower().str.split().str[0].duplicated() | (d.index == sym)]        # one share class each
            # nearest in size, so a small company is not measured only against the giants
            near = (np.log(d["mcap"].clip(lower=1)) - np.log(max(t.loc[sym, "mcap"], 1))).abs().sort_values()
            chosen, how = [s for s in near.index if s != sym][:8], f"nearest in size in {t.loc[sym, 'industry']}, as Yahoo files it"
        if not chosen:
            def go():
                from yfinance.data import YfData
                with _yahoo:
                    j = YfData().get_raw_json(f"https://query1.finance.yahoo.com/v6/finance/recommendationsbysymbol/{sym}")
                return [x["symbol"] for x in j["finance"]["result"][0]["recommendedSymbols"]]
            chosen, how = cached(f"peers:{sym}", 7 * 86400, "yahoo search", go)["data"], "similar names by Yahoo"
    syms = [sym] + [s for s in dict.fromkeys(chosen) if s != sym][:9]

    def one(s):
        try:
            return profile(s)
        except Exception:
            return None
    with ThreadPoolExecutor(4) as ex:
        got = dict(zip(syms, ex.map(one, syms)))
    if not got[sym]:
        raise BadInput(f"no fundamentals for {sym}")
    F = {"mcap": "marketCap", "pe": "trailingPE", "fpe": "forwardPE", "ev_ebitda": "enterpriseToEbitda", "ps": "priceToSalesTrailing12Months",
         "pb": "priceToBook", "rev_g": "revenueGrowth", "eps_g": "earningsGrowth", "gm": "grossMargins", "om": "operatingMargins", "nm": "profitMargins", "roe": "returnOnEquity"}
    rows = [{"symbol": s, "name": p["data"].get("longName") or s, **{k: p["data"].get(v) for k, v in F.items()}} for s, p in got.items() if p]
    for r in rows:
        x = got[r["symbol"]]["data"]
        # An ADR is priced in dollars but reports in its own currency, and Yahoo divides one by the other
        a, b = x.get("financialCurrency"), x.get("currency")
        r["mixed"] = bool(a and b and a != b)
        if not a or a != b:           # an unknown currency is not proof that the two match
            r.update(ev_ebitda=None, ps=None, pb=None)
    med = {}
    for k in F:
        v = [r[k] for r in rows if r["symbol"] != sym and isinstance(r[k], (int, float)) and (r[k] > 0 or k not in ("pe", "fpe", "ev_ebitda", "ps", "pb"))]
        med[k] = float(np.median(v)) if v else None
    return {"data": {"symbol": sym, "how": how, "rows": rows, "median": med, "missing": [s for s, p in got.items() if not p], "mixed": [r["symbol"] for r in rows if r["mixed"]]},
            "meta": {**got[sym]["meta"], "as_of": min(p["meta"]["as_of"] for p in got.values() if p)}}


# ---------------------------------------------------------------- Fed funds futures

MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def parse_fomc(text: str) -> list[date]:
    """Scheduled decision days: the last day of each meeting on the Fed's calendar page."""
    out = []
    parts = re.split(r"(20\d\d) FOMC Meetings", text)
    for year, body in zip(parts[1::2], parts[2::2]):
        for m, d in re.findall(r'fomc-meeting__month[^>]*>(.*?)</div>.*?fomc-meeting__date[^>]*>(.*?)</div>', body, re.S):
            m, d = _txt(m).lower(), _txt(d).lower()
            if "notation" in d or "unscheduled" in d or "cancel" in d or not re.search(r"\d", d):
                continue
            mon = MONTHS.get(re.split(r"[/\s]+", m.strip())[-1][:3])
            if mon:
                out.append(date(int(year), mon, int(re.findall(r"\d+", d)[-1])))
    return sorted(set(out))


def fed_path() -> dict:
    def go():
        from yfinance.data import YfData
        today = datetime.now(NY).date()
        fomc = parse_fomc(_get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm").text)
        ahead = [d for d in fomc if d > today or (d == today and datetime.now(NY).hour < 14)]
        if not ahead:
            raise RuntimeError("no future meetings on the Fed's calendar page")
        e = _get("https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json").json()["refRates"][0]
        months = [((today.year * 12 + today.month - 1 + i) // 12, (today.month - 1 + i) % 12 + 1) for i in range(16)]
        sym = {f"ZQ{'FGHJKMNQUVXZ'[m - 1]}{y % 100:02d}.CBT": (y, m) for y, m in months}
        with _yahoo:
            q = YfData().get_raw_json("https://query1.finance.yahoo.com/v7/finance/quote", params={"symbols": ",".join(sym), "formatted": "false"})["quoteResponse"]["result"]
        avg = {sym[x["symbol"]]: 100 - x["regularMarketPrice"] for x in q if x.get("symbol") in sym and x.get("regularMarketPrice")}
        if len(avg) < 3:
            raise RuntimeError("fed funds futures are not quoted")
        return derivs.fed_path(avg, ahead, e["percentRate"], e["targetRateFrom"], e["targetRateTo"]) | {"effr_date": e["effectiveDate"]}
    return cached("wirp", 600, "CBOT futures via yahoo, NY Fed, FOMC calendar", go)


# ---------------------------------------------------------------- another paper account

def algo_track() -> dict:
    def go():
        j = httpx.get(settings.algo_url, timeout=10).json()
        pts = [{"date": str(p["time"])[:10], "value": float(p["value"])} for p in j.get("live") or []]
        if not pts:
            raise RuntimeError("the paper account has no marks yet")
        return pts
    return cached("algo", 900, settings.algo_name, go)
