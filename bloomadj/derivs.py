"""Option and bond maths. Rates, yields and vols are decimals; time is in years."""
from __future__ import annotations

import math

import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.optimize import brentq
from scipy.stats import norm

from .config import BadInput


def bsm(S, K, T, r, sigma, q=0.0, call=True) -> dict:
    """Black-Scholes-Merton with a continuous dividend yield. Theta is per day, vega and rho per point."""
    if min(S, K) <= 0 or T < 0 or sigma < 0:
        raise BadInput("spot and strike must be positive; time and volatility cannot be negative")
    sgn = 1 if call else -1
    if T == 0 or sigma == 0:
        fwd = S * np.exp(-q * T) - K * np.exp(-r * T)
        itm = sgn * fwd > 0
        return {"price": max(sgn * fwd, 0.0), "delta": sgn * np.exp(-q * T) if itm else 0.0, "gamma": 0.0,
                "vega": 0.0, "theta": 0.0, "rho": 0.0, "d1": None, "d2": None, "prob_itm": float(itm)}
    sq = sigma * np.sqrt(T)
    d1 = (np.log(S / K) + (r - q + sigma ** 2 / 2) * T) / sq
    d2 = d1 - sq
    dq, dr = np.exp(-q * T), np.exp(-r * T)
    theta = -S * dq * norm.pdf(d1) * sigma / (2 * np.sqrt(T)) \
        - sgn * r * K * dr * norm.cdf(sgn * d2) + sgn * q * S * dq * norm.cdf(sgn * d1)
    return {"price": float(sgn * (S * dq * norm.cdf(sgn * d1) - K * dr * norm.cdf(sgn * d2))),
            "delta": float(sgn * dq * norm.cdf(sgn * d1)), "gamma": float(dq * norm.pdf(d1) / (S * sq)),
            "vega": float(S * dq * norm.pdf(d1) * np.sqrt(T) / 100), "theta": float(theta / 365),
            "rho": float(sgn * K * T * dr * norm.cdf(sgn * d2) / 100),
            "d1": float(d1), "d2": float(d2), "prob_itm": float(norm.cdf(sgn * d2))}


def implied_vol(price, S, K, T, r, q=0.0, call=True) -> float | None:
    """None when no volatility reproduces the price: a stale or crossed quote, usually."""
    if T <= 0 or price <= 0:
        return None
    f = lambda v: bsm(S, K, T, r, v, q, call)["price"] - price
    if f(1e-6) > 0 or f(8.0) < 0:
        return None
    return float(brentq(f, 1e-6, 8.0, xtol=1e-8))


def binomial(S, K, T, r, sigma, q=0.0, call=True, american=True, steps=400) -> float:
    """Cox-Ross-Rubinstein tree, for the early-exercise value BSM cannot see."""
    if min(S, K, T, sigma) <= 0:
        raise BadInput("the tree needs positive spot, strike, time and volatility")
    dt = T / steps
    u = np.exp(sigma * np.sqrt(dt))
    disc, pu = np.exp(-r * dt), (np.exp((r - q) * dt) - 1 / u) / (u - 1 / u)
    if not 0 < pu < 1:
        raise BadInput("volatility is too low for this rate and expiry; the tree is unstable")
    sgn = 1 if call else -1
    v = np.maximum(sgn * (S * u ** (steps - 2.0 * np.arange(steps + 1)) - K), 0)
    for i in range(steps - 1, -1, -1):
        v = disc * (pu * v[:-1] + (1 - pu) * v[1:])
        if american:
            v = np.maximum(v, sgn * (S * u ** (i - 2.0 * np.arange(i + 1)) - K))
    return float(v[0])


def bond_price(y, coupon, years, freq=2, face=100.0) -> float:
    n = int(round(years * freq))
    t = np.arange(1, n + 1)
    cf = np.full(n, coupon * face / freq)
    cf[-1] += face
    return float((cf / (1 + y / freq) ** t).sum())


def bond(coupon, years, y=None, price=None, freq=2) -> dict:
    """Solve price from yield or yield from price, then the risk measures around it."""
    n = int(round(years * freq))
    if n < 1 or n > 400:
        raise BadInput("maturity must be between one coupon period and 100 years")
    if y is None:
        if price is None or price <= 0:
            raise BadInput("give a yield or a positive price")
        try:
            y = brentq(lambda z: bond_price(z, coupon, years, freq) - price, -0.5, 3.0)
        except ValueError:
            raise BadInput("no yield between -50% and 300% gives that price") from None
    if 1 + y / freq <= 0:
        raise BadInput("yield is too negative")
    P = bond_price(y, coupon, years, freq)
    t = np.arange(1, n + 1)
    cf = np.full(n, coupon * 100 / freq)
    cf[-1] += 100
    pv = cf / (1 + y / freq) ** t
    mac = float((t / freq * pv).sum() / P)
    mod = mac / (1 + y / freq)
    conv = float((pv * t * (t + 1)).sum() / (P * freq ** 2 * (1 + y / freq) ** 2))
    return {"price": P, "yield": float(y), "macaulay": mac, "modified": mod, "convexity": conv,
            "dv01": mod * P / 1e4, "current_yield": coupon * 100 / P,
            "shocks": [{"bp": b, "price": bond_price(y + b / 1e4, coupon, years, freq),
                        "change": bond_price(y + b / 1e4, coupon, years, freq) / P - 1,
                        "duration_only": -mod * b / 1e4} for b in (-200, -100, -50, 50, 100, 200)]}


