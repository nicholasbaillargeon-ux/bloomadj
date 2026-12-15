"""Walk-forward cross-sectional ranking, after ML4T's ETF case study.

Features are ranked within each date, the label is the rank of the forward return, and the model
is refit once a year on data whose labels had already finished. That gap (the purge) matters: a
21-day label observed at t is not known until t+21, so training right up to the decision date
would leak the answer.
"""
from __future__ import annotations

import hashlib
import threading

import numpy as np
import pandas as pd

from . import indicators as ta
from .lake import Panel

MIN_TRAIN = 504     # two years of labelled days before the first bet
SAMPLE_EVERY = 5    # neighbouring days share almost all of their label; weekly rows lose little


def features(p: Panel) -> dict[str, pd.DataFrame]:
    c, r = p.close, p.close.pct_change(fill_method=None)
    vol63 = r.rolling(63, min_periods=63).std()
    raw = {
        "mom_21": c / c.shift(21) - 1, "mom_63": c / c.shift(63) - 1, "mom_126": c / c.shift(126) - 1,
        "mom_252_21": c.shift(21) / c.shift(252) - 1, "rev_5": -(c / c.shift(5) - 1),
        "vol_21": r.rolling(21, min_periods=21).std(), "vol_63": vol63,
        "sharpe_126": r.rolling(126, min_periods=126).mean() / r.rolling(126, min_periods=126).std(),
        "dist_200": c / ta.sma(c, 200) - 1, "dd_252": c / c.rolling(252, min_periods=252).max() - 1,
        "rsi_14": c.apply(lambda s: ta.rsi(s, 14)),
        "skew_63": r.rolling(63, min_periods=63).skew(),
    }
    return {k: v.rank(axis=1, pct=True) - 0.5 for k, v in raw.items()}


def _model(kind):
    if kind == "ridge":
        from sklearn.linear_model import Ridge
        return Ridge(alpha=50.0)
    from sklearn.ensemble import HistGradientBoostingRegressor
    return HistGradientBoostingRegressor(max_iter=120, max_depth=3, learning_rate=0.05,
                                         min_samples_leaf=80, l2_regularization=5.0, random_state=7,
                                         early_stopping=False)


_lock = threading.Lock()
_memo: dict[str, pd.DataFrame] = {}


def predict(p: Panel, kind: str, horizon: int) -> pd.DataFrame:
    """Out-of-sample scores on the first trading day of each month; NaN elsewhere."""
    h = hashlib.sha1(f"{kind}|{horizon}|{p.symbols}".encode())
    h.update(np.ascontiguousarray(p.close.to_numpy()).tobytes())
    key = h.hexdigest()
    with _lock:
        if key in _memo:
            return _memo[key]
    from .strategies import first_of_month
    feats = features(p)
    names = list(feats)
    X = np.stack([feats[n].to_numpy() for n in names], axis=-1)          # dates x symbols x features
    fwd = p.close.shift(-horizon - 1) / p.close.shift(-1) - 1            # enter one bar after deciding
    Y = (fwd.rank(axis=1, pct=True) - 0.5).to_numpy()
    ok = ~np.isnan(X).any(-1)
    months = np.flatnonzero(first_of_month(p.index))
    out = np.full(p.close.shape, np.nan)
    ready = np.flatnonzero(ok.sum(1) >= 5)
    first = ready[0] if len(ready) else len(p.index)
    model, fitted_year = None, None
    for t in months:
        last_label = t - horizon - 1        # this row's label ended at today's close
        if last_label - first < MIN_TRAIN:
            continue
        yr = p.index[t].year
        if yr != fitted_year:
            rows = np.arange(first, last_label + 1, SAMPLE_EVERY)
            m = ok[rows] & ~np.isnan(Y[rows])
            model = _model(kind).fit(X[rows][m], Y[rows][m])
            fitted_year = yr
        if ok[t].any():
            out[t, ok[t]] = model.predict(X[t, ok[t]])
    res = pd.DataFrame(out, index=p.index, columns=p.symbols)
    with _lock:
        _memo[key] = res
        while len(_memo) > 12:
            _memo.pop(next(iter(_memo)))
    return res


def walk_forward_weights(p: Panel, kind: str, top: int, horizon: int) -> pd.DataFrame:
    from .strategies import _rank_top
    s = predict(p, kind, horizon).to_numpy()
    out = np.full(s.shape, np.nan)
    for t in np.flatnonzero((~np.isnan(s)).sum(1) >= 2):
        out[t] = _rank_top(s[t], top)
    return pd.DataFrame(out, index=p.index, columns=p.symbols)


def information_coefficient(p: Panel, kind: str, horizon: int) -> dict:
    """Monthly Spearman rank correlation of score with what happened next."""
    s = predict(p, kind, horizon)
    fwd = p.close.shift(-horizon - 1) / p.close.shift(-1) - 1
    ic = s.dropna(how="all").apply(lambda row: row.corr(fwd.loc[row.name], method="spearman"), axis=1).dropna()
    n = len(ic)
    return {"mean": float(ic.mean()) if n else None, "n": n,
            "t": float(ic.mean() / ic.std() * np.sqrt(n)) if n > 2 else None,
            "hit": float((ic > 0).mean()) if n else None}
