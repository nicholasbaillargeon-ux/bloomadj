import numpy as np
import pandas as pd
import pytest

from bloomadj import stats as st
from bloomadj.config import BadInput, norm_symbol
from bloomadj.engine import Costs, run, run_shares
from bloomadj.lake import build_panel, panel
from bloomadj.strategies import REGISTRY, audit_lookahead, first_of_month

ZERO = lambda p: pd.Series(0.0, index=p.index)


@pytest.mark.parametrize("sid", list(REGISTRY))
def test_no_lookahead(sid):
    s = REGISTRY[sid]
    assert audit_lookahead(s, panel(s.symbols), s.resolve(None)) == 0


@pytest.mark.parametrize("sid", list(REGISTRY))
def test_engines_agree(sid):
    s = REGISTRY[sid]
    p = panel(s.symbols)
    tg, rf = s.fn(p, s.resolve(None)), pd.Series(0.04, index=p.index)
    a = run(p.open, p.close, tg, rf, Costs(12)).equity
    b = run_shares(p.open, p.close, tg, rf, Costs(12))
    assert np.abs(a - b).max() < 1e-9


def test_audit_catches_a_cheat():
    """The audit is only worth trusting if it fails a strategy that really does peek."""
    s, p = REGISTRY["sma_cross"], panel(["SPY"])
    cheat = type(s)(**{**s.__dict__, "fn": lambda p, q: (p.close.shift(-1) > p.close).astype(float)})
    assert audit_lookahead(cheat, p, {}) > 0


def test_fill_is_next_open_not_signal_close():
    i = pd.bdate_range("2024-01-01", periods=4)
    o, c = pd.DataFrame({"A": [10., 10, 20, 20]}, index=i), pd.DataFrame({"A": [10., 10, 22, 22]}, index=i)
    tg = pd.DataFrame({"A": [np.nan, 1, np.nan, np.nan]}, index=i)      # decided at bar 1's close of 10
    e = run(o, c, tg, pd.Series(0.0, index=i), Costs(0)).equity
    assert e.iloc[1] == 1 and e.iloc[-1] == pytest.approx(1.1)           # earns 20 -> 22, not 10 -> 22


def test_buy_and_hold_matches_price_ratio():
    p = panel(["SPY"])
    tg = REGISTRY["buy_hold"].fn(p, {})
    e = run(p.open, p.close, tg, ZERO(p), Costs(0)).equity
    assert e.iloc[-1] == pytest.approx(p.close["SPY"].iloc[-1] / p.open["SPY"].iloc[1])


def test_costs_are_charged_on_dollars_traded():
    i = pd.bdate_range("2024-01-01", periods=4)
    flat = pd.DataFrame({"A": [10.] * 4}, index=i)
    tg = pd.DataFrame({"A": [1, 0, np.nan, np.nan]}, index=i, dtype=float)
    e = run(flat, flat, tg, pd.Series(0.0, index=i), Costs(100)).equity
    assert e.iloc[-1] == pytest.approx(0.99 * (1 - 0.01 / 0.99), abs=1e-4)


def test_cash_earns_the_bill_rate_and_wipeout_stays_dead():
    i = pd.bdate_range("2024-01-01", periods=253)
    px = pd.DataFrame({"A": [10.] * 253}, index=i)
    tg = pd.DataFrame({"A": [0.0] + [np.nan] * 252}, index=i)
    assert run(px, px, tg, pd.Series(0.05, index=i)).equity.iloc[-1] == pytest.approx(np.exp(0.05), rel=1e-4)
    crash = px.copy(); crash.iloc[5:] = 40.0
    e = run(crash, crash, pd.DataFrame({"A": [-1.0] + [np.nan] * 252}, index=i), pd.Series(0.0, index=i)).equity
    assert (e.iloc[5:] == 0).all()


def test_weekends_of_crypto_do_not_enter_an_equity_book():
    a = pd.bdate_range("2024-01-01", periods=10)
    b = pd.date_range("2024-01-01", periods=14)
    f = lambda i: pd.DataFrame({k: 1.0 for k in ("open", "high", "low", "close", "raw_close", "volume")}, index=i)
    assert len(build_panel({"SPY": f(a), "BTC-USD": f(b)}).index) == 10


def test_month_rule_is_causal():
    idx = pd.bdate_range("2024-01-01", "2024-06-30")
    full = first_of_month(idx)
    assert all((first_of_month(idx[:n]) == full[:n]).all() for n in range(2, len(idx)))


def test_deflation_gets_harsher_with_more_tries():
    rng = np.random.default_rng(0)
    x = rng.normal(0.0006, 0.01, 2000)
    few, many = list(rng.normal(0, 0.02, 5)), list(rng.normal(0, 0.02, 500))
    assert st.psr(x) > st.dsr(x, few) > st.dsr(x, many)


def test_pbo_separates_noise_from_skill():
    rng = np.random.default_rng(1)
    noise = rng.normal(0, 0.01, (2000, 20))
    skilled = noise.copy(); skilled[:, 3] += 0.003
    assert st.pbo(skilled) < 0.02
    avg = np.mean([st.pbo(np.random.default_rng(k).normal(0, 0.01, (1000, 12))) for k in range(12)])
    assert 0.35 < avg < 0.65


def test_summary_on_known_series():
    r = pd.Series([0.01, -0.02, 0.03] * 40, index=pd.bdate_range("2024-01-01", periods=120))
    z = st.summary(r)
    assert z["total_return"] == pytest.approx((1.01 * 0.98 * 1.03) ** 40 - 1)
    assert z["max_dd"] == pytest.approx(-0.02)
    assert z["var95"] == pytest.approx(0.02)


@pytest.mark.parametrize("bad", ["", "../../etc", "A/B", "-X", ".", "A B", "TOOLONGSYMBOLNAME", "<b>"])
def test_symbols_cannot_escape(bad):
    with pytest.raises(BadInput):
        norm_symbol(bad)


def test_share_class_spelling():
    assert norm_symbol("brk.b") == "BRK-B" and norm_symbol("000001.SS") == "000001.SS"
