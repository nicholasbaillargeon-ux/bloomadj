"""One call that takes a request to a full report: validation, simulation, statistics, deflation."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import stats as st
from .config import BadInput, norm_symbols
from .engine import Costs, Result, run
from .lake import Panel, panel, risk_free
from .strategies import REGISTRY, Strategy

BENCH = "SPY"


def get_strategy(sid: str) -> Strategy:
    if sid not in REGISTRY:
        raise BadInput(f"unknown strategy '{sid[:30]}'")
    return REGISTRY[sid]


def simulate(s: Strategy, p: Panel, q: dict, costs: Costs, start=None, end=None,
             rf: pd.Series | None = None, targets: pd.DataFrame | None = None) -> Result:
    """Signals see the full history before `start` (that is warm-up, not look-ahead); P&L does not.

    The book opens in whatever the strategy would already be holding on `start`.
    """
    tg = targets if targets is not None else s.fn(p, q)
    idx = p.index
    a = idx.searchsorted(pd.Timestamp(start)) if start else 0
    b = idx.searchsorted(pd.Timestamp(end), side="right") if end else len(idx)
    live = np.flatnonzero(~tg.isna().all(axis=1).to_numpy())
    live = live[live < b - 1]
    if len(live) == 0:
        raise BadInput("the strategy never traded in this window; it may need a longer history")
    a = max(a, live[0])
    if b - a < 60:
        raise BadInput("fewer than 60 trading days to test; widen the dates")
    sub = tg.iloc[a:b].copy()
    if sub.iloc[0].isna().all():
        sub.iloc[0] = tg.iloc[live[live <= a][-1]]
    rf = rf if rf is not None else risk_free(idx)[0]
    return run(p.open.iloc[a:b], p.close.iloc[a:b], sub, rf.iloc[a:b], costs)


def bench_returns(index: pd.DatetimeIndex) -> pd.Series:
    """SPY total return, bought at the first open like the strategy is, at no cost."""
    p = panel([BENCH])
    c, o = p.close[BENCH].reindex(index).ffill(), p.open[BENCH].reindex(index)
    r = c.pct_change(fill_method=None).fillna(0.0)
    if len(r) > 1:
        r.iloc[1] = c.iloc[1] / o.iloc[1] - 1
    return r


def report(sid: str, symbols=None, params=None, start=None, end=None, cost_bps: float = 5.0) -> dict:
    s = get_strategy(sid)
    syms = norm_symbols(symbols) if symbols else s.symbols
    if len(syms) < s.min_symbols:
        raise BadInput(f"{s.name} needs at least {s.min_symbols} symbols")
    if not 0 <= cost_bps <= 500:
        raise BadInput("cost must be between 0 and 500 bps")
    q = s.resolve(params)
    for d in (start, end):
        if d:
            try:
                pd.Timestamp(d)
            except ValueError:
                raise BadInput(f"'{d[:20]}' is not a date") from None
    p = panel(syms)
    rf, rf_src = risk_free(p.index)
    res = simulate(s, p, q, Costs(trade_bps=cost_bps), start, end, rf)
    r = res.returns.iloc[1:]
    b = bench_returns(res.equity.index).iloc[1:]
    ex = (r - res.rf.iloc[1:]).to_numpy()
    eq, beq = res.equity, (1 + bench_returns(res.equity.index)).cumprod()
    notes = []
    if any(not x.startswith("^") for x in syms) and not set(syms) <= set(s.symbols):
        notes.append("Symbols you pick today are ones you know survived. That flatters any backtest on single stocks.")
    if rf_src.startswith("zero"):
        notes.append("The T-bill series was unavailable, so cash earned nothing and Sharpe is not net of it.")
    if start and eq.index[0] > pd.Timestamp(start) + pd.Timedelta(days=10):
        notes.append(f"Starts {eq.index[0]:%Y-%m-%d}: the first day this strategy had enough history to trade.")
    last = res.weights.iloc[-1]
    sd = np.std(ex, ddof=1)
    return {
        "strategy": {"id": s.id, "name": s.name, "family": s.family, "blurb": s.blurb},
        "symbols": syms, "params": q, "cost_bps": cost_bps, "rf_source": rf_src,
        "start": eq.index[0], "end": eq.index[-1],
        "dates": [d.strftime("%Y-%m-%d") for d in eq.index],
        "equity": eq.round(5).tolist(), "bench": beq.round(5).tolist(),
        "drawdown": st.drawdown(eq).round(5).tolist(),
        "stats": st.summary(r, res.rf.iloc[1:], b) | st.trading(res),
        "bench_stats": st.summary(b, res.rf.iloc[1:]),
        "monthly": st.monthly_table(r), "drawdowns": st.top_drawdowns(eq),
        "fills": [{**f, "date": f["date"].strftime("%Y-%m-%d")} for f in res.fills[-250:]][::-1],
        "holdings": [{"symbol": k, "weight": float(v)} for k, v in
                     last[last.abs() > 1e-4].sort_values(ascending=False).items()],
        "notes": notes, "sharpe_daily": float(ex.mean() / sd) if sd > 1e-12 else 0.0, "_excess": ex,
    }
