"""Portfolio risk, the market regime gauge, and cross-asset comparisons, all from daily bars."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import optimize as opt
from . import stats as st
from .backtest import bench_returns
from .config import BadInput
from .lake import panel, risk_free

# Dated market shocks, replayed against today's weights. Peak-to-trough windows on SPY (or TLT for 2022).
STRESS = [("COVID crash", "2020-02-19", "2020-03-23"), ("2022 rate shock", "2022-01-03", "2022-10-12"),
          ("Q4 2018 selloff", "2018-09-20", "2018-12-24"), ("Aug 2024 yen unwind", "2024-07-31", "2024-08-05"),
          ("April 2025 tariffs", "2025-02-19", "2025-04-08"), ("2015-16 China scare", "2015-12-01", "2016-02-11")]


def portfolio(weights: dict[str, float], value: float) -> dict:
    """Risk of holding these weights, estimated by applying them to history at a constant mix."""
    syms = list(weights)
    w = pd.Series(weights)
    p = panel(syms)
    R = p.close.pct_change(fill_method=None)
    common = R.dropna()
    if len(common) < 60:
        raise BadInput("these holdings share fewer than 60 trading days of history")
    win = common.iloc[-504:]
    port = win @ w
    cov = opt.shrunk_cov(win.to_numpy())
    var95, es95 = st.var_cvar(port.to_numpy(), 0.95)
    var99, es99 = st.var_cvar(port.to_numpy(), 0.99)
    rc = opt.risk_contributions(w.to_numpy(), cov)
    b = bench_returns(win.index)
    stress = []
    for name, a, z in STRESS:
        c = p.close.loc[a:z]
        if len(c) < 2 or c.index[0] > pd.Timestamp(a) + pd.Timedelta(days=7):
            continue
        have = c.columns[c.iloc[0].notna() & c.iloc[-1].notna()]
        cover = float(w[have].abs().sum() / w.abs().sum())
        if cover < 0.5:
            continue
        loss = float((w[have] * (c[have].iloc[-1] / c[have].iloc[0] - 1)).sum())
        stress.append({"name": name, "from": a, "to": z, "pnl": loss * value, "pct": loss, "covered": cover})
    beta = float(np.cov(port, b)[0, 1] / np.var(b, ddof=1))
    corr = win.corr()
    return {"bars": len(win), "from": win.index[0], "to": win.index[-1], "vol": float(port.std() * np.sqrt(252)), "beta": beta,
            "var95": var95 * value, "es95": es95 * value, "var99": var99 * value, "es99": es99 * value,
            "normal_var99": float(2.3263 * port.std() - port.mean()) * value,
            "contrib": [{"symbol": s, "weight": float(w[s]), "risk": float(r)} for s, r in zip(syms, rc)],
            "diversification": float((w.abs() * win.std()).sum() / port.std()) if port.std() > 0 else None,
            "effective_bets": float(1 / np.sum(np.square(w / w.abs().sum()))), "stress": stress,
            "hist": np.histogram(port, bins=40)[0].tolist(), "edges": np.histogram(port, bins=40)[1].round(5).tolist(),
            "corr": {"symbols": syms, "matrix": corr.round(3).to_numpy().tolist()}}


def correlation(syms: list[str], days: int) -> dict:
    R = panel(syms).close.pct_change(fill_method=None).iloc[-days:]
    R = R.dropna(axis=1, thresh=max(int(len(R) * 0.8), 20))
    if R.shape[1] < 2:
        raise BadInput("need at least two symbols with enough history")
    c = R.corr()
    return {"symbols": list(c.columns), "matrix": c.round(3).to_numpy().tolist(), "days": len(R), "to": R.index[-1]}


def compare(syms: list[str], start: str) -> dict:
    c = panel(syms).close.loc[start:].dropna(how="all")
    c = c.dropna()
    if len(c) < 2:
        raise BadInput("these symbols share no history in that window")
    rf = risk_free(c.index)[0] / 252
    r = c.pct_change(fill_method=None).dropna()
    return {"dates": [d.strftime("%Y-%m-%d") for d in c.index], "series": {s: ((c[s] / c[s].iloc[0] - 1) * 100).round(3).tolist() for s in c},
            "stats": {s: {k: v for k, v in st.summary(r[s], rf).items() if k in ("total_return", "cagr", "vol", "sharpe", "max_dd")} for s in c}}


def optimise(syms: list[str], lookback: int) -> dict:
    """Weights from every allocator on the latest window, beside how each did when refit monthly."""
    from .backtest import simulate
    from .engine import Costs
    from .strategies import REGISTRY, _monthly
    p = panel(syms)
    R = p.close.pct_change(fill_method=None).dropna()
    if len(R) < lookback:
        raise BadInput(f"these symbols share only {len(R)} days; need {lookback}")
    win = R.iloc[-lookback:]
    cov, mu = opt.shrunk_cov(win.to_numpy()), win.mean().to_numpy()
    rf = risk_free(p.index)[0]
    out = []
    for m, (name, fn) in opt.METHODS.items():
        w = fn(cov, mu)
        row = {"id": m, "name": name, "weights": dict(zip(syms, w.tolist())), "vol": float(np.sqrt(w @ cov @ w * 252)), "ret": float(w @ mu * 252),
               "risk": opt.risk_contributions(w, cov).tolist()}
        tg = _monthly(p, lookback, lambda x, f=fn: f(opt.shrunk_cov(x), x.mean(0)))
        res = simulate(REGISTRY["equal"], p, {}, Costs(), rf=rf, targets=tg)
        s = st.summary(res.returns.iloc[1:], res.rf.iloc[1:])
        row["walk"] = {k: s[k] for k in ("cagr", "vol", "sharpe", "max_dd")} | {"from": res.equity.index[0]}
        out.append(row)
    fr = opt.frontier(cov, mu) if len(syms) > 1 else []
    return {"symbols": syms, "lookback": lookback, "to": win.index[-1], "methods": out, "frontier": [{"vol": v * np.sqrt(252), "ret": r * 252} for v, r in fr],
            "assets": [{"symbol": s, "vol": float(np.sqrt(cov[i, i] * 252)), "ret": float(mu[i] * 252)} for i, s in enumerate(syms)]}


def regime() -> dict:
    """Five daily risk-appetite signals, each as its percentile over the past three years."""
    c = panel(["SPY", "IWM", "LQD", "IEF", "EEM", "XLY", "XLP"]).close
    vol = c["SPY"].pct_change(fill_method=None).rolling(21).std() * np.sqrt(252)
    rel = lambda a, b: (c[a] / c[b]).pct_change(63, fill_method=None)
    sig = {"Trend": ("SPY against its 200-day average", c["SPY"] / c["SPY"].rolling(200).mean() - 1, 1),
           "Calm": ("SPY 21-day realised volatility, inverted", vol, -1), "Credit": ("LQD against IEF, 3-month", rel("LQD", "IEF"), 1),
           "Breadth": ("Small caps against SPY, 3-month", rel("IWM", "SPY"), 1), "Cyclicals": ("Discretionary against staples, 3-month", rel("XLY", "XLP"), 1)}
    rows, hist = [], []
    for n, (about, s, sign) in sig.items():
        rank = (s * sign).rolling(756, min_periods=504).rank(pct=True) * 100
        hist.append(rank)
        rows.append({"name": n, "about": about, "value": float(s.iloc[-1]), "score": float(rank.iloc[-1])})
    tot = pd.concat(hist, axis=1).mean(axis=1).dropna()
    sc = float(tot.iloc[-1])
    return {"score": sc, "label": "Risk-on" if sc >= 60 else "Risk-off" if sc <= 40 else "Mixed", "signals": rows, "as_of": tot.index[-1],
            "week_ago": float(tot.iloc[-6]), "history": tot.iloc[-126:].round(1).tolist()}