def nelson_siegel(t, b0, b1, b2, tau):
    x = np.asarray(t, float) / tau
    f = (1 - np.exp(-x)) / x
    return b0 + b1 * f + b2 * (f - np.exp(-x))


def fit_curve(tenors, yields) -> dict:
    """Nelson-Siegel level / slope / curvature. Yields in percent.

    For a fixed decay the model is linear, so scan the decay and solve the rest exactly. A general
    optimiser started from a guess stalls here: curvature and decay trade off almost perfectly.
    """
    t, y = np.asarray(tenors, float), np.asarray(yields, float)

    def solve(tau):
        x = t / tau
        f = (1 - np.exp(-x)) / x
        A = np.column_stack([np.ones_like(x), f, f - np.exp(-x)])
        b = np.linalg.lstsq(A, y, rcond=None)[0]
        return float(np.mean((A @ b - y) ** 2)), tau, b

    mse, tau, b = min((solve(tau) for tau in np.geomspace(0.2, 12, 160)), key=lambda r: r[0])
    g = np.geomspace(1 / 12, 30, 60)
    return {"level": b[0], "slope": b[1], "curvature": b[2], "tau": tau, "rmse_bp": mse ** 0.5 * 100,
            "x": g.round(4).tolist(), "y": nelson_siegel(g, *b, tau).round(4).tolist()}


def zero_curve(tenors, par_yields, max_years=30) -> list[dict]:
    """Bootstrap semiannual zeros and one-period forwards from interpolated par yields (percent)."""
    grid = np.arange(0.5, max_years + 0.25, 0.5)
    par = PchipInterpolator(tenors, par_yields)(grid) / 100
    disc: list[float] = []
    for i, c in enumerate(par):
        disc.append((1 - c / 2 * sum(disc)) / (1 + c / 2))
    out, prev = [], 1.0
    for g, d in zip(grid, disc):
        out.append({"t": float(g), "zero": 200 * (d ** (-1 / (2 * g)) - 1), "fwd": 200 * (prev / d - 1)})
        prev = d
    return out


def fed_path(avg: dict, meetings: list, effr: float, lo: float, hi: float) -> dict:
    """Meeting-by-meeting policy odds from 30-day fed funds futures.

    A contract settles on the month's average daily rate, so in a meeting month the rate after the
    decision (effective the next day) is whatever makes the average come out right. When the next month
    has no meeting its contract gives that rate directly, which is far less noisy for a late-month meeting.
    avg: {(year, month): implied average rate, percent}.
    """
    import calendar
    mtg = {(d.year, d.month): d for d in meetings}
    pre, cum, dist, rows = effr, 0.0, {0: 1.0}, []
    for ym in sorted(avg):
        d = mtg.get(ym)
        if d is None:
            continue
        nxt = (ym[0] + (ym[1] == 12), ym[1] % 12 + 1)
        n = calendar.monthrange(*ym)[1]
        after = n - d.day
        if nxt in avg and nxt not in mtg:
            post, how = avg[nxt], "next month's contract"
        elif nxt in avg and (nn := (nxt[0] + (nxt[1] == 12), nxt[1] % 12 + 1)) in avg and nn not in mtg and after < 10:
            # back-to-back meetings, this one late in its month: the month after next pins the far end
            m2, d2 = calendar.monthrange(*nxt)[1], mtg[nxt].day
            post, how = (m2 * avg[nxt] - (m2 - d2) * avg[nn]) / d2, "the next two contracts"
        elif after >= 5:
            post, how = (n * avg[ym] - d.day * pre) / after, "this month's average"
        else:
            break                           # too few days left in the month to solve for anything
        move = (post - pre) / 0.25
        k = math.floor(move)
        p = {k: 1 - (move - k), k + 1: move - k}
        new = {}
        for a, pa in dist.items():
            for b, pb in p.items():
                if pa * pb > 1e-9:
                    new[a + b] = new.get(a + b, 0) + pa * pb
        dist = new
        cum += post - pre
        rows.append({"date": d.isoformat(), "implied": post, "move_bp": (post - pre) * 100, "cum_bp": cum * 100, "how": how,
                     "hike": sum(v for x, v in p.items() if x > 0), "hold": p.get(0, 0.0), "cut": sum(v for x, v in p.items() if x < 0),
                     "ranges": [{"lo": lo + 0.25 * x, "hi": hi + 0.25 * x, "p": v} for x, v in sorted(dist.items()) if v >= 0.005]})
        pre = post
    return {"effr": effr, "lo": lo, "hi": hi, "meetings": rows, "contracts": [{"month": f"{y}-{m:02d}", "rate": r} for (y, m), r in sorted(avg.items())]}
