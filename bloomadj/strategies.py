"""Strategy library. Each strategy maps a price panel to target weights.

Returned frame: dates x symbols, decided at that day's close. A NaN row means "no order today".
Every function may read only rows up to the one it writes; `audit_lookahead` enforces that by
re-running on truncated history and comparing.

Calendar rules use the *first* trading day of a month or week. "Last day of the month" cannot be
known from past bars alone (an exchange holiday decides it), so it would be a small look-ahead.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
from typing import Callable

import numpy as np
import pandas as pd

from . import indicators as ta
from . import optimize as opt
from .config import BadInput
from .lake import Panel


@dataclass
class Param:
    name: str
    default: float
    lo: float
    hi: float
    label: str
    grid: list = field(default_factory=list)   # values the suite's parameter search tries
    integer: bool = True


@dataclass
class Strategy:
    id: str
    name: str
    family: str
    blurb: str
    fn: Callable[[Panel, dict], pd.DataFrame]
    params: list[Param]
    symbols: list[str]           # default universe
    source: str
    min_symbols: int = 1
    check: Callable[[dict], str | None] = lambda p: None

    def resolve(self, given: dict | None) -> dict:
        given = given or {}
        known = {p.name: p for p in self.params}
        extra = set(given) - set(known)
        if extra:
            raise BadInput(f"{self.id} has no parameter {', '.join(sorted(extra))}")
        out = {}
        for name, p in known.items():
            try:
                v = float(given.get(name, p.default))
            except (TypeError, ValueError):
                raise BadInput(f"{p.label} must be a number") from None
            if not (p.lo <= v <= p.hi):
                raise BadInput(f"{p.label} must be between {p.lo:g} and {p.hi:g}")
            out[name] = int(round(v)) if p.integer else v
        msg = self.check(out)
        if msg:
            raise BadInput(msg)
        return out

    def grid(self) -> list[dict]:
        axes = [(p.name, p.grid or [p.default]) for p in self.params]
        combos = [dict(zip([a[0] for a in axes], c)) for c in product(*[a[1] for a in axes])]
        return [c for c in combos if self.check(c) is None]


# ---------------------------------------------------------------- helpers

def first_of_month(idx: pd.DatetimeIndex) -> np.ndarray:
    m = idx.year * 12 + idx.month
    return np.r_[False, m[1:] != m[:-1]]


def first_of_week(idx: pd.DatetimeIndex) -> np.ndarray:
    wk = (idx - pd.to_timedelta(idx.weekday, unit="D")).to_numpy()
    return np.r_[False, wk[1:] != wk[:-1]]


def _blank(p: Panel) -> pd.DataFrame:
    return pd.DataFrame(np.nan, index=p.index, columns=p.symbols)


def _sleeves(p: Panel, pos: pd.DataFrame) -> pd.DataFrame:
    """Turn per-symbol positions (-1..1, NaN = not ready) into equal sleeves, ordering only on change.

    Without the on-change filter a static signal would be topped up daily and billed for it.
    """
    ready = pos.notna()
    n = ready.sum(axis=1)
    w = pos.fillna(0.0).div(n.where(n > 0), axis=0)
    prev = w.shift(1)
    changed = ((w - prev).abs() > 1e-12).any(axis=1) | (prev.isna().all(axis=1) & w.notna().all(axis=1))
    return w.where(changed & (n > 0))


def _hold_state(enter: pd.DataFrame, leave: pd.DataFrame, ready: pd.DataFrame) -> pd.DataFrame:
    """Latch: 1 from an entry until an exit. Where both fire, the exit wins."""
    s = pd.DataFrame(np.nan, index=enter.index, columns=enter.columns)
    s = s.mask(enter.fillna(False).astype(bool), 1.0).mask(leave.fillna(False).astype(bool), 0.0)
    return s.ffill().fillna(0.0).where(ready)


def _monthly(p: Panel, lookback: int, fn) -> pd.DataFrame:
    """Call fn(window_returns) on the first day of each month with the symbols that have full history."""
    out = _blank(p)
    rets = p.close.pct_change(fill_method=None)
    R = rets.to_numpy()
    for t in np.flatnonzero(first_of_month(p.index)):
        if t < lookback:
            continue
        win = R[t - lookback + 1:t + 1]
        ok = ~np.isnan(win).any(axis=0)
        ok[ok] = win[:, ok].std(axis=0) > 1e-8   # a frozen price has no risk estimate to size on
        if not ok.any():
            continue
        w = np.zeros(len(p.symbols))
        w[ok] = fn(win[:, ok])
        out.iloc[t] = w
    return out


# ---------------------------------------------------------------- single-name timing

def buy_hold(p, q):
    return _sleeves(p, p.close.notna().astype(float).where(p.close.notna()))


def sma_cross(p, q):
    f, s = ta.sma(p.close, q["fast"]), ta.sma(p.close, q["slow"])
    return _sleeves(p, (f > s).astype(float).where(s.notna()))


def macd_trend(p, q):
    pos = {}
    for c in p.symbols:
        _, _, h = ta.macd(p.close[c], q["fast"], q["slow"], q["signal"])
        pos[c] = (h > 0).astype(float).where(h.notna())
    return _sleeves(p, pd.DataFrame(pos))


def donchian(p, q):
    hi = p.close.rolling(q["entry"], min_periods=q["entry"]).max().shift(1)
    lo = p.close.rolling(q["exit"], min_periods=q["exit"]).min().shift(1)
    return _sleeves(p, _hold_state(p.close > hi, p.close < lo, hi.notna() & lo.notna()))


def rsi_reversion(p, q):
    r = p.close.apply(lambda s: ta.rsi(s, q["n"]))
    trend = ta.sma(p.close, 200)
    enter = (r < q["buy"]) & (p.close > trend)
    return _sleeves(p, _hold_state(enter, p.close > ta.sma(p.close, 5), trend.notna()))


def bollinger_reversion(p, q):
    lo, mid, _ = ta.bollinger(p.close, q["n"], q["k"])
    return _sleeves(p, _hold_state(p.close < lo, p.close > mid, mid.notna()))


def tsmom(p, q):
    """Own-trend sign, each sleeve scaled to the volatility target, capped at 1x per sleeve."""
    mom = p.close / p.close.shift(q["lookback"]) - 1
    vol = ta.realized_vol(p.close, 63)
    size = (q["target_vol"] / 100 / vol).clip(upper=1.0)
    pos = ((mom > 0).astype(float) * size).where(mom.notna() & vol.notna())
    n = pos.notna().sum(axis=1)
    w = pos.fillna(0).div(n.where(n > 0), axis=0)
    return w.where(pd.Series(first_of_month(p.index), index=p.index) & (n > 0))


# ---------------------------------------------------------------- allocation

def fixed_mix(p, q):
    out = _blank(p)
    both = p.close.iloc[:, :2].notna().all(axis=1).to_numpy()
    a = q["first"] / 100
    for t in np.flatnonzero(first_of_month(p.index) & both):
        out.iloc[t] = [a, 1 - a] + [0.0] * (len(p.symbols) - 2)
    return out


def _alloc(method):
    return lambda p, q: _monthly(p, q["lookback"], lambda win: opt.METHODS[method][1](
        opt.shrunk_cov(win), win.mean(0)))


# ---------------------------------------------------------------- cross-section

def _rank_top(score: np.ndarray, k: int, floor: float | None = None) -> np.ndarray:
    w = np.zeros(len(score))
    ok = np.flatnonzero(~np.isnan(score))
    if len(ok) == 0:
        return w
    top = ok[np.argsort(-score[ok], kind="stable")][:k]
    if floor is not None:
        top = top[score[top] > floor]      # unfilled slots stay in cash
    w[top] = 1.0 / min(k, len(ok))
    return w


def xs_momentum(p, q, floor=None):
    """12-1 momentum: rank on the trailing year, skipping the latest month."""
    mom = (p.close.shift(q["skip"]) / p.close.shift(q["lookback"]) - 1).to_numpy()
    out = _blank(p)
    for t in np.flatnonzero(first_of_month(p.index)):
        if (~np.isnan(mom[t])).sum() >= 2:
            out.iloc[t] = _rank_top(mom[t], q["top"], floor)
    return out


def dual_momentum(p, q):
    return xs_momentum(p, {**q, "skip": 0}, floor=0.0)


def xs_reversal(p, q):
    r = -(p.close / p.close.shift(q["lookback"]) - 1).to_numpy()
    out = _blank(p)
    for t in np.flatnonzero(first_of_week(p.index)):
        if (~np.isnan(r[t])).sum() >= 2:
            out.iloc[t] = _rank_top(r[t], q["top"])
    return out


def pairs(p, q):
    """Long the cheap leg, short the rich one, on a rolling z-score of the log price ratio."""
    a, b = p.close.iloc[:, 0], p.close.iloc[:, 1]
    z = ta.zscore(np.log(a) - np.log(b), q["lookback"]).to_numpy()
    state, pos = 0, np.full(len(z), np.nan)
    for t, v in enumerate(z):
        if np.isnan(v):
            continue
        if state == 0:
            state = -1 if v > q["entry"] else 1 if v < -q["entry"] else 0
        elif (state == 1 and v >= 0) or (state == -1 and v <= 0):
            state = 0
        pos[t] = state
    out = _blank(p)
    chg = ~np.isnan(pos) & (pos != np.r_[np.nan, pos[:-1]])
    for t in np.flatnonzero(chg):
        out.iloc[t] = [0.5 * pos[t], -0.5 * pos[t]] + [0.0] * (len(p.symbols) - 2)
    return out


def _ml(kind):
    def fn(p, q):
        from .ml import walk_forward_weights
        return walk_forward_weights(p, kind, q["top"], q["horizon"])
    return fn


CORE = ["SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "LQD", "TIP", "GLD", "DBC", "VNQ"]
SECTORS = ["XLK", "XLF", "XLE", "XLV", "XLU", "XLP", "XLI", "XLY", "XLB"]
WIDE = CORE + SECTORS + ["VGK", "EWJ", "SLV", "SHY"]

_fs = lambda a, b: (lambda q: None if q[a] < q[b] else f"{a} must be shorter than {b}")
_top = lambda g=(3, 4, 6): Param("top", 4, 1, 20, "Names held", list(g))
_lb = Param("lookback", 126, 40, 504, "Covariance window", [63, 126, 252])

REGISTRY: dict[str, Strategy] = {s.id: s for s in [
    Strategy("buy_hold", "Buy and hold", "Baseline", "Own it and do nothing. The bar everything else has to clear.",
             buy_hold, [], ["SPY"], "Baseline"),
    Strategy("fixed_mix", "60/40 mix", "Baseline", "First symbol at a fixed share, second takes the rest, reset monthly.",
             fixed_mix, [Param("first", 60, 0, 100, "First symbol %", [40, 60, 80])], ["SPY", "IEF"], "Baseline", 2),
    Strategy("equal", "Equal weight", "Allocation", "The same dollar amount in everything, reset monthly.",
             _alloc("equal"), [_lb], CORE, "ML4T ch.17", 2),
    Strategy("sma_cross", "SMA crossover", "Trend", "Long while the fast average is above the slow one, otherwise cash.",
             sma_cross, [Param("fast", 50, 2, 200, "Fast average", [10, 20, 50, 100]),
                         Param("slow", 200, 5, 400, "Slow average", [100, 150, 200, 250])],
             ["SPY"], "ML4T ch.16", check=_fs("fast", "slow")),
    Strategy("macd", "MACD trend", "Trend", "Long while the MACD histogram is positive.", macd_trend,
             [Param("fast", 12, 2, 100, "Fast EMA", [8, 12, 20]), Param("slow", 26, 5, 200, "Slow EMA", [26, 50]),
              Param("signal", 9, 2, 50, "Signal EMA", [5, 9])], ["SPY"], "awesome-quant / TA libraries",
             check=_fs("fast", "slow")),
    Strategy("donchian", "Donchian breakout", "Trend", "Buy a new N-day closing high, sell a new M-day closing low.",
             donchian, [Param("entry", 55, 5, 300, "Entry high", [20, 55, 100]),
                        Param("exit", 20, 2, 200, "Exit low", [10, 20, 50])], ["SPY"], "ML4T ch.16"),
    Strategy("tsmom", "Time-series momentum", "Trend", "Hold each asset whose own trend is up, sized to a volatility target.",
             tsmom, [Param("lookback", 252, 21, 504, "Trend window", [63, 126, 252]),
                     Param("target_vol", 12, 2, 60, "Sleeve vol target %", [8, 12, 16])], CORE, "ML4T ETF case study"),
    Strategy("rsi", "RSI dip buying", "Mean reversion", "Above the 200-day average, buy a short-term oversold close; sell above the 5-day average.",
             rsi_reversion, [Param("n", 2, 2, 30, "RSI length", [2, 3, 5]),
                             Param("buy", 10, 1, 50, "Buy below", [5, 10, 20])], ["SPY"], "Connors RSI(2)"),
    Strategy("bollinger", "Bollinger reversion", "Mean reversion", "Buy a close below the lower band, sell at the middle.",
             bollinger_reversion, [Param("n", 20, 5, 200, "Window", [10, 20, 50]),
                                   Param("k", 2.0, 0.5, 4, "Band width", [1.5, 2.0, 2.5], False)], ["SPY"],
             "awesome-quant / TA libraries"),
    Strategy("xs_reversal", "Weekly reversal", "Mean reversion", "Each week, buy the names that just fell the most.",
             xs_reversal, [Param("lookback", 5, 1, 63, "Loss window", [5, 10, 21]), _top()], CORE, "ML4T ch.8", 3),
    Strategy("xs_momentum", "Cross-sectional momentum", "Momentum", "Each month, hold the best performers of the past year, skipping the latest month.",
             xs_momentum, [Param("lookback", 252, 42, 504, "Ranking window", [126, 189, 252]),
                           Param("skip", 21, 0, 63, "Skip", [0, 21]), _top()], CORE, "ML4T ETF case study", 3,
             check=_fs("skip", "lookback")),
    Strategy("dual_momentum", "Dual momentum", "Momentum", "Top performers, but a slot goes to cash when its own return is negative.",
             dual_momentum, [Param("lookback", 252, 21, 504, "Ranking window", [63, 126, 252]), _top()], CORE,
             "Antonacci; ML4T ch.20", 3),
    Strategy("invvol", "Inverse volatility", "Allocation", "Calmer assets get more money. Ignores correlation.",
             _alloc("invvol"), [_lb], CORE, "ML4T ch.17", 2),
    Strategy("erc", "Risk parity", "Allocation", "Every asset contributes the same share of portfolio risk.",
             _alloc("erc"), [_lb], CORE, "ML4T ch.17", 2),
    Strategy("hrp", "Hierarchical risk parity", "Allocation", "Cluster assets by correlation, then split risk down the tree.",
             _alloc("hrp"), [_lb], CORE, "ML4T ch.17", 2),
    Strategy("minvar", "Minimum variance", "Allocation", "The calmest mix the covariance matrix allows, with shrinkage.",
             _alloc("minvar"), [_lb], CORE, "ML4T ch.17", 2),
    Strategy("pairs", "Pairs trade", "Relative value", "Long the cheap one and short the rich one when their ratio stretches.",
             pairs, [Param("lookback", 63, 10, 252, "Z-score window", [42, 63, 126]),
                     Param("entry", 2.0, 0.5, 4, "Entry z", [1.5, 2.0, 2.5], False)], ["XLE", "XLB"], "ML4T ch.9", 2),
    Strategy("ml_ridge", "ML ranker: ridge", "Machine learning", "Ridge regression ranks next-month returns. Refit yearly on past data only.",
             _ml("ridge"), [Param("horizon", 21, 5, 63, "Label days", [21]), _top()], WIDE, "ML4T ch.11", 8),
    Strategy("ml_gbm", "ML ranker: boosted trees", "Machine learning", "Gradient-boosted trees on the same features and folds as the ridge.",
             _ml("gbm"), [Param("horizon", 21, 5, 63, "Label days", [21]), _top()], WIDE, "ML4T ch.12", 8),
]}


def audit_lookahead(s: Strategy, p: Panel, q: dict, cuts=(0.6, 0.8, 0.95)) -> float:
    """Largest change in any past target when the future is removed. Must be zero."""
    full = s.fn(p, q)
    worst = 0.0
    for c in cuts:
        n = int(len(p.index) * c)
        part = s.fn(p.upto(n), q)
        a, b = full.iloc[:n].to_numpy(), part.to_numpy()
        if (np.isnan(a) != np.isnan(b)).any():
            return float("inf")
        d = np.abs(np.nan_to_num(a) - np.nan_to_num(b))
        worst = max(worst, float(d.max(initial=0.0)))
    return worst
