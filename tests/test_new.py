import asyncio
import json
import time
from datetime import date

import pytest

from bloomadj import alerts, ask, cache, client as py, derivs, feeds, filings, llm, store
from bloomadj.config import BadInput
from bloomadj.stream import Hub


# ---------------------------------------------------------------- Fed path

def test_fed_path_recovers_known_odds():
    # Rate 4.00 until a meeting on the 10th of a 30-day month, then a sure 25 bp hike
    june = (10 * 4.00 + 20 * 4.25) / 30
    r = derivs.fed_path({(2027, 6): june, (2027, 7): 4.25}, [date(2027, 6, 10)], 4.00, 3.75, 4.00)["meetings"][0]
    assert r["hike"] == pytest.approx(1) and r["implied"] == pytest.approx(4.25) and r["how"] == "next month's contract"
    r = derivs.fed_path({(2027, 6): (10 * 4.00 + 20 * 3.85) / 30}, [date(2027, 6, 10)], 4.00, 3.75, 4.00)["meetings"][0]
    assert r["cut"] == pytest.approx(0.6) and r["hold"] == pytest.approx(0.4) and r["move_bp"] == pytest.approx(-15)


def test_fed_path_back_to_back_meetings():
    # 4.00, then 4.25 from Oct 28, then 4.50 from Nov 18
    avg = {(2027, 10): (27 * 4.00 + 4 * 4.25) / 31, (2027, 11): (17 * 4.25 + 13 * 4.50) / 30, (2027, 12): 4.50}
    d = derivs.fed_path(avg, [date(2027, 10, 27), date(2027, 11, 17)], 4.00, 3.75, 4.00)["meetings"]
    assert [m["implied"] for m in d] == [pytest.approx(4.25), pytest.approx(4.50)] and d[0]["how"] == "the next two contracts"


def test_fed_path_distribution_is_a_distribution():
    avg = {(2027, m): 4.0 + 0.05 * m for m in range(1, 9)}
    d = derivs.fed_path(avg, [date(2027, 1, 27), date(2027, 3, 17), date(2027, 4, 28), date(2027, 6, 9)], 4.0, 3.75, 4.0)
    for m in d["meetings"]:
        assert m["hike"] + m["hold"] + m["cut"] == pytest.approx(1)
        assert sum(r["p"] for r in m["ranges"]) == pytest.approx(1, abs=0.02)


def test_fomc_parser_takes_the_decision_day():
    row = lambda m, d: f'<div class="fomc-meeting__month col"><strong>{m}</strong></div><div class="fomc-meeting__date col">{d}</div>'
    t = "<h4>2027 FOMC Meetings</h4>" + row("January", "26-27") + row("March", "16-17*") + row("Apr/May", "30-1") + row("August", "22 (notation vote)")
    assert feeds.parse_fomc(t) == [date(2027, 1, 27), date(2027, 3, 17), date(2027, 5, 1)]


def test_peers_blank_ratios_that_mix_currencies(monkeypatch):
    base = {"enterpriseToEbitda": 10.0, "priceToBook": 2.0, "priceToSalesTrailing12Months": 3.0, "trailingPE": 20.0}
    cur = {"AAA": ("USD", "USD"), "BBB": ("USD", "TWD"), "CCC": ("USD", None)}
    monkeypatch.setattr(feeds, "profile", lambda s: {"data": {**base, "currency": cur[s][0], "financialCurrency": cur[s][1]}, "meta": {"as_of": 1}})
    d = feeds.peers("AAA", ["BBB", "CCC"])["data"]
    assert [r["ev_ebitda"] for r in d["rows"]] == [10.0, None, None] and d["mixed"] == ["BBB"] and d["rows"][1]["pe"] == 20.0


# ---------------------------------------------------------------- ASK

def test_audit_flags_invented_figures_only():
    src = {1: {"pct": -3.561, "last": 119.22, "mcap": 2.9652e12}, 2: {"om": 0.4131}}
    ok = ask.audit("NVDA fell 3.56% to $119.22 [1], worth $2.97T [1]. Its operating margin is 41.3% [2].", src)
    assert ok["figures"] == 4 and not ok["unchecked"] and not ok["bad_cites"]
    bad = ask.audit("NVDA fell 3.9% [1] and margin is 41.3% [1]. See [7].", src)
    assert bad["unchecked"] == ["3.9%", "41.3%"] and bad["bad_cites"] == [7]      # the margin is real, but not in the source it cites
    assert ask.audit("On Dec 15, 2026 the S&P 500 and the 10-year moved after the 50-day average broke.", src)["figures"] == 0


