# Backtest report

Generated 2026-12-15 23:00 UTC by `bloomadj-suite`. Do not edit by hand.

- Research window 2016-01-01 to 2022-12-31; holdout from there to 2026-12-14.
- 133 configurations across 19 strategies, 5 bps per dollar traded, cash earns the T-bill rate.
- With that many tries, luck alone would be expected to produce a best Sharpe of about **0.71**.
- SPY: research Sharpe 0.61, holdout Sharpe 0.85.
- Configurations that beat SPY's Sharpe in the holdout: SMA crossover, Donchian breakout, Pairs trade.
- Strategies whose deflated Sharpe clears 95%: none.
- Look-ahead audit and engine parity: all passed.

| Strategy | Tries | Best research Sharpe | Same config, holdout | Default, full period | CAGR | Max DD | Turnover/yr | DSR | PBO | Audit |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|:-:|
| Buy and hold | 1 | 0.62 | 0.85 | 0.69 | 13.8% | -33.7% | 0.1x | 41% | n/a | pass |
| 60/40 mix | 3 | 0.62 | 0.80 | 0.64 | 8.9% | -21.2% | 0.3x | 41% | n/a | pass |
| Equal weight | 3 | 0.55 | 0.62 | 0.55 | 7.8% | -21.7% | 0.4x | 34% | n/a | pass |
| SMA crossover | 15 | 0.73 | 0.90 | 0.48 | 8.9% | -33.7% | 1.0x | 52% | 63% | pass |
| MACD trend | 12 | 0.65 | 0.15 | 0.46 | 6.6% | -15.3% | 21.6x | 44% | 74% | pass |
| Donchian breakout | 9 | 0.84 | 0.90 | 0.53 | 6.7% | -15.7% | 6.0x | 63% | 79% | pass |
| Time-series momentum | 9 | 0.50 | 0.36 | 0.42 | 4.6% | -12.7% | 1.5x | 30% | 93% | pass |
| RSI dip buying | 9 | 0.44 | 0.58 | 0.36 | 4.5% | -9.7% | 17.4x | 24% | 61% | pass |
| Bollinger reversion | 9 | 0.34 | 0.67 | 0.43 | 7.3% | -28.7% | 9.2x | 17% | 52% | pass |
| Weekly reversal | 9 | 0.45 | -0.03 | 0.31 | 6.0% | -29.3% | 68.0x | 26% | 80% | pass |
| Cross-sectional momentum | 18 | 0.69 | 0.40 | 0.43 | 7.6% | -23.2% | 4.8x | 48% | 57% | pass |
| Dual momentum | 9 | 0.69 | 0.38 | 0.53 | 8.7% | -22.7% | 4.5x | 48% | 60% | pass |
| Inverse volatility | 3 | 0.50 | 0.49 | 0.47 | 6.0% | -20.9% | 0.7x | 29% | n/a | pass |
| Risk parity | 3 | 0.45 | 0.38 | 0.43 | 5.4% | -20.4% | 0.8x | 25% | n/a | pass |
| Hierarchical risk parity | 3 | 0.34 | 0.30 | 0.26 | 3.8% | -19.4% | 2.6x | 16% | n/a | pass |
| Minimum variance | 3 | 0.27 | -0.01 | 0.08 | 2.6% | -17.1% | 1.9x | 13% | n/a | pass |
| Pairs trade | 9 | -0.13 | 1.00 | -0.02 | 1.7% | -33.6% | 7.0x | 1% | 58% | pass |
| ML ranker: ridge | 3 | 0.30 | 0.24 | 0.34 | 8.0% | -40.3% | 13.8x | 19% | n/a | pass |
| ML ranker: boosted trees | 3 | 0.35 | 0.45 | 0.25 | 6.0% | -43.8% | 15.8x | 22% | n/a | pass |

## Sharpe by trading cost (default settings, full period)

| Strategy | 0 bps | 2 bps | 5 bps | 10 bps | 20 bps | 50 bps |
|---|--:|--:|--:|--:|--:|--:|
| Buy and hold | 0.69 | 0.69 | 0.69 | 0.69 | 0.69 | 0.68 |
| 60/40 mix | 0.64 | 0.64 | 0.64 | 0.64 | 0.64 | 0.63 |
| Equal weight | 0.56 | 0.56 | 0.55 | 0.55 | 0.55 | 0.54 |
| SMA crossover | 0.49 | 0.49 | 0.48 | 0.48 | 0.47 | 0.45 |
| MACD trend | 0.56 | 0.52 | 0.46 | 0.35 | 0.14 | -0.49 |
| Donchian breakout | 0.56 | 0.55 | 0.53 | 0.49 | 0.42 | 0.21 |
| Time-series momentum | 0.43 | 0.42 | 0.42 | 0.40 | 0.38 | 0.30 |
| RSI dip buying | 0.50 | 0.44 | 0.36 | 0.22 | -0.05 | -0.83 |
| Bollinger reversion | 0.47 | 0.45 | 0.43 | 0.40 | 0.33 | 0.12 |
| Weekly reversal | 0.54 | 0.45 | 0.31 | 0.08 | -0.37 | -1.68 |
| Cross-sectional momentum | 0.45 | 0.44 | 0.43 | 0.41 | 0.38 | 0.27 |
| Dual momentum | 0.55 | 0.54 | 0.53 | 0.51 | 0.48 | 0.37 |
| Inverse volatility | 0.48 | 0.48 | 0.47 | 0.47 | 0.46 | 0.44 |
| Risk parity | 0.44 | 0.43 | 0.43 | 0.42 | 0.41 | 0.38 |
| Hierarchical risk parity | 0.29 | 0.28 | 0.26 | 0.24 | 0.20 | 0.08 |
| Minimum variance | 0.10 | 0.09 | 0.08 | 0.06 | 0.03 | -0.07 |
| Pairs trade | 0.02 | 0.01 | -0.02 | -0.06 | -0.13 | -0.35 |
| ML ranker: ridge | 0.37 | 0.36 | 0.34 | 0.31 | 0.25 | 0.05 |
| ML ranker: boosted trees | 0.29 | 0.28 | 0.25 | 0.22 | 0.14 | -0.08 |

## Machine-learning rankers

- ML ranker: ridge: mean monthly rank IC 0.044 over 105 months (t = 1.3).
- ML ranker: boosted trees: mean monthly rank IC 0.032 over 105 months (t = 1.0).

## How to read this

- **DSR** is the probability that the true Sharpe is above what the luckiest of all these tries would show with no skill. Below 95% means the search has not shown an edge.
- **PBO** is how often the best research configuration lands in the bottom half out of sample. Near or above 50% means tuning added nothing.
- ETFs that exist today were chosen with hindsight, so the universe itself is mildly flattering. Taxes are not modelled.
