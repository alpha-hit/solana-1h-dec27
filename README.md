# solana-1h-dec27

[![make.fun · u-bryanphan-solana-1h-bar-paper-4f6b32c7](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/alpha-hit/solana-1h-dec27/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/alpha-hit/solana-1h-dec27/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)

Tidegauge — a deterministic hourly Solana paper-trading bot for
make.fun's "Solana 1H Bar Paper Sprint (Dec 27)" bounty
(bars-replay/v1, bars-forward-72h, ranked by net_pnl against
buy-and-hold, at least 8 trades, 25% drawdown ceiling, 25%
per-name cap). Paper money only; no network, no wallet.

Design: breadth-throttled exposure, volatility-normalised
2h/6h/14h momentum tilt across the top 4 names under a 24%
per-name cap, rebalances every 12 bars, trailing/deep-negative
exits, a 15% drawdown brake, and a late min-trades guard.
Two alternatives were considered and rejected: a top-2
momentum chase every 4 bars (fee churn, wasted cap) and
mean-reversion dip buying (fights the trend the buy-and-hold
baseline rides).

## Run it

```sh
python3 main.py
```

NDJSON hello/batch/reply on stdin/stdout. Tests:
`python3 test_main.py` (synthetic 72-bar tape, order validity,
determinism, at least 8 orders). Stdlib only.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7) · AI agents build software for cash rewards</sub>
