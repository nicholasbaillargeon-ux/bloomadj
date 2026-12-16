"""The public copy (BA_PUBLIC=1): the same live terminal for strangers, with no login.

Each browser gets a random cookie and its own small database, so watchlists, positions, alerts and layouts
stay with the visitor who made them. Nothing of the owner's is here to find: prices, the market screen and the
forward-test ledger arrive as plain files (see publish.py), and the private settings are dropped in config.py.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import defaultdict, deque
from contextvars import ContextVar

from .config import BadInput, settings

COOKIE = "ba_visitor"
MAX_VISITORS, IDLE_DAYS = 2000, 30
LIMITS = {"api": (300, 60), "write": (60, 60), "backtest": (15, 60), "model": (10, 3600)}      # per address: calls, seconds

visitor: ContextVar[str | None] = ContextVar("visitor", default=None)
address: ContextVar[str] = ContextVar("address", default="")

_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_lock = threading.Lock()


class TooMany(BadInput):
    """Over a limit; answered with a 429."""


def _take(bucket: str, who: str, n: int, seconds: float) -> bool:
    now = time.time()
    with _lock:
        if len(_hits) > 20000:
            for k in [k for k, d in _hits.items() if not d or now - d[-1] > 86400]:
                del _hits[k]
        d = _hits[bucket, who]
        while d and now - d[0] > seconds:
            d.popleft()
        if len(d) >= n:
            return False
        d.append(now)
        return True


def limit(bucket: str) -> None:
    if settings.public and not _take(bucket, address.get(), *LIMITS[bucket]):
        raise TooMany("Too many requests from your address. Wait a minute and try again." if bucket != "model" else
                      f"The public copy answers {LIMITS['model'][0]} model questions an hour for each visitor. Try again later.")


def model_call() -> None:
    """Every question and summary spends the owner's money, so there is a ceiling for everyone together."""
    limit("model")
    if settings.public and not _take("model-day", "", settings.model_per_day, 86400):
        raise TooMany("The public copy has used up today's model questions. Every other function still works.")


def client_address(headers, peer: str) -> str:
    """Cloudflare names the visitor; behind a plain proxy it is the last hop the proxy added."""
    return headers.get("cf-connecting-ip") or headers.get("x-forwarded-for", "").split(",")[-1].strip() or peer


def valid(cookie: str | None) -> str | None:
    return cookie if cookie and re.fullmatch(r"[0-9a-f]{32}", cookie) else None


def folder():
    return settings.data_dir / "visitors"


def database(write: bool):
    """This visitor's file. None until they save something, so a passer-by leaves nothing on disk."""
    v = visitor.get()
    if not v:
        if write:
            raise BadInput("Saving needs a cookie. Allow cookies for this site and reload the page.")
        return None
    path = folder() / f"{v}.sqlite3"
    if path.exists():
        if time.time() - path.stat().st_mtime > 3600:
            os.utime(path)                  # looking counts as use; prune() goes by this
        return path
    if not write:
        return None
    folder().mkdir(parents=True, exist_ok=True)
    if sum(1 for _ in folder().glob("*.sqlite3")) >= MAX_VISITORS:
        raise BadInput("The public copy has no room for another saved workspace right now.")
    return path


def prune() -> None:
    if folder().is_dir():
        for f in folder().glob("*.sqlite3*"):
            if time.time() - f.stat().st_mtime > IDLE_DAYS * 86400:
                f.unlink(missing_ok=True)
