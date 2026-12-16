"""Server-sent quotes. One loop asks Yahoo once for everything every open terminal is showing, then fans out changes."""
from __future__ import annotations

import asyncio
import json
import time

from . import feeds, public, sessions
from .cache import clean
from .config import BadInput, settings

FIELDS = ("last", "chg", "pct", "open", "high", "low", "volume", "time", "state", "post", "post_pct", "pre", "pre_pct", "bid", "ask")
MAX_CLIENTS, MAX_SYMBOLS, KEEPALIVE = 60, 300, 15
PER_ADDRESS, PUBLIC_SYMBOLS = 8, 1000          # public copy: streams from one address, symbols asked of Yahoo at once


class Hub:
    def __init__(self):
        self.clients: dict[str, dict] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self.wake: asyncio.Event | None = None

    def join(self, cid: str, symbols: list[str], visitor: str | None = None, address: str = "") -> dict:
        if cid not in self.clients and len(self.clients) >= MAX_CLIENTS:
            raise BadInput("too many open terminals")
        if settings.public and cid not in self.clients and sum(c["address"] == address for c in self.clients.values()) >= PER_ADDRESS:
            raise public.TooMany("too many open terminals from your address")
        c = {"symbols": set(symbols[:MAX_SYMBOLS]), "sent": {}, "q": asyncio.Queue(maxsize=50), "visitor": visitor, "address": address}
        self.clients[cid] = c
        self.wake.set()
        return c

    def watch(self, cid: str, symbols: list[str]) -> bool:
        c = self.clients.get(cid)
        if not c:
            return False
        c["symbols"] = set(symbols[:MAX_SYMBOLS])
        self.wake.set()
        return True

    def _put(self, c: dict, msg: dict) -> None:
        try:
            c["q"].put_nowait(msg)
        except asyncio.QueueFull:
            c["sent"] = {}                  # a stalled browser: drop it here and resend everything when it recovers

    def visitors(self) -> set[str]:
        return {c["visitor"] for c in list(self.clients.values()) if c["visitor"]}

    def announce(self, msg: dict) -> None:
        """Callable from any thread. On the public copy, only the visitor it belongs to sees it."""
        to = public.visitor.get()
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(lambda: [self._put(c, msg) for c in list(self.clients.values()) if c["visitor"] == to])

    def fan_out(self, r: dict) -> None:
        for c in list(self.clients.values()):
            out = {}
            for s in c["symbols"]:
                q = r["data"].get(s)
                if q:
                    v = {k: q.get(k) for k in FIELDS if q.get(k) is not None}
                    if c["sent"].get(s) != v:
                        c["sent"][s] = out[s] = v
            self._put(c, {"q": clean(out), "meta": r["meta"]})

    async def run(self) -> None:
        self.loop, self.wake = asyncio.get_running_loop(), asyncio.Event()
        while True:
            self.wake.clear()
            want = sorted(set().union(*[c["symbols"] for c in self.clients.values()])) if self.clients else []
            if settings.public:
                want = want[:PUBLIC_SYMBOLS]
            if want:
                try:
                    self.fan_out(await asyncio.to_thread(feeds.tick, want))
                except Exception as ex:
                    for c in self.clients.values():
                        self._put(c, {"q": {}, "meta": {"stale": True, "error": str(ex)[:200], "source": "yahoo quotes", "as_of": None}})
            pause = 8 if sessions.is_open(time.time()) else 20
            try:                            # a new client or a changed layout should not wait out the pause
                await asyncio.wait_for(self.wake.wait(), pause if want else None)
                await asyncio.sleep(0.4)
            except asyncio.TimeoutError:
                pass

    async def feed(self, cid: str, symbols: list[str], visitor: str | None = None, address: str = ""):
        c = self.join(cid, symbols, visitor, address)
        try:
            yield "retry: 4000\n\n"
            while True:
                try:
                    yield f"data: {json.dumps(await asyncio.wait_for(c['q'].get(), KEEPALIVE), separators=(',', ':'))}\n\n"
                except asyncio.TimeoutError:
                    yield ": still here\n\n"
        finally:
            if self.clients.get(cid) is c:
                del self.clients[cid]


hub = Hub()
