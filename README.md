# bloomadj

[![tests](https://github.com/nicholasbaillargeon-ux/bloomadj/actions/workflows/ci.yml/badge.svg)](https://github.com/nicholasbaillargeon-ux/bloomadj/actions/workflows/ci.yml)
**[Try the demo](https://nick.baillargeon.dev/terminal/)** (live data, no login) ·
**[Why none of my 133 strategy configurations survive a Deflated Sharpe](docs/deflated-sharpe.md)**

![Typing commands into the terminal](docs/demo.gif)

A keyboard-driven, Bloomberg-adjacent market terminal that runs on a home server. Type a ticker, a
function, or both (`AAPL GP`, `BT SMA_CROSS QQQ`) into one command line and the active pane answers.
41 functions, up to six panes. No data accounts or API keys; a language model key is optional and only used for questions and filing summaries.

Not affiliated with Bloomberg L.P. or Fincept Corporation. Data is for personal use; nothing here is investment advice.

## Run it

```bash
./deploy/install.sh          # uv sync, tests, systemd unit on 127.0.0.1:8151
./deploy/caddy.sh HOST CERT KEY   # then Caddy in front: TLS and a password on port 8150
uv run bloomadj              # or in the foreground
uv run pytest                # offline: synthetic prices, no network
uv run pytest -m live        # the real upstream feeds
uv run bloomadj-suite        # re-run every backtest, rewrites docs/BACKTESTS.md
```

Settings are environment variables or a `.env` file; [.env.example](.env.example) lists the optional ones. `BA_PORT` (8150), `BA_HOST`
(127.0.0.1), `BA_LAKE_DIR` (daily Parquet bars, `symbol=XYZ/*.parquet`), `BA_DATA_DIR` (`./data`). Without a lake, prices come from Yahoo;
the screener and heatmap need the lake.

**The app has no login of its own.** It listens on loopback only, and `deploy/caddy.sh` puts the password in front. Do not set `BA_HOST=0.0.0.0`
on a network you do not control.

### A public copy

`BA_PUBLIC=1` runs the same live terminal for strangers. Each browser gets its own watchlist, portfolio, alerts and layouts, deleted after
30 days unused; phone push and the outside paper account are off. Requests are limited per address, and model questions also per day
(`BA_MODEL_PER_DAY`, 60). `python -m bloomadj.publish FOLDER` writes the market screen, backtest report and forward-test ledger it reads from
`BA_SHARED_DIR`, and nothing from your own workspace. `BA_DEMO=1` is the offline alternative: simulated prices and invented companies.

## Functions

| Group | Codes |
|---|---|
| Markets | `HOME` `WEI` `FUT` `FXC` `GLCO` `CRYP` `MOST` `IMAP` `SECT` `TOP` |
| Security | `DES` `GP` `HP` `FA` `ANR` `HDS` `CN` `CF` filings and what changed, `RV` peers, `OMON` `OVME` |
| Macro | `GC` yield curve, `WIRP` Fed odds, `YAS` bonds, `ECO` `ERN` calendars |
| Quant | `EQS` screener, `COMP` `CORR`, `BT` backtest, `BTR` backtest report, `LIVE` forward test |
| Portfolio | `W` watchlist, `PORT` holdings and risk, `OPT` optimiser, `ALRT` alerts |
| System | `ASK` plain-English questions, `LAYT` saved layouts, `FEED` upstream status, `HELP` |

Keys: `/` command line, `Alt+1..6` pane, `Alt+Left` back, `Alt+Z` zoom, shift-click opens in the next pane.
`W US` means the ticker W rather than the function. Click ∞ in a title bar to link panes: they then follow one security.
Every table has a CSV button in its header.

### Asking questions

`why is NVDA down today?` goes to `ASK`. The model can only answer by calling the terminal's own panels, and every figure carries the number of
the panel it came from; click it to open that panel. The server then looks each figure up in the cited data and marks any it cannot find.
Your holdings are not among the tools, so they are never sent to the model. Set `BA_LLM_BASE_URL`, `BA_LLM_API_KEY` and `BA_LLM_MODELS`
(any OpenAI-compatible endpoint that supports tool calls).

### Alerts

Price, percent move, RSI, or a new name on a screen, checked every minute by the server. Phone push goes through [ntfy](https://ntfy.sh): set
`BA_NTFY_TOPIC` to something long and random and subscribe to it in the app.

### From Python

```python
import bloomadj
bloomadj.connect("https://terminal.example.lan:8150", "user", "password")
bloomadj.get("NVDA FA")            # tables come back as DataFrames
bloomadj.get("SPY GP 5Y")["close"]
bloomadj.get("BT SMA_CROSS QQQ", start="2018-01-01")["curve"]
```

## Backtests

Nineteen strategies, 133 configurations: see [docs/BACKTESTS.md](docs/BACKTESTS.md). **None of them clears a 95% Deflated
Sharpe**, and the terminal says so. What makes the numbers worth reading:

- **Timing.** Decide at the close, fill at the next open. Every strategy is re-run on truncated history and must
  produce identical past signals; a test proves the audit catches a strategy that cheats.
- **Two engines.** A weight-based engine and a share-and-cash engine share no arithmetic and must agree to 1e-9.
- **Holdout.** Settings are searched on 2016-2022 and the winner is scored on 2023 onwards.
- **Luck.** The suite's search and every distinct backtest run in the UI count as tries, and the Deflated Sharpe rises to match. PBO is
  reported by combinatorially symmetric cross-validation.
- **Forward test.** `LIVE` records each strategy's signal before the next open in a hash-chained ledger. Late signals are kept, marked, and never
  traded. There is no back-fill, so this record starts empty and cannot be curve-fit.
- **Cost and cash.** 5 bps per dollar traded by default, idle cash earns the 13-week T-bill, shorts pay a borrow fee.

Known limits: the ETF universe was picked with hindsight, single-stock tests carry survivorship bias (the UI warns), taxes are not
modelled, and the lake holds only listed symbols.

## When a feed fails

Each panel footer names its source and time. A dead feed shows last-good data marked `STALE`, or an error, never an empty table.
Quotes fall back to the lake's last close. Failures back off for 30 seconds.

## Where the ideas came from

- [FinceptTerminal](https://github.com/Fincept-Corporation/FinceptTerminal) (AGPL-3.0): which screens a terminal needs. **No code was copied.**
- [Machine Learning for Trading, 3rd ed.](https://github.com/stefan-jansen/machine-learning-for-trading) (MIT): the research/holdout boundary,
  purged walk-forward fitting, ETF momentum features, allocators, cost sweeps, DSR. Reimplemented here.
- [awesome-quant](https://github.com/wilsonfreitas/awesome-quant): the map of libraries for pricing, indicators and risk.

Bundled: TradingView Lightweight Charts (Apache-2.0) and IBM Plex (SIL OFL, `bloomadj/static/fonts/OFL.txt`).
Data: Yahoo Finance, CBOT futures, New York Fed, US Treasury, Nasdaq, CNBC, MarketWatch, Seeking Alpha, Federal Reserve, ECB, SEC.