def test_audit_false_alarms():
    q = {1: [{"hits": 61}, '{"rules": "mcap>10000000000,rsi<30"}'], 2: [{"title": "Orders top $300 billion"}, ""]}
    assert not ask.audit("With RSI below 30, 61 stocks qualified above $10B [1].", q)["unchecked"]
    assert not ask.audit("Orders passed $300 billion [2]. The 2s10s spread is the subject [2].", q)["unchecked"]
    md = {1: "Revenue was $115.8 billion. Total net sales 478,834 and cash 136,912 (in millions)."}
    text = "Revenue $115.8 billion [1], sales $478,834 million [1], cash $136.9 billion [1], but margin $99.1 billion [1]."
    assert ask.audit(text, md, True)["unchecked"] == ["$99.1 billion"]
    assert ask.audit("Revenue was $115.8 million [1].", {1: {"rev": 115.8}})["unchecked"]      # outside filings the unit has to be right


def test_half_applied_split_is_rescaled_only_where_yahoo_disagrees():
    import pandas as pd
    from bloomadj import lake, repair
    ix = pd.bdate_range("2026-09-01", periods=30)
    px = pd.Series([80.0] * 15 + [10.0] * 10 + [5.0] * 5, ix)                # an 8-for-1 seam, then a real 50% crash
    raw = pd.DataFrame({**{c: px for c in ("open", "high", "low", "close", "adj_close")}, "volume": [1e6] * 15 + [8e6] * 15})
    yahoo = pd.Series([10.0] * 25 + [5.0] * 5, ix)
    j = repair.jumps(raw)
    fix = repair.judge(j, yahoo)
    assert len(j) == 2 and [f[0] for f in fix] == [f"{ix[15]:%Y-%m-%d}"]
    d = lake.adjust(raw, fix)
    assert d["close"].tolist() == pytest.approx(yahoo.tolist()) and d["volume"].iloc[0] == pytest.approx(8e6)
    good = raw.assign(**{c: yahoo for c in ("open", "high", "low", "close", "adj_close")})
    assert lake.adjust(good, fix)["close"].tolist() == yahoo.tolist()         # the lake was refreshed since: nothing to undo
    assert repair.judge(j, yahoo.iloc[:0]) == []
    lag = repair.judge(j, px, pd.Series([8.0], [ix[14]]))                    # Yahoo lists the split but has not restated its prices
    assert [f[0] for f in lag] == [f"{ix[15]:%Y-%m-%d}"] and lag[0][2] == pytest.approx(1 / 8)


def test_calculate_is_arithmetic_and_nothing_else():
    assert ask.t_calculate("(46.2 - 31.5) * 2")[0]["result"] == pytest.approx(29.4)
    for x in ("__import__('os')", "2**99999", "1/0", "a+1", "(" * 400):
        with pytest.raises(BadInput):
            ask.t_calculate(x)


def _fake_model(monkeypatch, replies):
    seen = []

    def chat(msgs, tools=None, max_tokens=0):
        seen.append((list(msgs), tools))
        return {"model": "fake", **replies[min(len(seen), len(replies)) - 1]}
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(llm, "ready", lambda: True)
    return seen


def _tool(i, name, **a):
    return {"id": i, "function": {"name": name, "arguments": json.dumps(a)}}


