# 4h strategies: 30, 60 or 98 coins? (30 November 2026)

**Decision:** Trend 4h and Breakout 4h scan 60 coins from 30 Nov 2026 (`trend.SYMBOLS = TOP30 + MORE30`).

## Which coins were added
`MORE30` is the next 30 crypto USDT perpetuals by Bybit 24h turnover on 30 Nov 2026.
- **Excluded:**
  - stablecoins
  - gold tokens (XAUT, PAXG)
  - stock, ETF and metal contracts: Bybit `symbolType` is not empty for these.
- **Entry order:** when slots are short, the original 30 (by market cap) enter first, then the
  added 30 by turnover.

**Listings on the Demo exchanges** (an exchange skips coins it does not list):

| Exchange | Added coins listed (of the first 30 by volume) |
|---|---:|
| Bybit | 30 |
| BingX | 27 |
| WEEX | 16 |

## Backtest
- **Data and period:** Bybit 1h bars, Jun 2024 – Nov 2026.
- **Strategies and slots:** Trend 4h plus Breakout 4h, each with 4 slots and exit rule C.
- **Costs:** 0.055% fee and 0.05% slippage on each fill.

| Coins | Trades/week | Total | Per trade | Max drawdown | Last 12 months | Days with a new entry |
|---|---:|---:|---:|---:|---:|---:|
| 30 | 10.0 | +345R | +0.26R | 55R | +65R | 64% |
| **60** | 10.4 | **+404R** | **+0.30R** | **43R** | **+82R** | 66% |
| 98 | 11.5 | +420R | +0.28R | 61R | +46R | 69% |

**Results by strategy, 60 coins:**
- Trend: +197R with a 20R maximum drawdown.
- Breakout: +207R with a 36R maximum drawdown.
- Every year was positive for both.

## Reading
- **Trade count:** the 8 slots are full most of the time, so more coins add few trades. They change
  which trades are taken.
- **60 coins chose better trades** than 30, with a smaller drawdown.
- **98 coins was weaker:** trend on the smaller coins fell off, and the drawdown grew.
- **Bias warning:** the added coins were picked by today's turnover. That favours coins that did
  well recently, so part of the gain may not repeat.
