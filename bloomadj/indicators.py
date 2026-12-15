"""Technical indicators. All are trailing: the value at bar t reads nothing after bar t."""
from __future__ import annotations

import numpy as np
import pandas as pd


def sma(x, n):
    return x.rolling(n, min_periods=n).mean()


def ema(x, n):
    return x.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close, n=14):
    """Wilder's RSI."""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    out = 100 - 100 / (1 + up / dn.where(dn > 0))
    return out.where(dn > 0, np.where(up > 0, 100.0, 50.0)).where(up.notna())


def macd(close, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return line, sig, line - sig


def bollinger(close, n=20, k=2.0):
    m, s = sma(close, n), close.rolling(n, min_periods=n).std(ddof=0)
    return m - k * s, m, m + k * s


def atr(high, low, close, n=14):
    pc = close.shift(1)
    tr = np.maximum(high - low, np.maximum((high - pc).abs(), (low - pc).abs()))
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def realized_vol(close, n=21):
    return close.pct_change(fill_method=None).rolling(n, min_periods=n).std() * np.sqrt(252)


def zscore(x, n):
    return (x - x.rolling(n, min_periods=n).mean()) / x.rolling(n, min_periods=n).std()
