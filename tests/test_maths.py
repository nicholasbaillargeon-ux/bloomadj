import numpy as np
import pytest

from bloomadj import derivs as d
from bloomadj import optimize as o


def cov(n=6, seed=0):
    r = np.random.default_rng(seed).normal(size=(400, n)) @ np.diag(np.linspace(0.005, 0.02, n))
    r[:, 1] += r[:, 0]
    return np.cov(r.T)


def test_bsm_textbook_values():      # Hull, ch.15: S=42 K=40 r=10% vol=20% T=0.5
    assert d.bsm(42, 40, 0.5, 0.1, 0.2)["price"] == pytest.approx(4.76, abs=0.005)
    assert d.bsm(42, 40, 0.5, 0.1, 0.2, call=False)["price"] == pytest.approx(0.81, abs=0.005)


@pytest.mark.parametrize("call", [True, False])
def test_greeks_match_finite_differences(call):
    a = dict(S=100, K=105, T=0.7, r=0.04, sigma=0.3, q=0.02, call=call)
    P = lambda **k: d.bsm(**{**a, **k})["price"]
    g = d.bsm(**a)
    assert g["delta"] == pytest.approx((P(S=100.01) - P(S=99.99)) / 0.02, abs=1e-5)
    assert g["gamma"] == pytest.approx((P(S=100.1) - 2 * P() + P(S=99.9)) / 0.01, abs=1e-5)
    assert g["vega"] == pytest.approx((P(sigma=0.301) - P(sigma=0.299)) / 0.2, abs=1e-5)
    assert g["theta"] == pytest.approx((P(T=0.7 - 1e-4) - P(T=0.7 + 1e-4)) / 2e-4 / 365, abs=1e-5)
    assert g["rho"] == pytest.approx((P(r=0.0401) - P(r=0.0399)) / 0.02, abs=1e-5)


def test_put_call_parity_and_iv_round_trip():
    c, p = d.bsm(100, 90, 1, 0.05, 0.25, 0.01), d.bsm(100, 90, 1, 0.05, 0.25, 0.01, False)
    assert c["price"] - p["price"] == pytest.approx(100 * np.exp(-0.01) - 90 * np.exp(-0.05))
    assert d.implied_vol(c["price"], 100, 90, 1, 0.05, 0.01) == pytest.approx(0.25, abs=1e-6)
    assert d.implied_vol(5.0, 100, 90, 1, 0.05) is None       # below intrinsic: no vol can explain it


def test_binomial_converges_and_american_put_is_worth_more():
    e = d.bsm(100, 100, 1, 0.06, 0.2, call=False)["price"]
    assert d.binomial(100, 100, 1, 0.06, 0.2, call=False, american=False) == pytest.approx(e, abs=0.01)
    assert d.binomial(100, 100, 1, 0.06, 0.2, call=False) > e + 0.3
    assert d.binomial(100, 100, 1, 0.06, 0.2) == pytest.approx(d.bsm(100, 100, 1, 0.06, 0.2)["price"], abs=0.01)


def test_bond_round_trip_and_par():
    assert d.bond(0.05, 10, y=0.05)["price"] == pytest.approx(100)
    b = d.bond(0.04, 10, y=0.055)
    assert d.bond(0.04, 10, price=b["price"])["yield"] == pytest.approx(0.055)
    up, dn = d.bond_price(0.0551, 0.04, 10), d.bond_price(0.0549, 0.04, 10)
    assert b["modified"] == pytest.approx((dn - up) / (2e-4 * b["price"]), rel=1e-5)
    assert b["convexity"] == pytest.approx((up + dn - 2 * b["price"]) / (1e-8 * b["price"]), rel=1e-2)


def test_flat_curve_has_flat_zeros_and_reprices_par():
    z = d.zero_curve([0.1, 1, 5, 30], [5, 5, 5, 5])
    assert all(x["zero"] == pytest.approx(5) and x["fwd"] == pytest.approx(5) for x in z)
    z = d.zero_curve([0.25, 2, 10, 30], [4, 4.2, 4.8, 5.2])
    df = [(1 + x["zero"] / 200) ** (-2 * x["t"]) for x in z[:20]]
    assert 0.048 / 2 * sum(df) + df[-1] == pytest.approx(1, abs=1e-9)


def test_nelson_siegel_recovers_its_own_curve():
    t = np.array([.08, .25, .5, 1, 2, 3, 5, 7, 10, 20, 30])
    f = d.fit_curve(t, d.nelson_siegel(t, 5, -1.5, 2, 1.8))
    assert f["rmse_bp"] < 0.5 and f["curvature"] == pytest.approx(2, abs=0.1)


@pytest.mark.parametrize("m", list(o.METHODS))
def test_weights_are_long_only_and_sum_to_one(m):
    c = cov()
    w = o.METHODS[m][1](c, np.linspace(-1e-4, 5e-4, 6))
    assert w.sum() == pytest.approx(1) and (w >= -1e-9).all()


def test_risk_parity_equalises_and_min_variance_minimises():
    c = cov()
    assert np.allclose(o.risk_contributions(o.risk_parity(c), c), 1 / 6, atol=1e-6)
    mv, rng = o.min_variance(c), np.random.default_rng(2)
    v = mv @ c @ mv
    assert all(v <= (w := rng.dirichlet(np.ones(6))) @ c @ w + 1e-12 for _ in range(500))


def test_max_sharpe_beats_random_portfolios():
    c, mu, rng = cov(), np.array([1, 2, 3, 4, 2, 1]) * 1e-4, np.random.default_rng(3)
    sr = lambda w: w @ mu / np.sqrt(w @ c @ w)
    best = sr(o.max_sharpe(c, mu))
    assert all(best >= sr(rng.dirichlet(np.ones(6))) - 1e-9 for _ in range(500))
