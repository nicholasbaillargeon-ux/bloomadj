# bloomadj

A keyboard-driven, Bloomberg-adjacent market terminal that runs on a home server. Type a ticker, a
function, or both (`AAPL GP`, `BT SMA_CROSS QQQ`) into one command line and the active pane answers.
34 functions, up to four panes, no accounts and no API keys.

Not affiliated with Bloomberg L.P. or Fincept Corporation. Data is for personal use; nothing here is investment advice.

## Run it

```bash
./deploy/install.sh          # uv sync, tests, systemd unit on port 8150
uv run bloomadj              # or in the foreground
uv run pytest                # offline: synthetic prices, no network
uv run pytest -m live        # the real upstream feeds
uv run bloomadj-suite        # re-run every backtest, rewrites docs/BACKTESTS.md
```

Settings are environment variables or a `.env` file: `BA_PORT` (8150), `BA_HOST` (0.0.0.0), `BA_LAKE_DIR`
(daily Parquet bars, `symbol=XYZ/*.parquet`), `BA_DATA_DIR` (`./data`). Without a lake, prices come from Yahoo;
the screener and heatmap need the lake. There is no login, so keep it on a private network.

## Functions

| Group | Codes |
|---|---|
| Markets | `HOME` `WEI` `FUT` `FXC` `GLCO` `CRYP` `MOST` `IMAP` `SECT` `TOP` |
| Security | `DES` `GP` `HP` `FA` `ANR` `HDS` `CN` `CF` `OMON` `OVME` |
| Macro | `GC` yield curve, `YAS` bonds, `ECO` `ERN` calendars |
| Quant | `EQS` screener, `COMP` `CORR`, `BT` backtest, `BTR` backtest report |
| Portfolio | `W` watchlist, `PORT` holdings and risk, `OPT` optimiser |
| System | `FEED` upstream status, `HELP` |

Keys: `/` command line, `Alt+1..4` pane, `Alt+Left` back, `Alt+Z` zoom, shift-click opens in the next pane.
`W US` means the ticker W rather than the function.

## Backtests

Nineteen strategies, 133 configurations: see [docs/BACKTESTS.md](docs/BACKTESTS.md). **None of them clears a 95% Deflated
Sharpe**, and the terminal says so. What makes the numbers worth reading:

- **Timing.** Decide at the close, fill at the next open. Every strategy is re-run on truncated history and must
  produce identical past signals; a test proves the audit catches a strategy that cheats.
- **Two engines.** A weight-based engine and a share-and-cash engine share no arithmetic and must agree to 1e-9.
- **Holdout.** Settings are searched on 2016-2022 and the winner is scored on 2023 onwards.
- **Luck.** The suite's search and every distinct backtest run in the UI count as tries, and the Deflated Sharpe rises to match. PBO is
  reported by combinatorially symmetric cross-validation.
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
Data: Yahoo Finance, US Treasury, Nasdaq, CNBC, MarketWatch, Seeking Alpha, Federal Reserve, ECB, SEC.