def test_ask_runs_tools_and_links_the_answer_to_panels(client, monkeypatch):
    last = client.get("/api/quotes?symbols=AAPL").json()["data"]["AAPL"]["last"]
    seen = _fake_model(monkeypatch, [{"tool_calls": [_tool("a", "quotes", symbols=["AAPL"]), _tool("b", "company_news", symbol="AAPL"), _tool("c", "nope")]},
                                     {"content": f"**AAPL** last traded at {last:.2f} [1], not 9999.5 [1]."}])
    L = [json.loads(x) for x in client.post("/api/ask", json={"question": "where is AAPL?"}).text.splitlines()]
    assert [x["step"] for x in L[:-1]] == ["quotes", "company_news", "nope"]
    a = L[-1]
    assert a["sources"] == [{"n": 1, "tool": "quotes", "cmd": "AAPL DES", "detail": ""}] and a["audit"]["unchecked"] == ["9999.5"] and "**" not in a["answer"]
    tools = [m for m in seen[1][0] if m["role"] == "tool"]
    assert len(tools) == 3 and "error" in json.loads(tools[1]["content"]) and "error" in json.loads(tools[2]["content"])      # a dead feed is told to the model, not hidden


def test_ask_stops_a_model_that_never_stops_calling(client, monkeypatch):
    seen = _fake_model(monkeypatch, [{"tool_calls": [_tool(str(i), "calculate", expression="1+1") for i in range(5)], "content": "done"}])
    L = [json.loads(x) for x in client.post("/api/ask", json={"question": "loop please"}).text.splitlines()]
    assert "answer" in L[-1] and len(L) - 1 <= ask.CALLS and seen[-1][1] is None


def test_ask_without_a_key_explains_itself(client):
    r = client.post("/api/ask", json={"question": "why is NVDA down"})
    assert r.status_code == 400 and "BA_LLM_API_KEY" in r.json()["error"]


def test_portfolio_is_not_a_tool():
    """Questions go to an outside model; holdings must not."""
    assert not any("port" in n or "position" in d for n, (_, d, _, _) in ask.TOOLS.items())


# ---------------------------------------------------------------- alerts

Q = lambda last, pct=0.0, t=None: {"last": last, "pct": pct, "time": t or time.time()}
A = lambda **k: {"kind": "price", "symbol": "SPY", "op": ">", "value": 100, "rules": "", "state": "{}", **k}


def _run(a, quotes):
    out = []
    for q in quotes:
        st, msg = alerts.judge(a, q, None, None)
        a = {**a, "state": json.dumps(st)}
        out.append(bool(msg))
    return out


def test_price_alert_fires_once_per_crossing():
    assert _run(A(), [Q(99), Q(101), Q(102), Q(98), Q(101)]) == [False, True, False, False, True]
    assert _run(A(), [Q(105), Q(106), Q(99), Q(101)]) == [False, False, False, True]        # already true when created: wait for a real crossing
    assert _run(A(), [Q(99), None, Q(101)]) == [False, False, True]                         # a missing quote neither fires nor disarms


def test_move_alert_fires_once_a_day_and_not_on_yesterdays_move():
    a = A(kind="move", op="", value=5)
    assert _run(a, [Q(10, -6), Q(10, -7), Q(10, 6)]) == [True, False, False]
    assert _run(a, [Q(10, -6, time.time() - 3 * 86400)]) == [False]


def test_screen_alert_names_only_newcomers():
    a = A(kind="screen", symbol=None, rules="rsi<30")
    st, m = alerts.judge(a, None, ["X", "Y"], "d1")
    assert m is None
    a["state"] = json.dumps(st)
    assert alerts.judge(a, None, ["X", "Z"], "d1")[1] is None
    assert "1 new: Z" in alerts.judge(a, None, ["X", "Z"], "d2")[1][1]


def test_stale_quotes_never_fire(client):
    i = client.post("/api/alerts", json={"kind": "price", "symbol": "spy", "op": ">", "value": 0.01}).json()["id"]
    with store.db() as c:
        c.execute("UPDATE alerts SET state='{\"armed\": true}' WHERE id=?", (i,))
    assert alerts.check() == 0                  # offline, so every quote is last close
    client.delete(f"/api/alerts/{i}")
    assert client.get("/api/alerts").json()["data"]["alerts"] == []


@pytest.mark.parametrize("b", [{"kind": "price", "symbol": "SPY", "op": ">"}, {"kind": "rsi", "symbol": "SPY", "op": "<", "value": 130}, {"kind": "price", "symbol": "NOPE1", "op": ">", "value": 1},
                               {"kind": "screen", "rules": ""}, {"kind": "x"}, {"kind": "price", "symbol": "SPY", "op": "=", "value": 1}])
