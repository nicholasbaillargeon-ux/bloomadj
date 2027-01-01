import json
import threading
import time

import pandas as pd
import pytest

from bloomadj import cache, feeds, screen, store, suite
from bloomadj.cache import FeedError


def test_page_and_assets(client):
    r = client.get("/")
    assert r.status_code == 200 and "default-src 'self'" in r.headers["content-security-policy"]
    for a in ("app.js", "screens.js", "lib.js", "app.css", "vendor/lightweight-charts.js", "fonts/mono-400.woff2"):
        assert client.get("/static/" + a).status_code == 200


@pytest.mark.parametrize("path", ["health", "strategies", "bars/AAPL", "bars/BRK.B", "regime", "corr?symbols=SPY,TLT", "compare?symbols=SPY,GLD",
                                  "optimise?symbols=SPY,TLT,GLD&lookback=126", "portfolio", "watch", "quotes?symbols=SPY"])
def test_offline_endpoints_answer_or_explain(client, path):
    """No network at all: every screen either works from the lake or says what is wrong."""
    r = client.get("/api/" + path)
    assert r.status_code in (200, 400, 503)
    if path != "bars/BRK.B":
        assert r.status_code == 200, r.text[:300]


def test_quotes_fall_back_to_last_close_and_say_so(client):
    m = client.get("/api/quotes?symbols=SPY").json()["meta"]
    assert m["stale"] and "last close" in m["source"]


@pytest.mark.parametrize("path", ["news", "treasury", "calendar/eco", "movers/gainers", "company/AAPL/profile"])
def test_dead_feed_is_a_503_not_an_empty_table(client, path):
    r = client.get("/api/" + path)
    assert r.status_code == 503 and r.json()["feed"]


@pytest.mark.parametrize("body,needle", [
    ({"strategy": "nope"}, "unknown strategy"), ({"strategy": "sma_cross", "params": {"fast": 200, "slow": 50}}, "shorter"),
    ({"strategy": "sma_cross", "params": {"fast": 1e9}}, "between"), ({"strategy": "pairs", "symbols": ["SPY"]}, "at least 2"),
    ({"strategy": "buy_hold", "symbols": ["../x"]}, "valid symbol"), ({"strategy": "buy_hold", "start": "banana"}, "not a date"),
    ({"strategy": "buy_hold", "start": "2026-12-01"}, "fewer than 60"), ({"strategy": "buy_hold", "params": {"z": 1}}, "no parameter")])
def test_bad_backtests_are_explained(client, body, needle):
    r = client.post("/api/backtest", json=body)
    assert r.status_code == 400 and needle in r.json()["error"]


def test_backtest_counts_distinct_trials_only(client):
    n = lambda **k: client.post("/api/backtest", json={"strategy": "sma_cross", "start": "2021-01-01", **k}).json()["data"]["evidence"]["trials"]
    a = n()
    assert n() == a and n(cost_bps=6) == a + 1


def test_suite_search_counts_against_later_runs(client):
    go = lambda: client.post("/api/backtest", json={"strategy": "donchian", "start": "2021-01-01"}).json()["data"]["evidence"]
    a = go()
    suite.path().write_text(json.dumps({"trial_sharpes_daily": [0.06, -0.05, 0.03, -0.04] * 30}))
    try:
        b = go()
    finally:
        suite.path().unlink()
    assert b["trials"] == a["trials"] + 120 and b["luck_bar"] > 0.5


def test_strict_json_everywhere(client):
    bad = lambda c: pytest.fail(f"non-standard JSON constant {c}")
    json.loads(client.get("/api/bars/AAPL?span=MAX").text, parse_constant=bad)


