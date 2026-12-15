"""Two backtest engines that must agree.

Contract, identical in both: a target decided at the close of bar t is filled at the open of bar
t+1. Between fills, positions drift with prices. A row of NaN means "leave the book alone".

`run` carries weights and is what the app uses. `run_shares` carries an explicit share count and
cash balance, the way a broker statement would. They share no arithmetic, so agreement to ~1e-12
is evidence about the accounting and not a tautology.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

DAYS = 252


@dataclass
class Costs:
    trade_bps: float = 5.0        # half-spread + slippage + commission, per dollar traded
    margin_spread: float = 0.01   # paid over T-bills on borrowed cash
    short_fee: float = 0.005      # annual stock-borrow fee on short market value


@dataclass
class Result:
    equity: pd.Series            # starts at 1.0 on the evaluation's first bar
    returns: pd.Series
    weights: pd.DataFrame        # end-of-day weights
    turnover: pd.Series          # one-way dollars traded / equity, on fill days
    cost: pd.Series              # fraction of equity paid in trading costs
    rf: pd.Series                # daily risk-free accrual
    fills: list[dict] = field(default_factory=list)


def _prep(opens, closes, targets, rf):
    syms = list(closes.columns)
    tradable = opens.notna().to_numpy() & closes.notna().to_numpy()
    c = closes.ffill().to_numpy(float)
    o = opens.where(opens.notna(), closes.ffill()).to_numpy(float)
    tg = targets.reindex(index=closes.index, columns=syms).to_numpy(float)
    act = ~np.isnan(tg).all(axis=1)
    return syms, tradable, o, c, np.nan_to_num(tg), act, rf.reindex(closes.index).fillna(0).to_numpy(float) / DAYS


def run(opens: pd.DataFrame, closes: pd.DataFrame, targets: pd.DataFrame, rf: pd.Series,
        costs: Costs = Costs()) -> Result:
    syms, tradable, o, c, tg, act, rfd = _prep(opens, closes, targets, rf)
    T, N = c.shape
    k = costs.trade_bps / 1e4
    with np.errstate(invalid="ignore", divide="ignore"):
        gap = np.nan_to_num(o[1:] / c[:-1] - 1.0)
        intra = np.nan_to_num(c / o - 1.0)
    w, eq = np.zeros(N), 1.0
    E, W, TO, CO = np.ones(T), np.zeros((T, N)), np.zeros(T), np.zeros(T)
    fills: list[dict] = []
    for t in range(1, T):
        cash = 1.0 - w.sum()
        carry = cash * rfd[t] + min(cash, 0.0) * costs.margin_spread / DAYS \
            + np.minimum(w, 0.0).sum() * costs.short_fee / DAYS
        g = 1.0 + w @ gap[t - 1] + carry
        w = w * (1.0 + gap[t - 1]) / g
        eq *= g
        if act[t - 1]:
            new = np.where(tradable[t], tg[t - 1], w)
            d = new - w
            traded = np.abs(d).sum()
            fee = k * traded
            TO[t], CO[t] = traded, fee
            for i in np.flatnonzero(np.abs(d) > 1e-6):
                fills.append({"t": t, "symbol": syms[i], "from": w[i], "to": new[i], "price": o[t, i]})
            eq *= 1.0 - fee
            w = new / (1.0 - fee)
        g = 1.0 + w @ intra[t]
        w = w * (1.0 + intra[t]) / g
        eq *= g
        E[t], W[t] = eq, w
        if eq <= 0:          # wiped out: a levered or short book can do this, and it stays dead
            E[t:] = 0.0
            break
    idx = closes.index
    e = pd.Series(E, index=idx)
    for f in fills:
        f["date"] = idx[f.pop("t")]
    return Result(e, e.pct_change().fillna(0.0).replace([np.inf, -np.inf], 0.0),
                  pd.DataFrame(W, index=idx, columns=syms), pd.Series(TO, index=idx),
                  pd.Series(CO, index=idx), pd.Series(rfd, index=idx), fills)


def run_shares(opens: pd.DataFrame, closes: pd.DataFrame, targets: pd.DataFrame, rf: pd.Series,
               costs: Costs = Costs(), capital: float = 1_000_000.0) -> pd.Series:
    """Event-driven reference: an order book of one, holding shares and cash."""
    syms, tradable, o, c, tg, act, rfd = _prep(opens, closes, targets, rf)
    T, N = c.shape
    shares = [0.0] * N
    cash, out = capital, [1.0]
    for t in range(1, T):
        prev_mv = [shares[i] * c[t - 1, i] if shares[i] else 0.0 for i in range(N)]
        short_mv = -sum(v for v in prev_mv if v < 0)
        cash += cash * rfd[t] - max(-cash, 0.0) * costs.margin_spread / DAYS - short_mv * costs.short_fee / DAYS
        if act[t - 1]:
            nav = cash + sum(shares[i] * o[t, i] for i in range(N) if shares[i])
            for i in range(N):
                if not tradable[t, i]:
                    continue
                want = tg[t - 1, i] * nav / o[t, i]
                qty = want - shares[i]
                cash -= qty * o[t, i] + abs(qty) * o[t, i] * costs.trade_bps / 1e4
                shares[i] = want
        nav = cash + sum(shares[i] * c[t, i] for i in range(N) if shares[i])
        out.append(nav / capital)
        if nav <= 0:
            out[-1] = 0.0
            out += [0.0] * (T - len(out))
            break
    return pd.Series(out, index=closes.index)