def test_bad_alerts_refused(client, b):
    assert client.post("/api/alerts", json=b).status_code == 400


# ---------------------------------------------------------------- filings

def test_risk_factor_section_skips_the_contents_page():
    P = "This is a risk paragraph long enough to count as a real one because it has many words in it, number "
    html = "<ix:header><p>" + P + "hidden</p></ix:header><p>Item 1A.</p><p>Risk Factors</p><p>Item 1B.</p><p>Staff</p><div><b>Item 1A.</b> Risk&#160;Factors</div>" \
        + "".join(f"<p>{P}{w}</p>" for w in ("one", "two")) + "<p>Item 1B. Unresolved</p><p>" + P + "after</p>"
    assert [x[-3:] for x in filings.risk_factors(filings.blocks(html))] == ["one", "two"]


def test_compare_finds_new_dropped_and_reworded():
    a = "our supply chain depends on foundries located in taiwan which face earthquake and political exposure"
    b = "we may fail to attract engineers and that would slow product development across every segment"
    d = filings.compare([a + " and tariffs", "cyber attacks could disrupt operations and expose customer records to criminals"], [a, b])
    assert d["removed"] == [b] and len(d["added"]) == 1 and d["reworded"][0]["old"] == a


def test_filing_documents_only_from_known_hosts():
    for u in ("http://x.sec.gov/a", "https://evil.example/a", "https://sec.gov.evil.example/", "file:///etc/passwd", None):
        with pytest.raises(BadInput):
            filings._document(u)


# ---------------------------------------------------------------- stream

def test_hub_sends_changes_only_and_only_what_was_asked():
    async def go():
        h = Hub()
        h.wake = asyncio.Event()
        a, b = h.join("a", ["X", "Y"]), h.join("b", ["Y"])
        r = lambda x, y: {"data": {"X": {"last": x, "name": "n"}, "Y": {"last": y}}, "meta": {}}
        h.fan_out(r(1, 2))
        h.fan_out(r(1, 3))
        assert a["q"].get_nowait()["q"] == {"X": {"last": 1}, "Y": {"last": 2}} and a["q"].get_nowait()["q"] == {"Y": {"last": 3}}
        assert b["q"].get_nowait()["q"] == {"Y": {"last": 2}}
        assert h.watch("b", ["X"]) and not h.watch("zz", ["X"])
        for i in range(80):
            h.fan_out(r(i, i))              # nobody reading: bounded, no exception
        assert a["q"].qsize() <= 50
    asyncio.run(go())


def test_fresh_stream_quotes_are_reused(monkeypatch):
    monkeypatch.setitem(feeds.LATEST, "SPY", (time.time(), {"symbol": "SPY", "last": 123.0}))
    r = feeds.quotes(["SPY"])
    assert r["data"]["SPY"]["last"] == 123.0 and not r["meta"]["stale"]
    monkeypatch.setitem(feeds.LATEST, "SPY", (time.time() - 60, {"symbol": "SPY", "last": 123.0}))
    assert feeds.quotes(["SPY"])["meta"]["stale"]


# ---------------------------------------------------------------- layouts, python client, demo

def test_layouts_round_trip(client):
    b = {"count": 2, "cmds": ["HOME", "SPY GP"], "links": ["", "A"]}
    assert client.put("/api/layouts/My%20desk", json=b).status_code == 200
    d = client.get("/api/layouts").json()["data"]
    assert d[0]["name"] == "My desk" and d[0]["links"] == ["", "A"] and any(x["name"] == "Morning" and x["count"] == 6 for x in d)
    assert client.put("/api/layouts/bad", json={**b, "count": 3}).status_code == 400 and client.put("/api/layouts/%3Cb%3E", json=b).status_code == 400
    client.delete("/api/layouts/my desk")
    assert not client.get("/api/layouts").json()["data"][0]["mine"]


def test_python_client(client, monkeypatch):
    import httpx
    monkeypatch.setattr(httpx, "request", lambda m, u, json=None, **k: client.request(m, u.replace("http://t", ""), json=json))
    py.connect("http://t")
    g = py.get("AAPL GP 3Y")
    assert g.index.is_monotonic_increasing and {"close", "sma50", "rsi"} <= set(g.columns) and g.attrs["meta"]["source"] == "lake"
    assert py.get("SPY")["last"] > 0 and py.get("CORR SPY TLT").shape == (2, 2)
    assert py.get("BT SMA_CROSS QQQ", start="2022-01-01")["curve"].shape[1] == 3
    with pytest.raises(py.TerminalError):
        py.get("AAPL FA")
    with pytest.raises(ValueError):
        py.get("GP")


