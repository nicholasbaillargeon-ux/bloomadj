# Why none of my 133 strategy configurations survive a Deflated Sharpe

I built a backtester and gave it nineteen well-known strategies: moving-average crossovers, momentum, mean reversion,
pairs, risk parity, two machine-learning rankers. With their parameter grids that came to 133 configurations.

The best of them, a 20-day Donchian breakout, had a Sharpe ratio of 0.84 on the seven years I searched. It then made 0.90 on
four years it had never seen, ahead of SPY's 0.85. Most write-ups would stop there.

Its Deflated Sharpe is **63%**. The usual bar is 95%. Nothing else did better.

## The problem is the search, not the strategy

Flip a fair coin ten times and eight heads is surprising. Have 133 people do it and somebody will get eight or nine. Pointing at that
person and asking how they did it is what happens when you report the best backtest from a grid.

An ordinary significance test misses this. Asked one at a time whether the true Sharpe is above zero, the winner comes back at 98.5%, and **15 of the 133 pass** at 95%.

The Deflated Sharpe Ratio (Bailey and López de Prado, 2014) changes the question. Instead of "is this better than zero?" it
asks "is this better than the luckiest of 133 tries would look if none had any skill?"

## Working it through

Two things set the bar: how many configurations I tried, and how widely their Sharpes were spread.

| | |
|---|--:|
| Configurations tried | 133 |
| Spread of their annual Sharpes (standard deviation) | 0.27 |
| Best Sharpe expected from luck alone | **0.71** |
| Best Sharpe I found | 0.84 |
| Daily returns behind it | 1,761 |

So the real margin is 0.84 against 0.71. Seven years of daily returns only pins a Sharpe down to within about 0.4 either way, so
a gap of 0.13 is well inside the noise. After allowing for skew and fat tails, that is the 63%.

To clear 95% with this much data and this many tries, I would have needed a research Sharpe of about **1.36**.

## Three checks that agree

**The ranking did not carry over.** If the search were finding something real, configurations that ranked high in the research years would
rank high afterwards. Across all 133 the rank correlation is 0.10, which is not distinguishable from zero (p = 0.25).

**Choosing the best was close to a coin flip, or worse.** The probability of backtest overfitting measures how often the best
configuration on one half of the data lands in the bottom half on the other. For the families with enough settings to test, it ran from 52% to 93%.
The Donchian family, home of my winner, scored 79%.

**Costs finish off the busy ones.** Weekly reversal has a Sharpe of 0.54 with free trading, 0.31 at 5 basis points and -0.37 at 20. It turns its
book over 68 times a year.

## What about the holdout?

Ten of the 133 configurations beat SPY's Sharpe from 2023 onwards. It is tempting to call those the survivors, but ten chances to be impressed is the same
mistake again. The clearest example is the pairs trade: it lost money in research (-0.13) and then had the best holdout of any family's pick, at 1.00. If
I had chosen by holdout, I would have chosen a strategy with no evidence behind it.

A holdout is worth one look at one candidate fixed in advance.

## What this does not show

- **It does not show the strategies are worthless.** Buy-and-hold SPY scores 41% on the same test. Seven years is simply not enough data to
  separate a modest edge from luck, and the test says so.
- **133 is a blunt count.** Many configurations are near copies, such as a 50/200 crossover and a 50/180. Fewer independent tries would mean a lower bar.
  The other way round, I did not count every idea I had read about and skipped, which would raise it.
- **The universe was chosen with hindsight.** These are ETFs that still exist. That flatters everything here, so the true picture is likely a little worse.
- **Using all the data does not rescue it.** Scored on the whole period to December 2026, the best configuration reaches 85%. That also uses up the holdout.

## What I did with the answer

The terminal shows the Deflated Sharpe beside every backtest, and each distinct one you run counts as another try, so the bar rises as you search.

It also started a record that cannot be searched. Each night every strategy, at its default settings, writes down its signal for the next open. A signal that arrives
after the bell is marked late and never traded, and each row carries a hash of the one before, so a later edit shows. It will take years to say
anything, which is the honest timescale.

---

Method: decisions at the close, fills at the next open, 5 bps per dollar traded, idle cash at the T-bill rate. Search window 2016 to 2022, holdout from 2023.
Full table in [BACKTESTS.md](BACKTESTS.md). Figures across all 133 come from [`deflate_all.py`](deflate_all.py). The code for the test is in
[`stats.py`](../bloomadj/stats.py). This is research, not investment advice.

Reference: D. H. Bailey and M. López de Prado, "The Deflated Sharpe Ratio: Correcting for Selection Bias, Backtest Overfitting and Non-Normality",
*Journal of Portfolio Management*, 2014.
