"""Terminal commands from Python: `bloomadj.get("NVDA FA")` returns pandas objects.

    import bloomadj
    bloomadj.connect("https://your-server:8150", "user", "password")     # or BA_URL, BA_USER, BA_PASSWORD
    bloomadj.get("NVDA GP 5Y")          # DataFrame of bars and indicators
    bloomadj.get("NVDA FA")             # {"income": ..., "balance": ..., "cash": ...}
    bloomadj.get("BT SMA_CROSS QQQ")    # {"stats": ..., "curve": ..., "evidence": ...}

Every result carries where it came from in `.attrs["meta"]` (dicts: the "meta" key).
"""
from __future__ import annotations

import os
from urllib.parse import quote, urlencode

_conn: dict = {}


class TerminalError(RuntimeError):
    """The terminal refused the request or a feed is down; the message is the one shown on screen."""


def connect(url: str | None = None, user: str | None = None, password: str | None = None, verify: bool | str = True) -> None:
    _conn.clear()
    _conn.update(url=(url or os.environ.get("BA_URL", "http://127.0.0.1:8151")).rstrip("/"), verify=verify,
                 auth=(user or os.environ.get("BA_USER", ""), password or os.environ.get("BA_PASSWORD", "")))


def _call(path: str, json=None, **params) -> dict:
    import httpx
    if not _conn:
        connect()
    auth = _conn["auth"] if _conn["auth"][0] else None
    q = {k: v for k, v in params.items() if v not in (None, "")}
    r = httpx.request("POST" if json is not None else "GET", f"{_conn['url']}/api/{path}" + ("?" + urlencode(q) if q else ""), json=json, auth=auth, verify=_conn["verify"], timeout=180)
    if r.status_code == 401:
        raise TerminalError("login refused; pass a user and password to bloomadj.connect()")
    try:
        j = r.json()
    except ValueError:
        raise TerminalError(f"the server answered {r.status_code}") from None
    if r.status_code >= 400:
        raise TerminalError(j.get("error", f"the server answered {r.status_code}"))
    return j


def _frame(rows, meta, index=None):
    import pandas as pd
    d = pd.DataFrame(rows)
    if index and index in d:
        if index in ("time", "date"):
            d[index] = pd.to_datetime(d[index], unit="s" if d[index].dtype.kind in "if" else None)
        d = d.set_index(index)
    d.attrs["meta"] = meta
    return d


BOARDS, SEC = {"WEI", "FUT", "FXC", "GLCO", "CRYP"}, {"DES", "GP", "HP", "FA", "ANR", "HDS", "CN", "CF", "OMON", "RV"}
WHOLE = {"SECT": "sectors", "TOP": "news", "ECO": "calendar/eco", "ERN": "calendar/ern", "W": "watch", "IMAP": "heatmap"}