def test_demo_ignores_private_settings(monkeypatch):
    from bloomadj.config import Settings
    s = Settings(demo=True, llm_key="k", llm_base="b", llm_models=("m",), ntfy_topic="t", algo_url="u")
    assert not (s.llm_key or s.llm_base or s.llm_models or s.ntfy_topic or s.algo_url)


def test_demo_is_read_only_and_never_calls_out(client, monkeypatch):
    monkeypatch.setattr(cache.settings, "demo", True)
    monkeypatch.setattr(feeds, "_get", lambda *a, **k: pytest.fail("the demo reached for the network"))
    assert client.put("/api/watch/SPY").status_code == 403 and client.post("/api/portfolio", json={"symbol": "SPY", "qty": 1}).status_code == 403
    assert client.post("/api/alerts/test").status_code == 403 and client.post("/api/ask", json={"question": "hi there"}).status_code == 403
    assert "switched off" in client.get("/api/wirp").json()["error"] and client.post("/api/bond", json={"coupon": 5, "years": 10, "yld": 5}).status_code == 200
    n = len(store.trial_sharpes())
    assert client.post("/api/backtest", json={"strategy": "donchian", "start": "2023-01-01"}).status_code == 200 and len(store.trial_sharpes()) == n


def test_rate_limit_is_not_reported_as_missing_data(monkeypatch):
    from yfinance.data import YfData
    monkeypatch.setattr(YfData(), "_crumb", "Too Many Requests\r\n")
    assert "limiting" in str(feeds._nothing("no listed options for TSLA")) and not isinstance(feeds._nothing("x"), BadInput)
    monkeypatch.setattr(YfData(), "_crumb", "abc")
    assert isinstance(feeds._nothing("x"), BadInput)


# ---------------------------------------------------------------- the public copy

@pytest.fixture
def public_copy(monkeypatch, tmp_path):
    """The app as strangers see it, plus a factory for browsers."""
    from fastapi.testclient import TestClient
    from bloomadj import public
    from bloomadj.app import app
    monkeypatch.setattr(cache.settings, "public", True)
    monkeypatch.setattr(cache.settings, "data_dir", tmp_path)
    monkeypatch.setattr(public, "_hits", public.defaultdict(public.deque))

    def browser(ip="1.1.1.1", cookie=True):
        c = TestClient(app, headers={"cf-connecting-ip": ip})
        if cookie:
            assert "data-public" in c.get("/").text
        return c
    return browser


def test_public_settings_drop_the_owners_accounts():
    from bloomadj.config import Settings
    s = Settings(public=True, llm_key="k", ntfy_topic="t", algo_url="u")
    assert s.llm_key and not (s.ntfy_topic or s.algo_url)


def test_public_visitors_have_their_own_workspace(public_copy, tmp_path, monkeypatch):
    monkeypatch.setattr(feeds, "quotes", lambda s: {"data": {x: {"symbol": x, "last": 1.0, "name": x} for x in s}, "meta": {"stale": False}})
    a, b, nobody = public_copy(), public_copy(), public_copy(cookie=False)
    seen = lambda c: [r["symbol"] for r in c.get("/api/watch").json()["data"]]
    assert seen(a) == store.DEFAULT_WATCH and not (tmp_path / "visitors").exists()          # looking leaves nothing behind
    assert a.put("/api/watch/IWM").status_code == 200 and a.delete("/api/watch/TSLA").status_code == 200
    assert "IWM" in seen(a) and "TSLA" not in seen(a) and seen(b) == store.DEFAULT_WATCH == seen(nobody)
    assert b.delete("/api/watch/SPY").status_code == 200 and "SPY" not in seen(b) and len(seen(b)) == len(store.DEFAULT_WATCH) - 1
    assert a.post("/api/portfolio", json={"symbol": "SPY", "qty": 3, "cost": 1}).status_code == 200
    assert not a.get("/api/portfolio").json()["data"]["sample"] and b.get("/api/portfolio").json()["data"]["sample"]
    assert a.post("/api/alerts", json={"kind": "price", "symbol": "SPY", "op": ">", "value": 1}).status_code == 200
    assert len(a.get("/api/alerts").json()["data"]["alerts"]) == 1 and not b.get("/api/alerts").json()["data"]["alerts"]
    assert a.put("/api/layouts/Mine", json={"count": 1, "cmds": ["HOME"]}).status_code == 200
    assert a.get("/api/layouts").json()["data"][0]["mine"] and not b.get("/api/layouts").json()["data"][0]["mine"]
    assert nobody.put("/api/watch/IWM").status_code == 400
    nobody.cookies.set("ba_visitor", "../../terminal")                                     # a made-up id cannot name a file
    assert nobody.put("/api/watch/IWM").status_code == 400
    assert len(list((tmp_path / "visitors").iterdir())) == 2 and not (tmp_path / "terminal.sqlite3").exists()


