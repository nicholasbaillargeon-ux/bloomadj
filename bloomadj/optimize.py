"""Portfolio construction: shrinkage covariance and six allocators, all long-only and fully invested."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import leaves_list, linkage
from scipy.optimize import minimize
from scipy.spatial.distance import squareform
from sklearn.covariance import LedoitWolf


def shrunk_cov(returns: np.ndarray) -> np.ndarray:
    """Ledoit-Wolf covariance, daily units."""
    return LedoitWolf().fit(np.asarray(returns, float)).covariance_


def equal_weight(cov, mu=None):
    n = len(cov)
    return np.full(n, 1 / n)


def inverse_vol(cov, mu=None):
    iv = 1 / np.sqrt(np.diag(cov))
    return iv / iv.sum()


def _slsqp(fn, jac, n, cap):
    cap = max(cap, 1.0 / n)
    r = minimize(fn, np.full(n, 1 / n), jac=jac, method="SLSQP", bounds=[(0, cap)] * n,
                 constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda w: np.ones(n)}],
                 options={"maxiter": 300, "ftol": 1e-12})
    w = np.clip(r.x, 0, None)
    return w / w.sum()


def min_variance(cov, mu=None, cap=1.0):
    s = cov / np.mean(np.diag(cov))  # unit scale: raw daily variances sit below the solver's tolerance
    return _slsqp(lambda w: w @ s @ w, lambda w: 2 * s @ w, len(s), cap)


def max_sharpe(cov, mu, cap=1.0):
    """Long-only tangency portfolio. Falls back to minimum variance when no asset has a positive edge."""
    if mu is None or np.max(mu) <= 0:
        return min_variance(cov, cap=cap)
    scale = np.sqrt(np.mean(np.diag(cov)))
    s, m = cov / scale ** 2, np.asarray(mu) / scale

    def f(w):
        return -(w @ m) / np.sqrt(w @ s @ w)

    def j(w):
        v = np.sqrt(w @ s @ w)
        return -m / v + (w @ m) * (s @ w) / v ** 3

    return _slsqp(f, j, len(s), cap)


def risk_parity(cov, mu=None, iters=500, tol=1e-10):
    """Equal risk contribution, by cyclical coordinate descent on Spinu's convex form."""
    n = len(cov)
    s = cov / np.mean(np.diag(cov))
    w = 1 / np.sqrt(np.diag(s))
    for _ in range(iters):
        old = w.copy()
        for i in range(n):
            b = s[i] @ w - s[i, i] * w[i]
            w[i] = (-b + np.sqrt(b * b + 4 * s[i, i] / n)) / (2 * s[i, i])
        if np.max(np.abs(w - old)) < tol:
            break
    return w / w.sum()


def hrp(cov, mu=None):
    """Hierarchical risk parity (Lopez de Prado 2016): cluster, order, then bisect. Never inverts."""
    n = len(cov)
    if n == 1:
        return np.ones(1)
    sd = np.sqrt(np.diag(cov))
    corr = np.clip(cov / np.outer(sd, sd), -1, 1)
    dist = np.sqrt(np.clip((1 - corr) / 2, 0, None))
    np.fill_diagonal(dist, 0)
    euclid = np.sqrt(((dist[:, None, :] - dist[None, :, :]) ** 2).sum(-1))
    order = leaves_list(linkage(squareform(euclid, checks=False), "single"))

    def cluster_var(ix):
        sub = cov[np.ix_(ix, ix)]
        iv = 1 / np.diag(sub)
        iv /= iv.sum()
        return iv @ sub @ iv

    w = np.ones(n)
    stack = [list(order)]
    while stack:
        c = stack.pop()
        if len(c) < 2:
            continue
        a, b = c[:len(c) // 2], c[len(c) // 2:]
        va, vb = cluster_var(a), cluster_var(b)
        alpha = 1 - va / (va + vb)
        w[a] *= alpha
        w[b] *= 1 - alpha
        stack += [a, b]
    return w / w.sum()


METHODS = {
    "equal": ("Equal weight", equal_weight),
    "invvol": ("Inverse volatility", inverse_vol),
    "erc": ("Risk parity (ERC)", risk_parity),
    "hrp": ("Hierarchical risk parity", hrp),
    "minvar": ("Minimum variance", min_variance),
    "maxsharpe": ("Maximum Sharpe", max_sharpe),
}


def risk_contributions(w, cov):
    p = w @ cov @ w
    return w * (cov @ w) / p if p > 0 else np.zeros(len(w))


def frontier(cov, mu, points=24):
    """Long-only efficient frontier as (vol, return) in the units of the inputs."""
    n, sc = len(cov), np.mean(np.diag(cov))
    s = cov / sc
    w = min_variance(cov)
    lo, hi = float(w @ mu), float(np.max(mu))
    out = []
    for target in np.linspace(lo, hi, points):
        r = minimize(lambda x: x @ s @ x, w, jac=lambda x: 2 * s @ x, method="SLSQP", bounds=[(0, 1)] * n,
                     constraints=[{"type": "eq", "fun": lambda x: x.sum() - 1},
                                  {"type": "eq", "fun": lambda x, t=target: (x @ mu - t) / np.sqrt(sc)}],
                     options={"maxiter": 200, "ftol": 1e-10})
        if r.success:
            w = r.x
            out.append((float(np.sqrt(w @ cov @ w)), float(w @ mu)))
    return out


def allocate(method: str, returns: pd.DataFrame) -> pd.Series:
    cov = shrunk_cov(returns.to_numpy())
    w = METHODS[method][1](cov, returns.mean().to_numpy())
    return pd.Series(w, index=returns.columns)
