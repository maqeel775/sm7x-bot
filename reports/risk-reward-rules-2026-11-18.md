# Risk-based exits: experimental testnet trial

User authorized trying the new rules on 18 November 2026. `risk_reward_v1`
applies to new testnet entries only. Existing positions keep their saved legacy
exits. Maximum two positions, 3-minute cross entry strategy, 0.05% equity risk
budget, and two-hour time limit remain unchanged.

## Rules implemented

- Structural stop outside the last five closed signal candles' extreme by
  0.1 ATR, also respecting the existing 1 ATR and 0.4% floors.
- Size from the existing dollar risk budget, fees and execution allowance;
  a wider stop reduces quantity. No increase in leverage or risk percentage.
- Fixed exchange TP targets **1.5 times estimated stop cost after modeled
  fees and allowances**. This differs from the earlier gross-price 1.5R test.
- Reject entries when that target exceeds the previous 20 completed hourly
  candles' high for longs or low for shorts. This is a simple target-space
  proxy, not proof that price will reach the target or an exhaustive map of
  intervening support/resistance.
- Trailing activates after price covers one estimated risk unit of net profit.
  Distance: 0.75 ATR capped at half estimated unit risk, with a 0.05% floor,
  rounded to the exchange tick. Fixed TP is retained.
- Save policy/ATR/original stop/cost assumptions with each trade. Recalculate
  targets from actual fills without moving the original SL farther away;
  do not repeatedly reset unchanged exchange trailing orders.
- If trailing setup fails, retain fixed TP/SL. Mainnet entries with this policy
  are explicitly rejected. Small modeled costs are not guaranteed realized
  costs; gaps/slippage/funding can exceed allowances.

The API and dashboard now identify the new rules and correctly describe TP
as a fixed target for new entries. The existing table already distinguishes
legacy floating targets from actual TP.

## Screening results

Same five mainnet perpetuals, 56 days, four separate 14-day windows, fixed
2.50 USDT planned risk, max two positions, 120-minute holding limit, fees,
historical funding, and base/stress slippage. These periods were already
inspected in earlier research; this is exploratory, not unseen validation.

Latest window, 3–17 November UTC, adverse OHLC sequencing and 0.02% slippage
per leg:

| Rule | Trades | Average win | Average loss | Net USDT |
|---|---:|---:|---:|---:|
| Legacy tight trail, corrected replay | 253 | 0.28 | -1.81 | -144.37 |
| New risk-based exits + room filter | 90 | 1.74 | -1.79 | -40.92 |

For the new rules, latest-window win rate was 37.78%, profit factor 0.591,
and net per trade -0.4547 USDT. Thirty trades hit the two-hour time exit.
Actual average wins remain below the planned TP reward because trailing/time
exits can close before that target. At 0.05% slippage per leg, net was -58.06.

Across all 56 days, the new rules produced 283 trades, average win 1.68,
average loss -1.74, and net **-182.34 USDT**. Legacy produced 965 trades and
-556.63 USDT. New-rule average net per trade was about -0.644 USDT versus
-0.577 for legacy: reduced total loss was accompanied by substantially fewer
trades, and does not establish better expectancy across the full sample.

**This is not a profitable replacement established by backtesting.** It is an
explicitly requested testnet experiment in larger winners and fewer entries.
Do not use these results to enable real-money trading or claim an 80–85%
win rate. Forward testnet results should be grouped by saved policy version
so legacy exits do not contaminate the comparison.

The replay shares the live exit planner but approximates exchange tick rounding
with a tiny tick, performs the room gate at simulated fill rather than the live
signal price, and cannot reproduce fills, intrabar ordering or the running
50-symbol testnet market. Funding mark prices are approximated. The original
research report documents a corrected intrabar gap-handling bug; compare the
regenerated baseline, not the old -171.15 figure.

## Verification and operations

Run from `backend`:

```sh
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m app.bot.risk_reward_research
```

Results: `risk-reward-research.json`. Tests cover fee-aware long/short targets,
risk sizing, structural-stop sizing, room rejection before orders, retained TP,
actual-fill recalculation, trailing failures, restart idempotence, legacy
position compatibility, and rejection of mainnet use. Frontend build is checked.

Set `BOT_EXIT_POLICY=risk_reward_v1` in the ignored deployment environment and
deploy the new code to enable new testnet entries. Set it back to `legacy` to
revert new entries while retaining this code for already-open versioned trades.
Avoid rolling back to pre-policy code while such trades remain open.

Bybit supports exchange-held TP, SL and trailing settings; zero TP cancels TP,
which this policy deliberately avoids. [Bybit trading-stop API](https://bybit-exchange.github.io/docs/v5/position/trading-stop)
