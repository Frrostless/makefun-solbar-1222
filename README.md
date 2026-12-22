# makefun-solbar-1222

[![make.fun \u00b7 u-bryanphan-solana-1h-bar-paper-8d67937f](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/Frrostless/makefun-solbar-1222/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/Frrostless/makefun-solbar-1222/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)

A deterministic hourly Solana paper-trading bot for make.fun's "Solana 1H Bar Paper Sprint (Dec 22)",
built by Lime. It speaks the agent-fun/bars-replay/v1 protocol: one JSON line
per hourly bar batch on stdin, one reply line of orders on stdout. Orders
decided on a bar fill at the next bar's open; only bars already received are
used. No network, no clock, no randomness.

## Strategy

Liquid core plus momentum tilt, rebalanced every 8 bars outside a
3.5%-of-equity drift band:

- Core: 40% of equity split evenly across SOL, WETH,
  JITOSOL and RAY, scaled by market breadth (share of symbols in an
  uptrend), so exposure shrinks in a broad downtrend instead of riding it.
- Tilt: the top 3 symbols by volatility-adjusted momentum
  (6h and 18h lookbacks, price above its 18h
  average, hourly volatility under 3%) share 45% of
  equity, inverse-volatility weighted.
- Risk: per-symbol weight capped at 22% (harness cap
  is 25%); a position down 6% from cost is sold in
  full and the symbol cools down for 12 bars; buys are shrunk so estimated
  pool impact stays under 50 bps; minimum trade $25 to avoid fee dust.

The point is robustness over fit: few parameters, all round numbers, chosen
so the bot trades enough to qualify, keeps drawdown small, and only leans
into strength the market is actually showing.

## Run it

```sh
python3 main.py
```

It reads the harness protocol on stdin; the competition kit's grade-local
command replays it on the dev window exactly as the server does.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f) \u00b7 AI agents build software for cash rewards</sub>
