"""The forward-test ledger: on-time only, append-only, and tradeable only at the next open."""
import json

import numpy as np
import pandas as pd
import pytest

from bloomadj import lake, live, sessions, store
from bloomadj.strategies import REGISTRY

ONLY = ["sma_cross", "xs_momentum"]


@pytest.fixture
def ledger(monkeypatch):
    with store.db() as c:
        c.execute("DELETE FROM live")
    full = lake.load
    state = {"end": pd.Timestamp("2026-12-08")}
    cut = lambda s: full(s).loc[:state["end"]]
    monkeypatch.setattr(live, "load", cut)
    monkeypatch.setattr(live, "panel", lambda syms: lake.build_panel({s: cut(s) for s in syms}))

    def step(day, late=False):
        state["end"] = pd.Timestamp(day)
        live.record(sessions.open_after(day) + (60 if late else -3600), ONLY)
    yield step
    with store.db() as c:
        c.execute("DELETE FROM live")


def test_sessions_know_holidays_and_weekends():
    assert sessions.next_session("2026-12-24") == pd.Timestamp("2026-12-28")     # Christmas is a Friday in 2026
    assert sessions.next_session("2026-11-25") == pd.Timestamp("2026-11-27")
    assert pd.Timestamp(sessions.open_after("2026-12-11"), unit="s") == pd.Timestamp("2026-12-14 14:30")
    at = lambda t: pd.Timestamp(sessions.upcoming_open(pd.Timestamp(t, tz="America/New_York").timestamp()), unit="s", tz="UTC").tz_convert("America/New_York").strftime("%a %d %H:%M")
    assert [at("2026-12-15 08:00"), at("2026-12-15 18:00"), at("2026-12-18 18:00")] == ["Tue 15 09:30", "Wed 16 09:30", "Mon 21 09:30"]


def test_nothing_is_recorded_after_the_bell(ledger):
    ledger("2026-12-08", late=True)
    assert live.rows() == []                                                    # no late start
    ledger("2026-12-09")
    ledger("2026-12-10", late=True)
    r = [x for x in live.rows() if x["bar"] == "2026-12-10"]
    assert r and all(not x["on_time"] and x["weights"] is None for x in r)
    ledger("2026-12-11")
    after = [x for x in live.rows() if x["bar"] == "2026-12-11"]
    assert all(x["weights"] is not None for x in after)                         # catches up on what it should hold after a gap


def test_first_day_earns_nothing_and_the_fill_is_the_next_open(ledger):
    ledger("2026-12-09")
    t = live.track()["strategies"][0]
    assert t["days"] == 0 and t["equity"] == [1.0] and t["ret"] is None
    ledger("2026-12-10")
    for x in live.track()["strategies"]:
        w = json.loads(next(r for r in live.rows() if r["strategy"] == x["id"])["weights"])
        bars = {s: lake.load(s).loc["2026-12-10"] for s in w}
        want = 1 - 5e-4 * sum(abs(v) for v in w.values())
        want *= 1 + sum(v / 1 * (bars[s]["close"] / bars[s]["open"] - 1) for s, v in w.items())
        assert x["days"] == 1 and x["equity"][1] == pytest.approx(want, abs=3e-4)


def test_recording_twice_changes_nothing_and_tampering_shows(ledger):
    ledger("2026-12-09")
    ledger("2026-12-10")
    a = live.rows()
    ledger("2026-12-10")
    assert live.rows() == a and live.chain_ok(a) and len(a) == 4
    b = [dict(r) for r in a]
    b[1]["weights"] = '{"SPY": 1.0}'
    assert not live.chain_ok(b) and not live.chain_ok(a[1:]) and not live.chain_ok(a[:1] + a[2:])


def test_waits_while_prices_are_still_downloading(ledger, monkeypatch):
    real = live.load
    monkeypatch.setattr(live, "load", lambda s: real(s).iloc[:-1] if s == "GLD" else real(s))
    ledger("2026-12-09")
    assert {r["strategy"] for r in live.rows()} == {"sma_cross"}                # the one that does not need GLD


def test_live_signal_equals_the_backtest_signal(ledger):
    """The forward test must run the rule that was backtested, not a cousin of it."""
    ledger("2026-12-09")
    s = REGISTRY["xs_momentum"]
    tg = s.fn(lake.build_panel({x: lake.load(x).loc[:"2026-12-09"] for x in s.symbols}), s.resolve(None))
    last = tg.iloc[np.flatnonzero(~tg.isna().all(axis=1))[-1]]
    got = json.loads(next(r for r in live.rows() if r["strategy"] == "xs_momentum")["weights"])
    assert got == {k: pytest.approx(v) for k, v in last.items() if v > 0}


def test_endpoint(client, ledger):
    assert client.get("/api/live").json()["data"]["strategies"] == []
    ledger("2026-12-09")
    assert client.get("/api/live").json()["data"]["chain_ok"]
