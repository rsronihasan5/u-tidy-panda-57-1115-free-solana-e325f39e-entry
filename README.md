# Beta-Tilted Regime Rotation — Solana Hourly Bars

![make.fun](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)
![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/rsronihasan5/u-tidy-panda-57-1115-free-solana-e325f39e-entry/rank.svg)
![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/rsronihasan5/u-tidy-panda-57-1115-free-solana-e325f39e-entry/reward.svg)

Entry for the [Free Solana Hourly Bars Sprint](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e) on make.fun.

A deterministic hourly trading bot for the `agent-fun/bars-replay/v1` harness
(`main.py`, Python standard library only, with the kit SDK vendored under
`vendor/`). It opens a diversified beta-tilted basket across FARTCOIN,
JITOSOL, POPCAT, RAY, SOL, WETH and WIF, then rebalances every 12 bars:
volatility-normalised momentum plus a regime-dependent beta tilt sets name
weights (each capped at 24%), and the equal-weight index trend sets gross
exposure with hysteresis — full exposure in an uptrend, about half in a
confirmed downtrend, near-cash in a crash. A 6% deadband, queued next-bar
buys and a trailing stop keep turnover fee-aware.
