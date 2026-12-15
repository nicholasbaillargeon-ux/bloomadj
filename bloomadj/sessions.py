"""NYSE trading days from rules, so there is no table to go stale. Early closes still count as sessions."""
from __future__ import annotations

from functools import lru_cache
from zoneinfo import ZoneInfo

import pandas as pd
from pandas.tseries.holiday import (AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr, USMemorialDay,
                                    USPresidentsDay, USThanksgivingDay, nearest_workday)

NY = ZoneInfo("America/New_York")


class _NYSE(AbstractHolidayCalendar):
    rules = [Holiday("New Year", month=1, day=1, observance=lambda d: d + pd.Timedelta(days=1) if d.weekday() == 6 else d),   # a Saturday is not moved
             USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay, Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
             Holiday("Independence Day", month=7, day=4, observance=nearest_workday), USLaborDay, USThanksgivingDay,
             Holiday("Christmas", month=12, day=25, observance=nearest_workday)]


@lru_cache(8)
def _holidays(year: int) -> frozenset:
    return frozenset(_NYSE().holidays(f"{year - 1}-12-01", f"{year + 1}-01-31"))


def is_session(d) -> bool:
    d = pd.Timestamp(d).normalize()
    return d.weekday() < 5 and d not in _holidays(d.year)


def next_session(d) -> pd.Timestamp:
    d = pd.Timestamp(d).normalize() + pd.Timedelta(days=1)
    while not is_session(d):
        d += pd.Timedelta(days=1)
    return d


def open_after(bar) -> float:
    """Epoch of the first opening bell after a daily bar: when an order decided on that bar would fill."""
    return (next_session(bar) + pd.Timedelta(hours=9, minutes=30)).tz_localize(NY).timestamp()


def upcoming_open(now: float) -> float:
    d = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(NY).tz_localize(None).normalize() - pd.Timedelta(days=1)
    n = open_after(d)
    return n if n > now else open_after(d + pd.Timedelta(days=1))


def is_open(now: float) -> bool:
    t = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(NY)
    return is_session(t.tz_localize(None)) and 570 <= t.hour * 60 + t.minute < 960
