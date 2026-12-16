"""Run every strategy through the same protocol and write down what happened.

  1. Parameters are searched on the research window only (to 2022).
  2. The single best configuration per strategy is then scored once on the holdout (2023 on).
  3. Its Sharpe is deflated by the number of configurations tried across the *whole* suite.
  4. PBO asks whether picking the best in-sample configuration carries any information at all.
  5. Each strategy must also pass a look-ahead audit and match the share-count engine.

The holdout has been looked at by whoever reads the output. It is evidence, not a licence to iterate.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import stats as st
from .backtest import bench_returns, simulate
from .cache import clean
from .config import ROOT, BadInput, settings
from .engine import Costs, run, run_shares
from .lake import panel, risk_free
from .strategies import REGISTRY, audit_lookahead

START, SPLIT, COST = "2016-01-01", "2022-12-31", 5.0
COSTS = [0, 2, 5, 10, 20, 50]


def _window(res, a=None, b=None):
    r, rf = res.returns.iloc[1:].loc[a:b], res.rf.iloc[1:].loc[a:b]
    return st.summary(r, rf, bench_returns(res.equity.index).iloc[1:].loc[a:b]) if len(r) > 60 else None


def run_one(s, log) -> dict:
    t0 = time.time()
    p = panel(s.symbols)
    rf, _ = risk_free(p.index)
    default = s.resolve(None)
    grid = s.grid()
    if default not in grid:
        grid.append(default)
    trials = []
    for q in grid:
        try:
            tg = s.fn(p, q)
            res = simulate(s, p, q, Costs(trade_bps=COST), START, None, rf, tg)
        except BadInput:
            continue
        ins = (res.returns - res.rf).iloc[1:].loc[:SPLIT]
        trials.append({"q": q, "tg": tg, "res": res, "is_x": ins, "is": st.sharpe(ins.to_numpy())})
    base = next(t for t in trials if t["q"] == default)
    best = max(trials, key=lambda t: t["is"])
    M = pd.concat([t["is_x"] for t in trials], axis=1).dropna()
    hold = (best["res"].returns - best["res"].rf).loc[pd.Timestamp(SPLIT) + pd.Timedelta(days=1):]
    parity = float((run(p.open, p.close, base["tg"], rf).equity - run_shares(p.open, p.close, base["tg"], rf)).abs().max())
    look = audit_lookahead(s, p, default)
    eq = base["res"].equity
    step = max(len(eq) // 260, 1)
    out = {
        "id": s.id, "name": s.name, "family": s.family, "source": s.source, "symbols": s.symbols, "n_trials": len(trials),
        "default": {"params": default, "full": _window(base["res"]) | st.trading(base["res"]), "is": _window(base["res"], None, SPLIT),
                    "oos": _window(base["res"], pd.Timestamp(SPLIT) + pd.Timedelta(days=1))},
        "best": {"params": best["q"], "is_sharpe": best["is"], "oos": _window(best["res"], pd.Timestamp(SPLIT) + pd.Timedelta(days=1))},
        "pbo": st.pbo(M.to_numpy()) if M.shape[1] >= 4 else None,
        "costs": [{"bps": b, "sharpe": st.summary(*(lambda r: (r.returns.iloc[1:], r.rf.iloc[1:]))(
            simulate(s, p, default, Costs(trade_bps=b), START, None, rf, base["tg"])))["sharpe"]} for b in COSTS],
        "surface": [{"params": t["q"], "is": t["is"], "oos": st.sharpe((t["res"].returns - t["res"].rf).loc[pd.Timestamp(SPLIT) + pd.Timedelta(days=1):].to_numpy())}
                    for t in trials],
        "curve": {"dates": [d.strftime("%Y-%m-%d") for d in eq.index[::step]], "equity": eq.iloc[::step].round(4).tolist()},
        "checks": {"lookahead": look, "parity": parity, "passed": look == 0 and parity < 1e-9},
        "_hold": hold.to_numpy(), "_is": best["is_x"].to_numpy(), "_trials": [t["is"] / np.sqrt(252) for t in trials],
    }
    if s.family == "Machine learning":
        from .ml import information_coefficient
        out["ic"] = information_coefficient(p, "ridge" if s.id == "ml_ridge" else "gbm", default["horizon"])
    log(f"  {s.name:28} {len(trials):3} trials  research {best['is']:5.2f}  holdout "
        f"{(out['best']['oos'] or {}).get('sharpe', float('nan')):5.2f}  parity {parity:.0e}  look-ahead {look:.0e}  {time.time() - t0:4.1f}s")
    return out


def run_suite(log=print) -> dict:
    t0 = time.time()
    rows = [run_one(s, log) for s in REGISTRY.values()]
    pool = [x for r in rows for x in r.pop("_trials")]
    bar = st.expected_max_sharpe(pool) * np.sqrt(252)
    for r in rows:
        ins, hold = r.pop("_is"), r.pop("_hold")
        r["dsr"] = st.dsr(ins, pool)                # did the search find more than luck would?
        r["holdout_psr"] = st.psr(hold)             # one untouched look, so no deflation applies
    spy = panel(["SPY"])
    b = bench_returns(spy.index).loc[START:]
    rf = risk_free(b.index)[0] / 252
    cut = pd.Timestamp(SPLIT) + pd.Timedelta(days=1)
    beq = (1 + b).cumprod()
    step = max(len(beq) // 260, 1)
    bench = {"full": st.summary(b, rf), "is": st.summary(b.loc[:SPLIT], rf), "oos": st.summary(b.loc[cut:], rf),
             "curve": {"dates": [d.strftime("%Y-%m-%d") for d in beq.index[::step]], "equity": beq.iloc[::step].round(4).tolist()}}
    beat = [r["name"] for r in rows if r["id"] != "buy_hold" and r["best"]["oos"] and r["best"]["oos"]["sharpe"] > bench["oos"]["sharpe"]]
    return {"generated": datetime.now(timezone.utc).isoformat(), "start": START, "split": SPLIT, "end": spy.index[-1], "cost_bps": COST,
            "total_trials": len(pool), "trial_sharpes_daily": pool, "luck_bar": bar, "bench": bench, "beat_spy_holdout": beat,
            "survivors": [r["name"] for r in rows if r["dsr"] is not None and r["dsr"] > 0.95], "all_checks_passed": all(r["checks"]["passed"] for r in rows),
            "seconds": round(time.time() - t0, 1), "strategies": rows}


def markdown(d: dict) -> str:
    n = lambda x, f="{:.2f}": f.format(x) if x is not None and x == x else "n/a"
    o = [f"# Backtest report\n\nGenerated {d['generated'][:16].replace('T', ' ')} UTC by `bloomadj-suite`. Do not edit by hand.\n",
         f"- Research window {d['start']} to {d['split']}; holdout from there to {str(d['end'])[:10]}.",
         f"- {d['total_trials']} configurations across {len(d['strategies'])} strategies, {d['cost_bps']:g} bps per dollar traded, cash earns the T-bill rate.",
         f"- With that many tries, luck alone would be expected to produce a best Sharpe of about **{d['luck_bar']:.2f}**.",
         f"- SPY: research Sharpe {n(d['bench']['is']['sharpe'])}, holdout Sharpe {n(d['bench']['oos']['sharpe'])}.",
         f"- Configurations that beat SPY's Sharpe in the holdout: {', '.join(d['beat_spy_holdout']) or 'none'}.",
         f"- Strategies whose deflated Sharpe clears 95%: {', '.join(d['survivors']) or 'none'}.",
         f"- Look-ahead audit and engine parity: {'all passed' if d['all_checks_passed'] else 'FAILURES, see table'}.\n",
         "| Strategy | Tries | Best research Sharpe | Same config, holdout | Default, full period | CAGR | Max DD | Turnover/yr | DSR | PBO | Audit |",
         "|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|:-:|"]
    for r in d["strategies"]:
        f = r["default"]["full"]
        o.append(f"| {r['name']} | {r['n_trials']} | {n(r['best']['is_sharpe'])} | {n((r['best']['oos'] or {}).get('sharpe'))} | {n(f['sharpe'])} | {n(f['cagr'], '{:.1%}')} | "
                 f"{n(f['max_dd'], '{:.1%}')} | {n(f['turnover_yr'], '{:.1f}x')} | {n(r['dsr'], '{:.0%}')} | {n(r['pbo'], '{:.0%}')} | {'pass' if r['checks']['passed'] else 'FAIL'} |")
    o += ["\n## Sharpe by trading cost (default settings, full period)\n", "| Strategy | " + " | ".join(f"{c} bps" for c in COSTS) + " |", "|---|" + "--:|" * len(COSTS)]
    o += [f"| {r['name']} | " + " | ".join(n(c["sharpe"]) for c in r["costs"]) + " |" for r in d["strategies"]]
    ics = [r for r in d["strategies"] if r.get("ic")]
    o += ["\n## Machine-learning rankers\n"] + [f"- {r['name']}: mean monthly rank IC {n(r['ic']['mean'], '{:.3f}')} over {r['ic']['n']} months (t = {n(r['ic']['t'], '{:.1f}')})." for r in ics]
    o += ["\n## How to read this\n",
          "- **DSR** is the probability that the true Sharpe is above what the luckiest of all these tries would show with no skill. Below 95% means the search has not shown an edge.",
          "- **PBO** is how often the best research configuration lands in the bottom half out of sample. Near or above 50% means tuning added nothing.",
          "- ETFs that exist today were chosen with hindsight, so the universe itself is mildly flattering. Taxes are not modelled."]
    return "\n".join(o) + "\n"


def path():
    return settings.shared_dir / "suite.json"


def main() -> None:
    d = clean(run_suite())
    path().parent.mkdir(parents=True, exist_ok=True)
    path().write_text(json.dumps(d))
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "BACKTESTS.md").write_text(markdown(d))
    print(f"\n{d['total_trials']} configurations in {d['seconds']}s; luck bar {d['luck_bar']:.2f}; SPY holdout {d['bench']['oos']['sharpe']:.2f}")
    print("beat SPY in holdout:", ", ".join(d["beat_spy_holdout"]) or "none", "| DSR > 95%:", ", ".join(d["survivors"]) or "none")
    if not d["all_checks_passed"]:
        sys.exit("a strategy failed its look-ahead or parity check")


if __name__ == "__main__":
    main()