def test_public_limits(public_copy, monkeypatch):
    from bloomadj import ask, llm, public
    monkeypatch.setattr(llm, "ready", lambda: True)
    monkeypatch.setattr(ask, "answer", lambda q, h: iter([{"answer": "ok"}]))
    monkeypatch.setattr(cache.settings, "model_per_day", 12)
    go = lambda c: c.post("/api/ask", json={"question": "hi there"}).status_code
    a, b = public_copy("1.1.1.1"), public_copy("2.2.2.2")
    assert [go(a) for _ in range(11)] == [200] * 10 + [429]
    assert [go(b) for _ in range(3)] == [200, 200, 429]                                    # the shared daily ceiling
    monkeypatch.setitem(public.LIMITS, "api", (3, 60))
    c = public_copy("3.3.3.3")
    assert [c.get("/api/strategies").status_code for _ in range(4)] == [200] * 3 + [429] and b.get("/api/strategies").status_code == 429


def test_public_alerts_reach_only_their_visitor():
    import asyncio
    from bloomadj import public
    from bloomadj.stream import Hub

    async def go():
        hub = Hub()
        hub.loop, hub.wake = asyncio.get_running_loop(), asyncio.Event()
        x, y = hub.join("x" * 8, ["SPY"], "a" * 32), hub.join("y" * 8, ["SPY"], "b" * 32)
        t = public.visitor.set("a" * 32)
        hub.announce({"alert": 1})
        public.visitor.reset(t)
        await asyncio.sleep(0.01)
        assert x["q"].qsize() == 1 and y["q"].qsize() == 0 and hub.visitors() == {"a" * 32, "b" * 32}
    asyncio.run(go())


def test_publish_ships_no_private_rows(tmp_path, monkeypatch):
    from bloomadj import live, publish
    store.watch_add("XOM")
    store.position_set("JPM", 12345, 6789)
    assert "live.json" in publish.publish(tmp_path)
    assert {f.name for f in tmp_path.iterdir()} <= {"live.json", "suite.json", "screen.parquet", "repairs.json"}
    assert all(set(r) == {"id", "strategy", "bar", "at", "on_time", "config", "weights", "code", "prev", "hash"} for r in json.loads((tmp_path / "live.json").read_text()))
    mine = live.rows()
    monkeypatch.setattr(cache.settings, "public", True)
    monkeypatch.setattr(cache.settings, "shared_dir", tmp_path)
    assert live.rows() == mine
    store_rows = (tmp_path / "live.json").read_text()
    assert "12345" not in store_rows


@pytest.mark.live
def test_new_live_feeds(monkeypatch):
    monkeypatch.setattr(cache.settings, "offline", False)
    assert feeds.fed_path()["data"]["meetings"]
    assert len(feeds.peers("MSFT", ["GOOGL", "ORCL"])["data"]["rows"]) == 3
    assert {"dividend", "earnings"} <= {e["kind"] for e in feeds.events("AAPL")["data"]}
    f = next(x for x in feeds.filings("AAPL")["data"] if x["type"] == "10-K")
    assert filings.changes("AAPL", f["id"])["data"]["diff"]["paragraphs"] > 20