def get(command: str, **options):
    """Run one terminal command. Options go to the endpoint, such as quarterly=True or expiry="2027-01-15"."""
    import pandas as pd
    t = command.strip().upper().split()
    if not t:
        raise ValueError("empty command")
    if len(t) > 1 and t[1] in SEC:
        sym, fn, args = t[0], t[1], t[2:]
    elif t[0] in SEC:
        fn, sym, args = t[0], (t[1] if len(t) > 1 else ""), t[2:]
        if not sym:
            raise ValueError(f"{fn} needs a symbol, such as 'AAPL {fn}'")
    elif len(t) == 1 and t[0] not in BOARDS | set(WHOLE) | {"MOST", "EQS", "CORR", "COMP", "OPT", "GC", "WIRP", "PORT", "BT", "BTR", "LIVE", "ASK"}:
        sym, fn, args = t[0], "DES", []
    else:
        fn, sym, args = t[0], "", t[1:]
    s = quote(sym, safe="")
    if fn in BOARDS:
        r = _call("board/" + fn)
        return _frame([{**x, "group": g["name"]} for g in r["data"]["groups"] for x in g["rows"]], r["meta"], "symbol")
    if fn in WHOLE:
        r = _call(WHOLE[fn], **options)
        return _frame(r["data"]["items"] if fn == "TOP" else r["data"], r["meta"], "symbol" if fn in ("SECT", "W", "IMAP") else None)
    if fn == "DES":
        q = _call("quotes", symbols=sym)
        if not q["data"]:
            raise TerminalError(f"no quote for {sym}")
        out = next(iter(q["data"].values()))
        try:
            out = {**_call(f"company/{s}/profile")["data"], **out}
        except TerminalError:
            pass                            # indices and currencies have no profile
        x = pd.Series(out, name=sym)
        x.attrs["meta"] = q["meta"]
        return x
    if fn in ("GP", "HP"):
        r = _call(f"bars/{s}", span=args[0] if args else options.pop("span", "1Y"), **({"adjusted": "false"} if fn == "HP" else {}), **options)
        d = _frame(r["data"]["bars"], r["meta"], "time")
        if fn == "GP":
            for k, v in r["data"]["overlays"].items():
                d[k] = v
        return d
    if fn == "FA":
        r = _call(f"company/{s}/financials", **options)
        return {k: pd.DataFrame({x["label"]: x["values"] for x in v["rows"]}, index=pd.to_datetime(v["periods"])).T for k, v in r["data"].items()} | {"meta": r["meta"]}
    if fn in ("ANR", "HDS"):
        r = _call(f"company/{s}/" + {"ANR": "analysts", "HDS": "holders"}[fn])
        return {k: pd.DataFrame(v) if isinstance(v, list) else pd.Series(v, dtype=object) for k, v in r["data"].items()} | {"meta": r["meta"]}
    if fn in ("CN", "CF"):
        r = _call(f"company/{s}/" + {"CN": "news", "CF": "filings"}[fn])
        return _frame(r["data"]["items"] if fn == "CN" else r["data"], r["meta"])
    if fn == "OMON":
        r = _call(f"company/{s}/options", expiry=args[0] if args else options.get("expiry"))
        d = _frame([{"strike": x["strike"], **{f"{side}_{k}": v for side in ("call", "put") for k, v in (x[side] or {}).items()}} for x in r["data"]["rows"]], r["meta"], "strike")
        d.attrs.update({k: v for k, v in r["data"].items() if k not in ("rows", "expiries")})
        return d
    if fn == "RV":
        r = _call(f"peers/{s}", symbols=",".join(args))
        d = _frame(r["data"]["rows"], r["meta"], "symbol")
        d.attrs["median"] = r["data"]["median"]
        return d
    if fn == "MOST":
        r = _call("movers/" + (args[0].lower() if args else "gainers"))
        return _frame(r["data"], r["meta"], "symbol")
    if fn == "EQS":
        r = _call("screen", rules=",".join(args).lower() or "mcap>10000000000", **options)
        return _frame(r["data"]["rows"], r["meta"], "symbol")
    if fn == "CORR":
        r = _call("corr", symbols=",".join(args), **options)
        return _frame(r["data"]["matrix"], r["meta"]).set_axis(r["data"]["symbols"]).set_axis(r["data"]["symbols"], axis=1)
    if fn == "COMP":
        r = _call("compare", symbols=",".join(args), **options)
        return {"stats": pd.DataFrame(r["data"]["stats"]).T, "returns": pd.DataFrame(r["data"]["series"], index=pd.to_datetime(r["data"]["dates"])), "meta": r["meta"]}
    if fn == "OPT":
        r = _call("optimise", symbols=",".join(args), **options)
        return _frame([{"method": m["name"], **m["weights"]} for m in r["data"]["methods"]], r["meta"], "method")
    if fn == "GC":
        r = _call("treasury")
        return _frame([dict(zip(c["tenors"], c["yields"])) for c in r["data"]["curves"]], r["meta"]).set_axis([c["date"] for c in r["data"]["curves"]]).T
    if fn == "WIRP":
        r = _call("wirp")
        d = _frame([{k: v for k, v in m.items() if k != "ranges"} for m in r["data"]["meetings"]], r["meta"], "date")
        d.attrs.update({k: r["data"][k] for k in ("effr", "lo", "hi")})
        return d
    if fn == "PORT":
        r = _call("portfolio")
        d = _frame(r["data"]["positions"], r["meta"], "symbol")
        d.attrs["risk"] = r["data"]["risk"]
        return d
    if fn == "BT":
        r = _call("backtest", json={"strategy": args[0].lower() if args else "dual_momentum", "symbols": args[1:] or None, **options})
        x = r["data"]
        return {"stats": pd.Series(x["stats"]), "curve": pd.DataFrame({"equity": x["equity"], "spy": x["bench"], "drawdown": x["drawdown"]}, index=pd.to_datetime(x["dates"])), "evidence": pd.Series(x["evidence"]), "meta": r["meta"]}
    if fn == "BTR":
        r = _call("suite")
        return _frame([{"id": x["id"], "name": x["name"], "research": x["best"]["is_sharpe"], "holdout": (x["best"]["oos"] or {}).get("sharpe"), "dsr": x["dsr"], "pbo": x["pbo"]} for x in r["data"]["strategies"]], r["meta"], "id")
    if fn == "LIVE":
        r = _call("live")
        return _frame([{k: v for k, v in x.items() if k not in ("dates", "equity", "spy")} for x in r["data"]["strategies"]], r["meta"], "id")
    raise ValueError(f"'{fn}' has no Python form")