def test_watchlist_and_portfolio_round_trip(client):
    assert client.put("/api/watch/XOM").status_code == 200 and "XOM" in store.watchlist()
    client.delete("/api/watch/XOM")
    assert "XOM" not in store.watchlist()
    assert client.get("/api/portfolio").json()["data"]["sample"]
    client.post("/api/portfolio", json={"symbol": "jpm", "qty": 10, "cost": 50})
    client.post("/api/portfolio", json={"symbol": "TLT", "qty": -5, "cost": 50})
    d = client.get("/api/portfolio").json()["data"]
    assert not d["sample"] and {p["symbol"] for p in d["positions"]} == {"JPM", "TLT"}
    assert sum(c["risk"] for c in d["risk"]["contrib"]) == pytest.approx(1)
    for s in ("JPM", "TLT"):
        client.post("/api/portfolio", json={"symbol": s, "qty": 0})


def test_cross_site_writes_refused(client):
    r = client.put("/api/watch/SPY", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_option_and_bond_endpoints(client):
    r = client.post("/api/option", json={"spot": 42, "strike": 40, "days": 182.5, "vol": 20, "rate": 10}).json()["data"]
    assert r["european"]["price"] == pytest.approx(4.76, abs=0.01)
    assert client.post("/api/option", json={"spot": -1, "strike": 40, "days": 1, "vol": 20, "rate": 1}).status_code == 400
    assert client.post("/api/bond", json={"coupon": 5, "years": 10, "yld": 5}).json()["data"]["price"] == pytest.approx(100)


def test_cache_serves_last_good_then_recovers(monkeypatch):
    monkeypatch.setattr(cache.settings, "offline", False)
    state = {"ok": True, "calls": 0}

    def fn():
        state["calls"] += 1
        if not state["ok"]:
            raise RuntimeError("down")
        return [float("nan"), 1]
    assert cache.cached("t", 0, "x", fn)["data"] == [None, 1]
    state["ok"] = False
    r = cache.cached("t", 0, "x", fn)
    assert r["data"] == [None, 1] and r["meta"]["stale"] and "down" in r["meta"]["error"]
    n = state["calls"]
    cache.cached("t", 0, "x", fn)
    assert state["calls"] == n                     # backs off instead of hammering a dead feed
    monkeypatch.setattr(cache, "RETRY_AFTER", 0)
    state["ok"] = True
    assert not cache.cached("t", 0, "x", fn)["meta"]["stale"]
    with pytest.raises(FeedError):
        cache.cached("never", 0, "x", lambda: 1 / 0)


def test_background_refresh_never_makes_the_reader_wait(monkeypatch):
    monkeypatch.setattr(cache.settings, "offline", False)
    gate, calls = threading.Event(), []

    def slow():
        calls.append(1)
        assert gate.wait(5)
        return "new"

    def settle():
        end = time.time() + 5
        while "bg" in cache._refreshing and time.time() < end:
            time.sleep(0.01)
        assert "bg" not in cache._refreshing

    assert cache.cached("bg", 0, "x", lambda: "old", background=True)["data"] == "old"   # nothing saved yet: fetched inline
    t0 = time.time()
    for _ in range(3):                             # the feed is hung, and is asked only once
        r = cache.cached("bg", 0, "x", slow, background=True)
        assert r["data"] == "old" and r["meta"]["stale"]
    assert time.time() - t0 < 1
    gate.set()
    settle()
    assert len(calls) == 1
    r = cache.cached("bg", 60, "x", slow, background=True)
    assert r["data"] == "new" and not r["meta"]["stale"]

    cache.cached("bg", 0, "x", lambda: 1 / 0, background=True)                           # a failure keeps the last good answer
    settle()
    r = cache.cached("bg", 0, "x", slow, background=True)
    assert r["data"] == "new" and "ZeroDivisionError" in r["meta"]["error"]
    assert len(calls) == 1 and "bg" not in cache._refreshing                             # and backs off


def test_rss_parser_drops_bad_links_and_refuses_entities():
    x = "<rss><channel><item><title>A &amp;amp; B</title><link>https://x.y/1</link><pubDate>Tue, 15 Dec 2026 13:00:14 -0500</pubDate></item>" \
        "<item><title>bad</title><link>javascript:alert(1)</link><pubDate>Tue, 15 Dec 2026 13:00:14 -0500</pubDate></item></channel></rss>"
    assert [i["title"] for i in feeds.parse_rss("s", x)] == ["A & B"]
    with pytest.raises(Exception):
        feeds.parse_rss("s", '<!DOCTYPE a [<!ENTITY b "c">]><rss>&b;</rss>')


def test_treasury_parser_tolerates_missing_tenors():
    d = feeds.parse_treasury('Date,"1 Mo","2 Yr","10 Yr"\n12/15/2026,4.3,,4.8\n12/14/2026,4.2,4.7,4.9\n')
    assert d.index.is_monotonic_increasing and d["2 Yr"].isna().sum() == 1


@pytest.mark.parametrize("missing,status,works", [(0, 404, True), (0, 500, False), (1, 404, False)])
def test_treasury_survives_a_new_year_with_no_file_yet(monkeypatch, missing, status, works):
    """On January 1st the Treasury has no file for the new year; last year's rates are still the latest."""
    year = pd.Timestamp.now().year
    head = "Date," + ",".join(f'"{t}"' for t in feeds.TENORS)
    def get(url, **kw):
        yr, req = int(url.split(".csv/")[1][:4]), feeds.httpx.Request("GET", url)
        if yr == year - missing:
            feeds.httpx.Response(status, request=req).raise_for_status()
        rows = "".join(f"\n12/{d}/{yr}," + ",".join(["4.2"] * len(feeds.TENORS)) for d in (31, 30))
        return feeds.httpx.Response(200, text=head + rows + "\n", request=req)
    monkeypatch.setattr(feeds, "_get", get)
    monkeypatch.setattr(feeds, "cached", lambda key, ttl, source, fn: fn())
    if works:
        dates = [c["date"] for c in feeds.treasury()["curves"]]
        assert dates[0] == f"{year - 1}-12-31" and dates[3][:7] == f"{year - 2}-12"   # a year back is an older file
    else:
        with pytest.raises(feeds.httpx.HTTPStatusError):
            feeds.treasury()


DAYS = [pd.Timestamp(d).date() for d in ("2026-12-29", "2026-12-30")]


def test_econ_calendar_times_zeros_and_undated():
    rows = feeds.parse_econ([
        ["Initial Jobless Clm *", "US", "2026-12-30T13:30:00.000Z", None, None, "181", None],
        ["PCE Price Index MM*", "US", "2026-12-29T13:30:00.000Z", "Nov", "0", "0.3", "0.2"],
        ["PCE Price Index MM*", "US", "2026-12-29T13:30:00.000Z", "Nov", "0", "0.3", "0.2"],
        ["CPI YY", "QA", "2026-12-30T00:00:00.000Z", "Nov", None, "1.1", None],
        ["Out of range", "US", "2027-01-04T15:00:00.000Z", None, None, None, None]], DAYS)
    assert [(r["date"], r["time"], r["country"], r["event"]) for r in rows] == [
        ("2026-12-29", "08:30", "United States", "PCE Price Index MoM (Nov)"),
        ("2026-12-30", "08:30", "United States", "Initial Jobless Clm"),
        ("2026-12-30", "", "Qatar", "CPI YoY (Nov)")]          # date kept, not pushed back to the evening before
    assert rows[0]["actual"] == "0" and rows[1]["actual"] == ""          # a zero reading is a reading


def test_earnings_calendar_listed_only_and_results_win():
    listed = pd.DataFrame({"name": ["Oracle", "Zedge"]}, index=["ORCL", "ZDGE"])
    rows = feeds.parse_earnings([
        ["ZDGE", None, 3e7, "2026-12-29T14:00:00.000Z", "TAS", 0.02, 0.0],
        ["ORCL", "Oracle Corporation", 3.6e11, "2026-12-29T21:00:00.000Z", "AMC", 1.89, None],
        ["ORCL", "Oracle Corporation", 3.6e11, "2026-12-29T21:05:00.000Z", "TAS", 1.89, 2.04],
        ["WEXPF", "Western Exploration", 2.6e7, "2026-12-29T10:00:00.000Z", "TNS", None, None]], DAYS, listed)
    assert [(r["symbol"], r["name"], r["when"], r["eps"], r["reported"]) for r in rows] == [
        ("ORCL", "Oracle Corporation", "After close", "1.89", "2.04"), ("ZDGE", "Zedge", "Before open", "0.02", "0.00")]


def test_company_list_merge():
    companies = pd.DataFrame({"name": ["Apple Inc.", "AGNC Investment Corp.", "New Co"], "sector": ["Technology", "Real Estate", "Energy"],
                              "industry": ["Consumer Electronics", "REIT—Mortgage", "Oil & Gas E&P"], "mcap": [5e12, float("nan"), 1e9]}, index=["AAPL", "AGNCL", "NEWC"])
    funds = pd.Series({"SPY": "SPDR S&P 500 ETF Trust"})
    old = pd.DataFrame({"name": ["Apple", "AGNC Depositary Shares 7.75% Preferred"], "country": ["United States", ""], "etf": [False, False]}, index=["AAPL", "AGNCL"])
    d = screen.merge(companies, funds, old)
    assert d.loc["AAPL"].tolist() == ["Apple Inc.", "Technology", "Consumer Electronics", 5e12, "United States", False]
    assert d.loc["SPY", "etf"] and d.loc["SPY", "name"] == funds["SPY"] and d.loc["NEWC", "country"] == ""
    assert "Preferred" in d.loc["AGNCL", "name"]          # still recognisable, so it stays out of stock screens


def test_company_list_failure_keeps_the_old_list_and_says_so(monkeypatch, tmp_path, capsys):
    import os
    old = pd.DataFrame({"name": ["Apple"], "sector": ["Technology"], "industry": ["x"], "mcap": [1.0], "country": ["United States"], "etf": [False]}, index=["AAPL"])
    old.to_parquet(tmp_path / "names.parquet")
    os.utime(tmp_path / "names.parquet", (0, 0))
    monkeypatch.setattr(screen.settings, "data_dir", tmp_path)
    monkeypatch.setattr(screen, "_companies", lambda: (_ for _ in ()).throw(RuntimeError("blocked")))
    assert screen.names().equals(old)
    assert "blocked; using the list from 19" in capsys.readouterr().err


def test_a_saved_screen_with_an_old_sector_name_still_works(monkeypatch):
    t = pd.DataFrame({"sector": ["Financial Services", "Energy"], "mcap": [2.0, 1.0], "etf": False, "debt": False, "country": "",
                      "as_of": pd.Timestamp("2026-12-28")}, index=pd.Index(["JPM", "XOM"], name="symbol"))
    monkeypatch.setattr(screen, "table", lambda: t)
    r = screen.query([], "all", "Finance", "mcap", True, 5)
    assert r["sector"] == "Financial Services" and [x["symbol"] for x in r["rows"]] == ["JPM"]


@pytest.mark.live
def test_live_feeds(monkeypatch):
    monkeypatch.setattr(cache.settings, "offline", False)
    for f in (lambda: feeds.board("WEI"), feeds.treasury, feeds.news, feeds.econ_calendar, feeds.earnings_calendar, lambda: feeds.movers("gainers"),
              lambda: feeds.option_chain("AAPL", None), lambda: feeds.profile("AAPL"), lambda: feeds.financials("JPM", False), lambda: feeds.intraday("AAPL", "5D")):
        r = f()
        assert r["data"] and not r["meta"]["stale"]
        time.sleep(0.2)
