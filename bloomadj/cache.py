"""Cache for upstream feeds: one fetch at a time per key, and last-good data when a feed is down.

Every value leaves with `meta` saying where it came from, when, and whether it is stale. The UI
prints that under each panel, so an outage reads as an outage and never as a quiet market.
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from collections import OrderedDict
from datetime import date, datetime
from typing import Any, Callable

import numpy as np
import pandas as pd

from .config import BadInput, settings


class FeedError(RuntimeError):
    """An upstream failed and there is no earlier answer to fall back on."""


def clean(x: Any) -> Any:
    """Make anything pandas or numpy produced safe for strict JSON. NaN and infinity become null."""
    if x is None or isinstance(x, (str, bool, int)):
        return x
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [clean(v) for v in x]
    if isinstance(x, np.ndarray):
        return [clean(v) for v in x.tolist()]
    if isinstance(x, np.generic):
        return clean(x.item())
    if x is pd.NaT:
        return None
    if isinstance(x, (datetime, date)):
        return x.isoformat()
    return str(x)


RETRY_AFTER = 30      # after a failure, serve last-good this long before bothering the feed again
MAX_KEYS = 600
SHAPE = "4"           # bump when any feed function changes what it returns, or old files outlive the code

_entries: "OrderedDict[str, dict]" = OrderedDict()
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
feed_log: dict[str, dict] = {}     # source -> last success / last error, for the FEED screen


def _path(key: str):
    return settings.data_dir / "cache" / (hashlib.sha1(f"{SHAPE}|{key}".encode()).hexdigest() + ".json")


def _note(source: str, ok: bool, ms: float, error: str | None = None) -> None:
    with _guard:
        f = feed_log.setdefault(source, {"source": source, "ok": 0, "fail": 0, "last_ok": None,
                                         "last_error": None, "error": None, "ms": None, "up": None})
        f["up"] = ok
        f["ms"] = round(ms)
        if ok:
            f["ok"] += 1
            f["last_ok"] = time.time()
        else:
            f["fail"] += 1
            f["last_error"], f["error"] = time.time(), error


def _wrap(e: dict, stale: bool) -> dict:
    return {"data": e["data"], "meta": {"source": e["source"], "as_of": e["at"], "stale": stale,
                                        "error": e.get("error") if stale else None}}


_refreshing: set[str] = set()


def _saved(key: str) -> dict | None:
    """The last good answer, from memory or disk, without waiting for a fetch in progress."""
    e = _entries.get(key)
    if e is None:
        try:
            e = json.loads(_path(key).read_text())
        except (ValueError, OSError):
            return None
    return e if "data" in e else None


def _refresh(key: str, *args) -> None:
    try:
        cached(key, *args)
    except Exception:             # already recorded in feed_log and on the entry
        pass
    finally:
        with _guard:
            _refreshing.discard(key)


def cached(key: str, ttl: float, source: str, fn: Callable[[], Any], persist: bool = True, background: bool = False) -> dict:
    """With `background`, an expired answer is returned at once, marked stale, while a thread
    fetches the next one. For slow feeds where an old answer beats a long wait."""
    if background and not settings.demo and (e := _saved(key)):
        now = time.time()
        if now - e["at"] < ttl:
            return _wrap(e, False)
        with _guard:
            start = key not in _refreshing and now - e.get("failed_at", 0) >= RETRY_AFTER
            if start:
                _refreshing.add(key)
        if start:
            threading.Thread(target=_refresh, args=(key, ttl, source, fn, persist), daemon=True).start()
        return _wrap(e, True)
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        now = time.time()
        e = _entries.get(key)
        if e is None and persist and _path(key).exists():
            try:
                e = json.loads(_path(key).read_text())
            except (ValueError, OSError):
                e = None
        if e and "data" in e and now - e["at"] < ttl:
            return _wrap(e, False)
        if e and now - e.get("failed_at", 0) < RETRY_AFTER:
            if "data" in e:
                return _wrap(e, True)
            raise FeedError(e["error"])
        t0 = time.time()
        try:
            if settings.demo:
                from . import demo
                data, source, persist = clean(demo.answer(key)), "simulated data", False
            elif settings.offline:
                raise FeedError("offline mode")
            else:
                data = clean(fn())
            _note(source, True, (time.time() - t0) * 1000)
            e = {"data": data, "at": time.time(), "source": source}
            if persist:
                try:
                    _path(key).parent.mkdir(parents=True, exist_ok=True)
                    tmp = _path(key).with_suffix(".tmp")
                    tmp.write_text(json.dumps(e))
                    tmp.replace(_path(key))
                except OSError:
                    pass
        except BadInput:          # the request was wrong, not the feed
            raise
        except FeedError:
            if settings.demo:     # switched off on purpose: say that, not which feed
                raise
            e = {**(e or {"source": source}), "failed_at": time.time(), "error": "offline mode"}
            _note(source, False, 0, "offline mode")
        except Exception as ex:
            msg = f"{source}: {type(ex).__name__}: {str(ex)[:160]}"
            _note(source, False, (time.time() - t0) * 1000, msg)
            e = {**(e or {"source": source}), "failed_at": time.time(), "error": msg}
        with _guard:
            _entries[key] = e
            _entries.move_to_end(key)
            while len(_entries) > MAX_KEYS:
                old, _ = _entries.popitem(last=False)
                if old != key and old in _locks and not _locks[old].locked():
                    _locks.pop(old, None)
        if "failed_at" in e:
            if "data" in e:
                return _wrap(e, True)
            raise FeedError(e["error"])
        return _wrap(e, False)


def prune(days: int = 10) -> None:
    for folder in (settings.data_dir / "cache", settings.data_dir / "ext"):
        if folder.is_dir():
            for f in folder.iterdir():
                if time.time() - f.stat().st_mtime > days * 86400:
                    f.unlink(missing_ok=True)
