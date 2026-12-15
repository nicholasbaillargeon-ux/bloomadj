"""Performance statistics, and the corrections that stop a lucky backtest from looking like skill."""
from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd
from scipy.stats import kurtosis, norm, skew

from .engine import DAYS, Result

EULER = 0.5772156649015329


def sharpe(excess: np.ndarray) -> float:
    s = np.std(excess, ddof=1) if len(excess) > 2 else 0.0
    return float(np.mean(excess) / s * np.sqrt(DAYS)) if s > 1e-12 else 0.0


def drawdown(equity: pd.Series) -> pd.Series:
    return equity / equity.cummax() - 1.0


def psr(excess: np.ndarray, benchmark_daily: float = 0.0) -> float:
    """Probabilistic Sharpe Ratio: P(true Sharpe > benchmark), allowing for skew and fat tails."""
    x = np.asarray(excess, float)
    n, sd = len(x), np.std(x, ddof=1) if len(x) > 2 else 0.0
    if n < 30 or sd < 1e-12:
        return float("nan")
    sr, g3, g4 = x.mean() / sd, skew(x), kurtosis(x, fisher=False)
    denom = 1 - g3 * sr + (g4 - 1) / 4 * sr ** 2
    return float(norm.cdf((sr - benchmark_daily) * np.sqrt(n - 1) / np.sqrt(max(denom, 1e-12))))


def expected_max_sharpe(trial_sharpes_daily: list[float]) -> float:
    """Best daily Sharpe that this many skill-less trials would produce by luck alone."""
    n = len(trial_sharpes_daily)
    if n < 2:
        return 0.0
    sd = float(np.std(trial_sharpes_daily, ddof=1))
    return sd * ((1 - EULER) * norm.ppf(1 - 1 / n) + EULER * norm.ppf(1 - 1 / (n * np.e)))


def dsr(excess: np.ndarray, trial_sharpes_daily: list[float]) -> float:
    """Deflated Sharpe Ratio (Bailey & Lopez de Prado 2014)."""
    return psr(excess, expected_max_sharpe(trial_sharpes_daily))


def pbo(returns: np.ndarray, blocks: int = 10) -> float:
    """Probability of backtest overfitting by combinatorially symmetric cross-validation.

    `returns` is bars x configurations. For each half/half split of the blocks, pick the best
    configuration on one half and ask how often it lands below the median on the other.
    """
    T, N = returns.shape
    if N < 2 or T < blocks * 10:
        return float("nan")
    parts = np.array_split(np.arange(T), blocks)
    n = np.array([len(p) for p in parts], float)
    s1 = np.array([returns[p].sum(0) for p in parts])
    s2 = np.array([(returns[p] ** 2).sum(0) for p in parts])
    below = []
    for tr in combinations(range(blocks), blocks // 2):
        te = [b for b in range(blocks) if b not in tr]

        def sr(ix):
            ix = list(ix)
            m = s1[ix].sum(0) / n[ix].sum()
            v = s2[ix].sum(0) / n[ix].sum() - m ** 2
            return m / np.sqrt(np.maximum(v, 1e-18))

        best = int(np.argmax(sr(tr)))
        out = sr(te)
        rank = ((out < out[best]).sum() + 0.5 * ((out == out[best]).sum() - 1) + 1) / (N + 1)
        below.append(rank <= 0.5)
    return float(np.mean(below))


def var_cvar(returns: np.ndarray, level: float = 0.95) -> tuple[float, float]:
    """Historical VaR and CVaR as positive loss fractions."""
    q = np.quantile(returns, 1 - level)
    return float(-q), float(-returns[returns <= q].mean())


def summary(r: pd.Series, rf: pd.Series | None = None, bench: pd.Series | None = None) -> dict:
    x = r.to_numpy(float)
    rfv = rf.reindex(r.index).fillna(0).to_numpy(float) if rf is not None else np.zeros(len(x))
    ex = x - rfv
    eq = (1 + r).cumprod()
    yrs = max(len(x) / DAYS, 1e-9)
    total = float(eq.iloc[-1] - 1)
    dd = drawdown(pd.concat([pd.Series([1.0]), eq], ignore_index=True))
    down = np.sqrt(np.mean(np.minimum(ex, 0) ** 2)) * np.sqrt(DAYS)
    cagr = (1 + total) ** (1 / yrs) - 1 if total > -1 else -1.0
    v, cv = var_cvar(x)
    out = {
        "total_return": total, "cagr": cagr, "vol": float(np.std(x, ddof=1) * np.sqrt(DAYS)),
        "sharpe": sharpe(ex), "sortino": float(ex.mean() * DAYS / down) if down > 1e-12 else 0.0,
        "max_dd": float(dd.min()), "calmar": float(cagr / -dd.min()) if dd.min() < -1e-9 else 0.0,
        "win_days": float((x[x != 0] > 0).mean()) if (x != 0).any() else 0.0,
        "skew": float(skew(x)) if np.std(x) > 1e-12 else 0.0,
        "kurtosis": float(kurtosis(x)) if np.std(x) > 1e-12 else 0.0,
        "var95": v, "cvar95": cv, "psr": psr(ex), "bars": len(x), "years": yrs,
    }
    if bench is not None:
        b = bench.reindex(r.index).fillna(0).to_numpy(float)
        bx = b - rfv
        vb = np.var(bx, ddof=1)
        beta = float(np.cov(ex, bx)[0, 1] / vb) if vb > 1e-12 else 0.0
        te = np.std(x - b, ddof=1) * np.sqrt(DAYS)
        out |= {"beta": beta, "alpha": float((ex.mean() - beta * bx.mean()) * DAYS),
                "corr": float(np.corrcoef(x, b)[0, 1]) if np.std(x) > 1e-12 and vb > 1e-12 else 0.0,
                "info_ratio": float((x - b).mean() * DAYS / te) if te > 1e-9 else 0.0,
                "bench_cagr": float(np.prod(1 + b) ** (1 / yrs) - 1)}
    return out


def monthly_table(r: pd.Series) -> list[dict]:
    m = (1 + r).groupby([r.index.year, r.index.month]).prod() - 1
    out = []
    for y in sorted({i[0] for i in m.index}):
        row = {int(k[1]): float(v) for k, v in m.items() if k[0] == y}
        out.append({"year": int(y), "months": [row.get(i) for i in range(1, 13)],
                    "total": float(np.prod([1 + v for v in row.values()]) - 1)})
    return out


def top_drawdowns(eq: pd.Series, n: int = 5) -> list[dict]:
    dd, out = drawdown(eq), []
    grp = (dd == 0).cumsum()
    for _, seg in dd[dd < 0].groupby(grp[dd < 0]):
        start = eq.index[max(eq.index.get_loc(seg.index[0]) - 1, 0)]
        done = seg.index[-1] != eq.index[-1]
        out.append({"depth": float(seg.min()), "peak": start, "trough": seg.idxmin(),
                    "recovered": eq.index[eq.index.get_loc(seg.index[-1]) + 1] if done else None,
                    "bars": len(seg)})
    return sorted(out, key=lambda d: d["depth"])[:n]


def trading(res: Result) -> dict:
    yrs = max(len(res.equity) / DAYS, 1e-9)
    return {"turnover_yr": float(res.turnover.sum() / yrs), "cost_yr": float(res.cost.sum() / yrs),
            "exposure": float(res.weights.abs().sum(axis=1).mean()), "fills": len(res.fills),
            "rebalances": int((res.turnover > 1e-6).sum())}
