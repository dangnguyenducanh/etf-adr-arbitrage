# etf-adr-arbitrage

A small electronic exchange and a trading bot that makes markets in a bond and arbitrages an ADR and an ETF on it.

## 1. Project Introduction

I built a small electronic exchange and a trading bot that runs on it. The exchange has price-time-priority
order books, position limits and conversion fees. The bot makes markets in a bond, pairs an ADR with its
common stock, and trades an ETF against its basket. It is a rebuild of the exercise in Jane Street's
Electronic Trading Challenge (ETC), with the exchange written here too. Everything is Python (`asyncio`,
JSON lines over TCP). There is no external data: every session is generated from a seed.

The problem is to make money from quoting a bond and from two prices that drift away from fair value (an
illiquid ADR against its liquid stock, and an illiquid ETF against its basket) while staying inside
position limits and paying conversion fees. I wrote the exchange as well as the bot, so the market, the
limits and the fees are mine and every session can be reproduced from its seed.

Headline result: on 100 test sessions the full bot earns a mean PnL of 2158.3 per session (95% CI
[2110, 2208]) and made money in all 100 sessions. Most of that comes from the mispricing I built into the
simulator (see Robustness and the limits in section 6).

All PnL below is in simulator price units, after conversion fees, marked at the hidden fair value. It is
**not comparable** to published ETC scores, which come from Jane Street's own marketplace.

## 2. Project Overview, Features and Results

### Features

- A price-time-priority exchange with position limits and conversion fees, written here (`exchange/`).
- A marketplace simulator with makers, takers and informed traders, and a hidden fair value per symbol.
- A lock-step clock: a seed always gives the same market and the same result, whatever the host load.
- Three strategies that use only visible prices: BOND market making, ADR pairing and ETF arbitrage (`bot/`).
- A risk layer: limit pre-check, message cap, cancels before adds, and a backstop for unhedged legs.
- Per-strategy sub-ledgers that add up to the exchange's PnL, and tables for the ablation, the ETF batch
  size and robustness runs (`scripts/summarize.py`).

### Architecture and layout

The exchange and the bot are two processes that talk JSON lines over TCP. The exchange runs the
marketplace and moves a hidden fair value each tick. The bot reads the books and sends `add`, `cancel` and
`convert` messages (protocol under "Exchange" below). In each tick the exchange handles the bot's messages
first and then moves the market.

    exchange/   book.py (order book), engine.py (accounts, limits, conversions, PnL), market.py (simulator),
                protocol.py (JSON lines), server.py (lock-step asyncio server)
    bot/        client.py (state, ex-self books), risk.py, bond.py, adr.py, etf.py, legs.py (shared helpers),
                baselines.py, main.py (compose strategies; CLI), dummy.py (prints books)
    scripts/    run_sessions.py, run_m4.sh, sweep.py, summarize.py, make_results.sh, plot_pnl.py, bench_runtime.py
    configs/    default.yaml (frozen market and rules), experiments.yaml (every named run)
    results/    committed summaries, one CSV of sessions per run, the plot
    tests/      143 tests: matching, limits, conversions, protocol, accounting, determinism, CRN, no-leak,
                strategies replayed on the real engine, real TCP sessions
    SPEC.md     the contract the build followed        PROGRESS.md   the log, with every decision

### What the bot is up against

#### Market design (`exchange/market.py`, `configs/default.yaml`)

Seven symbols, the same limits, fees and basket as the ETC handout, with generic names:

| symbol | what it is | limit | fair value |
|---|---|---|---|
| BOND | bond | 100 | fixed 1000 |
| CS | common stock (liquid) | 10 | random walk, sigma 0.5 per tick |
| ADR | depositary receipt of CS (illiquid) | 10 | equal to CS |
| AAA, BBB, CCC | stocks (liquid) | 100 each | random walks, sigma 0.8, 0.6, 0.5 |
| ETF | fund (illiquid) | 100 | (3 BOND + 2 AAA + 3 BBB + 2 CCC) / 10 |

Conversions: 1 ADR = 1 CS for a fee of 10, any size. 10 ETF = 3 BOND + 2 AAA + 3 BBB + 2 CCC for a fee of
100, in multiples of 10. A conversion either fully succeeds or is rejected.

- **Fair values** (hidden) follow `F[t+1] = F[t] + sigma * eps`, with `eps` standard normal. This is the
  discrete form of the mid-price model in Avellaneda and Stoikov (2008), eq. (1).
- **Mispricing.** The marketplace quotes ADR and ETF around a perceived price `P = F + d`. The gap `d`
  follows an AR(1) process, `d[t+1] = (1 - phi) d[t] + sigma_d eps`, with stationary std 3 for ADR and 4
  for ETF. That gap is the arbitrage.
- **Marketplace agents**, all in one account with no limits. *Makers* post limit orders at `P -/+ h`
  with random size and a 30-tick life. *Takers* cross the spread with random size. *Informed traders*
  see the true `F` and take a quote that is more than a threshold away from it. This is the
  Glosten-Milgrom mix of uninformed and informed flow.
- **Frozen before any strategy existed.** One value changed afterwards: the ADR and ETF maker rate went
  from 0.25 / 0.3 to 0.4 so that books are two-sided on at least 95% of ticks (chosen with an idle bot,
  `results/liquidity_sweep_m1.csv`).

#### Exchange (`exchange/book.py`, `engine.py`, `server.py`)

- Price-time priority. An incoming order trades at the resting order's price and sweeps levels.
  The rest of the order rests. Cancels always answer `out`.
- **Position-limit rule**, as in the handout, counting resting orders: a buy of `size` is rejected unless
  `q + B + size <= L`, a sell unless `q - S - size >= -L` (`q` position, `B` and `S` open buy and sell
  size, `L` limit). A conversion must satisfy the same rule on every symbol it touches. So `|q| <= L`
  holds whatever fills later.
- Protocol: line-delimited JSON. `hello`, `add`, `cancel`, `convert` from the bot. `book`, `trade`,
  `fill`, `ack`, `reject`, `out` from the exchange. Two additions keep a session in step: `tick`
  (server) and `ready` (bot). No message carries a fair value or the seed, and a test scans every
  outgoing message for that.
- **Lock-step clock.** A session is 2000 ticks. In each tick the exchange handles the bot's messages in
  order until `ready`, then moves the fair values, then runs the marketplace, then publishes. Every
  random draw is unconditional and comes from its own seeded stream. A seed therefore always gives the
  same market and the same result, whatever the host load. Two runs of one seed give the same SHA-256 of
  the event log (a test checks it).
- PnL is `cash + sum(q * F)`, computed by the exchange. If it falls below -30,000 the bot is flattened and
  closed (never happened).

### Strategies (`bot/`)

All three use a price they can see, never the hidden fair value. The bot subtracts its own resting size
from every book before using it, so it cannot penny itself.

**BOND (`bond.py`).** The fair value is a known 1000. Take any quote that is on the wrong side of 1000.
Otherwise quote `bid = min(best_bid + 1, 999)` and `ask = max(best_ask - 1, 1001)`, size `k = 50`. This is
pennying. If `q_BOND > 70`, stop bidding and offer at 1000, which has zero edge and frees limit room
(the mirror when short). The PnL identity `PnL = sum(sign * size * (1000 - price))` holds exactly in every
BOND-only session.

**ADR pairing (`adr.py`).** CS is liquid, so its mid prices the ADR. With `c = fee / Q = 10 / 10 = 1` per
share: if `ask_ADR < bid_CS - c`, buy ADR and sell CS in the same tick, `n` shares each. The edge
`bid_CS - ask_ADR - c` is locked in because the pair is hedged. The mirror case sells a rich ADR. Each
leg walks several book levels while every share still pays. A conversion of the hedged pair frees the
limit of 10 for the next trade. The ADR strategy also posts passive quotes at `r -/+ h` and hedges fills
in CS (see skew below).

**ETF (`etf.py`).** Value of one 10-ETF unit from the basket: `3 * 1000 + 2 AAA + 3 BBB + 2 CCC`. With
`c = 100 / Q` per ETF share (`Q = 100`):

    E_cheap = (3000 + 2 bid_AAA + 3 bid_BBB + 2 bid_CCC) - 10 ask_ETF - 10 c
    E_rich  = 10 bid_ETF - (3000 + 2 ask_AAA + 3 ask_BBB + 2 ask_CCC) - 10 c

When `E > 0` for a unit, buy the cheap side and sell the rich side at once (a cheap ETF: buy ETF, sell
2 AAA, 3 BBB, 2 CCC per unit). The BOND leg is never traded here. Its fair value is a known constant, so
holding it carries no price risk, and the BOND market maker unwinds it. When hedged inventory reaches
`Q`, convert it: this closes the stock positions and frees the ETF limit.

**Risk (`risk.py`).** A limit pre-check that uses the exchange's rule and gave 0 `LIMIT:POSITION` rejects
in all 2,710 committed sessions. A cap of 50 messages per tick. Cancels are always sent before adds. A backstop
that flattens a leg that stayed unhedged for 2 ticks (it never fired in a default session). The skew is
the Avellaneda-Stoikov reservation price, eq. (29): `r = F_hat - e * gamma * sigma^2 * (T - t)`, with `e`
the net exposure to the stock's price and `sigma^2` an EWMA of squared mid changes. It is used on the ADR
quotes only. BOND has no price risk and the ETF is hedged on entry.

### Results

Test seeds 1000-1099, 100 sessions per row, 2000 ticks per session, default market. The seeds were never
used to choose a parameter. Source: `results/summary_main.csv`, written by `scripts/make_results.sh`
(its `main` step) from the session files in `results/sessions/`. Sharpe is per session (mean / std,
not annualised). Max inventory is the largest `|position| / limit` over all symbols, ticks and sessions.

| run | what it does | mean PnL | 95% CI | median | std | Sharpe | max inv % (max / median) | fill rate | converts / session |
|---|---|---|---|---|---|---|---|---|---|
| random_taker | crosses the spread at random (sanity check) | -4390.7 | [-4536, -4248] | -4384.3 | 746.2 | -5.88 | 100 / 100 | 1.00 | 0 |
| naive_bond | fixed 999/1001 quotes, size 10 (the handout's step 1) | 844.4 | [835, 854] | 840.0 | 50.0 | 16.88 | 100 / 57 | 0.98 | 0 |
| bond_only | BOND quotes, size 30, soft limit 50 | 1346.9 | [1314, 1380] | 1354.5 | 169.8 | 7.93 | 60 / 58 | 0.59 | 0 |
| bond_final | BOND quotes, size 50, soft limit 70 | 1449.2 | [1417, 1481] | 1453.0 | 161.6 | 8.97 | 80 / 77 | 0.55 | 0 |
| bond_adr | bond_final + ADR pairing | 1687.7 | [1654, 1722] | 1689.4 | 172.4 | 9.79 | 100 / 100 | 0.40 | 1.68 |
| **full** | bond_final + ADR + ETF | **2158.3** | [2110, 2208] | 2146.9 | 247.3 | 8.73 | 100 / 100 | 0.45 | 2.24 |

Every one of these runs has 0 limit rejects, 0 other rejects, 0 self-trades and 0 blow-outs. `full` made
money in all 100 sessions (lowest 1623.0).

Paired differences on the same seeds (`results/paired_main.csv`). The fair path and the marketplace's
random draws for a seed do not depend on the bot, so a paired difference removes most market noise.
The first run beats the second on all 100 seeds in every row.

| first minus second | mean difference | 95% CI |
|---|---|---|
| bond_final - naive_bond | +604.8 | [576, 634] |
| bond_adr - bond_final (ADR adds) | +238.5 | [226, 251] |
| full - bond_adr (ETF adds) | +470.6 | [433, 510] |
| full - bond_final | +709.1 | [667, 754] |
| full - naive_bond | +1313.9 | [1268, 1362] |

Where `full` earns its PnL (`results/by_strategy.csv`, from the per-strategy sub-ledgers; they add up to
the exchange's PnL in every session, difference 0.0):

| strategy | mean PnL | share | Sharpe | fill rate | converts / session | max position (shares) |
|---|---|---|---|---|---|---|
| BOND market making | 1451.8 | 67% | 9.15 | 0.55 | 0 | BOND 80 |
| ADR pairing (+ quotes) | 238.5 | 11% | 3.73 | 0.12 | 1.68 | ADR 10, CS 10 |
| ETF arbitrage | 468.0 | 22% | 2.40 | 1.00 | 0.56 | ETF 100, AAA 20, BBB 30, CCC 20 |


#### Headline numbers (`results/headline.json`, written by `python scripts/summarize.py headline --runs full_test --out results/headline.json`)

The `full` bot earned 2158 simulated PnL per session (95% CI [2110, 2208]) over 100 sessions, with max
inventory 100% of the position limit (CS, ADR and ETF reach it; BOND peaks at 80%), using fair-value market
making, ADR pairing and ETF creation/redemption.

The 100% comes from small limits: CS and ADR are limited to 10 shares. The bot never breached a limit.

#### The key plot

![Mean PnL over a session](results/pnl_over_time.png)

`results/pnl_over_time.png` (`python scripts/plot_pnl.py`): mean mark-to-market PnL against tick for BOND
alone, BOND + ADR and the full bot, 100 test sessions each, with the 10th to 90th percentile band. BOND
earns steadily. The ETF adds the most, and its band is the widest: it is the least steady part.

### Ablation: what each part adds

Test seeds, 100 sessions, paired against `full`. Source: `results/ablation.csv`
(`scripts/summarize.py ablation`). "Adds" = mean of `PnL(full) - PnL(full minus the part)` with a 95%
bootstrap CI, and the share of seeds where `full` is better.

| run | mean PnL | 95% CI | Sharpe | what the part adds | CI | `full` better on |
|---|---|---|---|---|---|---|
| full | 2158.3 | [2110, 2208] | 8.73 | | | |
| no BOND | 709.7 | [669, 753] | 3.25 | +1448.6 | [1415, 1482] | 100% |
| no ADR | 1919.8 | [1875, 1965] | 8.37 | +238.5 | [226, 251] | 100% |
| no ETF | 1687.7 | [1654, 1722] | 9.79 | +470.6 | [433, 510] | 100% |
| no skew (gamma 0) | 2144.0 | [2096, 2193] | 8.66 | +14.3 | [6.9, 21.7] | 67% |
| no conversions | 2144.6 | [2095, 2196] | 8.40 | +13.8 | [-6.0, 35.3] | 54% |

Max inventory is 100% of a limit in every row. 0 limit rejects, 0 self-trades, 0 blow-outs.

- BOND, ADR and ETF add what their own ledgers say, to within about 3 (the ETF's BOND leg: the market
  maker unwinds it at a small gain, so removing the ETF costs 470.6 and its ledger holds 468.0). The parts do
  not interact much.
- **Without BOND market making the ETF still earns** (471.2 in its ledger), because its BOND leg sits at
  a fair value of 1000 and costs nothing to hold. It does use up limit room: BOND reached 90 of 100.
- **Skew** adds +14.3, which is small (0.7% of PnL) and only just clear of noise. On the dev seeds it was
  +11.5 with a CI that included 0 (`results/paired_m3_dev.csv`).
- **Conversions add nothing that can be told from noise.** Fees are saved (72.8 per session in `full`, 0
  without conversions), but positions then sit at their limits more often (ADR 34% of logged ticks
  against 27%, ETF 14% against 3%) and the number of ADR and ETF take fills falls by 16% and 9%. The two effects
  cancel. An offsetting trade on the other side also closes a hedged position for free, which is why
  recycling limits through a conversion matters less than in the handout's framing.

#### Skew against Avellaneda and Stoikov's tables

`results/skew_vs_as.csv` (`scripts/summarize.py skew-check`). Ratios of "with inventory skew" to "without".
The paper's values are from its Tables 1 (gamma 0.1) and 3 (gamma 1), 1000 simulations each.

| ratio | this project (ADR skew on / off) | A-S Table 1 | A-S Table 3 |
|---|---|---|---|
| mean profit | 1.007 | 0.950 | 0.714 |
| std of profit | 0.998 | 0.520 | 0.455 |
| std of final inventory | 0.955 (net exposure to CS) | 0.345 | 0.333 |

Same direction on inventory, but a tiny effect. Profit std does not fall. The mean profit does not fall
either (it rises a little). Reason: in the paper the market maker holds inventory and the skew is its
only tool. Here almost every position is hedged in the same tick, and the bot carries at most 3 shares of
CS exposure. There is little inventory risk for the skew to remove. With immediate hedging the skew has
no effect at all (identical PnL for every gamma, `results/tuning_adr_make_m3.csv`).

#### ETF batch size Q: fee against limit room

`results/sweep_etf_q.csv` (`scripts/summarize.py sweep-q`), test seeds, 100 sessions. A conversion costs
100 whatever the size, so a larger `Q` spreads the fee over more shares (`c = 100 / Q`) but holds more of
the ETF limit. `Q` was chosen on dev seeds in an earlier step (`results/tuning_etf_m3.csv`,
`tuning_etf2_m3.csv`); this table only reports it.

| Q | fee per ETF share | mean PnL | 95% CI | Sharpe | ETF PnL | ETF converts / session | ETF at its limit (logged ticks) |
|---|---|---|---|---|---|---|---|
| 10 | 10 | 1688.5 | [1655, 1723] | 9.84 | 1.2 | 0.04 | 0.0% |
| 20 | 5 | 1759.8 | [1724, 1797] | 9.64 | 69.8 | 0.80 | 0.0% |
| 50 | 2 | 2011.7 | [1967, 2056] | 9.05 | 327.9 | 1.28 | 0.1% |
| 100 (chosen) | 1 | 2158.3 | [2110, 2208] | 8.73 | 468.0 | 0.56 | 3.0% |

The average ETF edge is about 1.2 per ETF share (`results/edge_check_m3.csv`), so a fee of 10 per share
wipes it out. Mean PnL rises with `Q` and Sharpe falls. I chose `Q = 100` for the mean, which is the
stated goal, and it is the riskiest of the four.

#### Robustness

`results/robustness.csv` and `results/paired_robustness.csv` (`scripts/summarize.py main` with
`--pair`; see `scripts/make_results.sh`). Test seeds 1000-1049 (50 sessions) for the four changed
markets, with the same bot parameters (not retuned). Each row compares `full` with BOND alone
(`bond_final`) in the same market. The last line is the whole 100-seed run.

| market | bond_final | full | ETF PnL | ADR PnL | full minus bond_final (95% CI) |
|---|---|---|---|---|---|
| default | 1461.5 | 2163.9 | 462.1 | 247.9 | +702.4 [645, 766] |
| no dislocation (`sd_d = 0`) | 1461.5 | 1604.6 | 0.0 | 143.1 | +143.1 [129, 157] |
| volatility x 2 | 1461.5 | 2293.9 | 533.8 | 297.2 | +832.3 [773, 892] |
| informed traders x 3 | 1461.5 | 2115.8 | 424.2 | 234.5 | +654.2 [603, 711] |
| tight books (h 1-2, maker rate x 1.5) | 1407.7 | 3608.5 | 1909.8 | 311.3 | +2200.9 [2040, 2361] |
| latency: books read one tick late (100 seeds) | 1449.2 | 1726.4 | 51.1 | 227.4 | full is 432.0 lower than normal `full` [-493, -376] |

- **Without the dislocation, the ETF earns nothing** and the ADR earns 143, from stale maker quotes and
  its passive quotes. Most of the arbitrage profit is the mispricing I built into the market. Read the
  headline with that in mind.
- More informed traders take the stale quotes before the bot sees them, so ADR and ETF PnL fall a little.
  Higher volatility makes quotes go stale faster, so they rise.
- **Tight books are not a competition proxy**, although the plan called them one. Narrow maker spreads make
  crossing the book cheap, so the edge after crossing costs grows (ETF PnL x4). A real competitor would
  take the gaps and shrink the edge. This run measures a cheaper market, not a harder one.
- **The latency line is the sobering one.** The bot normally acts first in every tick, so its two legs
  always fill. When it reads the books one tick late, the ETF falls from 468.0 to 51.1, the worst session
  falls to 747.4, and the total is down 432.0. The backstop kept exposure bounded and there were 0 limit
  rejects and 0 self-trades. In a market where the bot is not first, the ETF strategy is fragile.

### Benchmarks and measurements

Each session takes about 0.67 s (median, load average 34, `results/sessions/full_test.csv`). The runs
here used 4 workers pinned to 8 cores of a shared machine at a load average of 30 to 50. Results do not
depend on the host load or on the number of workers (lock-step clock); only the logged `runtime_s` does.

### What didn't work

Each item has its numbers and file.

1. **Refreshing quotes every 20 ticks** (the plan said to cancel stale `make` orders). It halved BOND PnL:
   461.3 against 972.7 with no refresh and 964.0 with a 100-tick refresh (BOND only, size 10, soft 50,
   dev seeds 0-19, `results/tuning_bond_refresh_m4.csv`). Fill rate fell from 0.86 to 0.22 and cancels
   rose from 30 to 427 per session. A new order joins the back of its price level. BOND's fair value never
   moves, so there is nothing stale to remove. Age-based refresh is off.
2. **Pennying adds nothing in this market.** Fixed 999/1001 quotes against pennied quotes, same size, no
   soft limit: -7.6 [-11.4, -3.7] (`results/paired_m2_dev.csv`, dev seeds). The marketplace's best quotes
   are almost always 999 and 1001 already, so there is nothing to penny. The BOND gain over the naive bot
   is size and depth: fixed quotes that top up a partly filled order beat a naive bot of the same size 30
   by +335.8 (`results/paired_m2_dev.csv`). Pennying does pay when the marketplace
   quotes are wider: with BOND maker half-spreads of 3-8, PnL was 3356.8 against 1603.0, paired +1753.9
   (`results/paired_m2_wide_dev.csv`). That is a diagnostic market, not the default.
3. **The soft limit costs PnL.** BOND alone loses 220.6 [-252.5, -189.9] with soft 50
   (`results/paired_m2_dev.csv`). I kept a soft limit because a large BOND position uses limit room the
   ETF's BOND leg needs. With the ETF running, soft 70 beat soft 50 (2118.2 against 2001.2 at size 50,
   `results/tuning_bond_full_m3.csv`).
4. **A bigger BOND quote lowers Sharpe.** `naive_bond` has Sharpe 16.88, `bond_final` 8.97, although
   `bond_final` earns 72% more. The naive bot's PnL is steadier because it trades little. I optimised the
   mean, as stated.
5. **A margin on the arbitrage threshold only loses trades.** ADR margin 0, 1, 2: 1499.5, 1457.8, 1420.8.
   ETF margin 0, 1, 2 at `Q = 50`: 1876.3, 1814.6, 1752.5. A margin of -1 also lost (1877.3 against
   1996.4 at `Q = 100`). `Q = 5` for the ADR was worse than 10 by 67 (`results/tuning_adr_m3.csv`,
   `tuning_etf_m3.csv`, `tuning_etf2_m3.csv`, dev seeds).
6. **The inventory skew barely matters** (see the A-S comparison): +14.3 on test seeds. Hedging each fill
   at once made it a no-op. I kept a carry of 3 shares so the skew has something to act on, and it still
   gives about 0.7% of PnL.
7. **Conversions did not pay for themselves**: +13.8 [-6.0, 35.3] (ablation).
8. **A self-trade bug found in this step.** When a quote moved far enough that the new bid was above the
   old ask, the new bid was sent before the cancel of the old ask and traded with it. It happened in 1
   session of the default-market dev seeds (seen in every dev run that has ADR quotes), in 3 sessions of
   the robustness runs (2 in high volatility, 1 in tight books) and in 1 of the delayed-book dev runs. A
   self-trade has zero PnL (buyer and seller are the same account), so no default-market number changed,
   but the count was not 0 as I had written earlier. The fix: cancels are sent before adds. A test fails
   without it. The delayed-book dev probe moved from 1678.9 to 1678.3. After the fix, all 2,710 committed
   sessions have 0 self-trades.
9. **The plan's ETF batch size, Q = 50, was overtaken by Q = 100** on mean PnL, at the cost of more risk
   (Sharpe 9.05 against 8.73, and the ETF at its limit on 3.0% of logged ticks).
10. **First market settings gave one-sided ADR books** on 6.9% of ticks (target: at most 5%). Raising the
    ADR and ETF maker rate fixed it (1.5%).

## 3. Tech Stack, APIs, and Other Resources

- **Language:** Python 3.11. The exchange and the bot use only the standard library (`asyncio`, `json`).
- **Libraries** (`requirements.txt`): numpy 2.4.6, pandas 3.1.2, pyarrow 26.0.1, matplotlib 3.11.2,
  PyYAML 6.0.4 for the simulator random numbers, logs, summaries and the plot; pytest 9.2.0 for the tests.
- **Tools:** shell scripts `scripts/run_m4.sh` and `scripts/make_results.sh` to run and rebuild results.
- **External APIs:** none.
- **Data:** none is downloaded or redistributed. Every session is generated from a seed by the simulator
  (`exchange/market.py`, `configs/default.yaml`). Session files and summaries in `results/` are my own
  outputs. Ticks and fills go to `data/runs/` (not committed, about 30 MB).

### Papers, specs and prior work

- ETC 2020 handout (limits, fees, basket, protocol, PnL and blow-out rules), copy in a public repo:
  https://raw.githubusercontent.com/jiayushe/jane-street-etc/HEAD/challenge/etc.html. Facts restated
  here, text not redistributed.
- M. Avellaneda and S. Stoikov (2008), *High-frequency trading in a limit order book*, Quantitative
  Finance 8(3):217-224. Eq. (1) mid-price, eq. (29) reservation price, Tables 1 and 3.
  https://math.nyu.edu/inmemoriam/avellaneda/HighFrequencyTrading.pdf
- L. Glosten and P. Milgrom (1985), *Bid, ask and transaction prices in a specialist market with
  heterogeneously informed traders*, Journal of Financial Economics 14:71-100.
- Write-ups of ETC bots, read for ideas only: kvyuan/JaneSteetETC (ADR pairing, ETF arbitrage),
  manoflearning/jane-street-etc (BOND 999/1001), yafet-a/Jane-Street-FTTP-Trading-Bot (pennying, CS mid
  as ADR fair value), EnriqueKhai/JaneStreetETC22 (conversion fees; BSD-3).

## 4. Getting Started: Setup and Running Instructions

Prerequisites: Python 3.11 and `pip`.

    pip install -r requirements.txt
    python -m pytest -q tests               # 143 tests, about 20 s

    # one session by hand: exchange in one terminal, bot in another
    python -m exchange.server --seed 1 --port 25000 --pace-ms 20
    python -m bot.main --port 25000 --config full

    # sessions: a config from configs/experiments.yaml over a range of seeds (a:b, b excluded)
    python scripts/run_sessions.py --config full --seeds 1000:1100 --workers 2

    # all sessions of the tables above, then every summary, the headline and the plot
    for c in random_taker naive_bond; do python scripts/run_sessions.py --config $c --seeds 1000:1100; done
    python scripts/run_sessions.py --config idle --seeds 0:10
    for c in random_taker naive_bond naive_bond_k30; do python scripts/run_sessions.py --config $c --seeds 0:50; done
    scripts/run_m4.sh                        # the rest: test runs, ablations, Q sweep, robustness, all strategy runs on dev seeds
    scripts/make_results.sh                  # writes every results/*.csv, headline.json, pnl_over_time.png

Environment variables: `PYTHON` for the interpreter (default `python`), `WORKERS` and `TASKSET` for
`run_m4.sh`. Session files go to `results/sessions/<config>_<dev|test>.csv`. Ticks and fills go to
`data/runs/` (not committed, about 30 MB). The tuning grids (`results/tuning_*.csv`) were run with
`scripts/sweep.py` and the settings listed in `PROGRESS.md`, for example
`python scripts/sweep.py --config bond_only --seeds 0:20 --out results/tuning_bond_refresh_m4.csv --set params.bond.k=10 --set params.bond.soft=50 --set risk.max_age=null,100,20`.
Dev seeds (below 1000) are for tuning and the runner refuses to mix them with test seeds. The sweep
script refuses test seeds.

Results do not depend on the host load or on the number of workers (lock-step clock).

## 5. How to Contribute and Report Issues

Open issues and pull requests at https://github.com/dangnguyenducanh/etf-adr-arbitrage. Before a pull
request, run the tests (the repo has no linter configured):

    python -m pytest -q tests

If a change affects results, rebuild them with `scripts/make_results.sh` so the tables and
`results/` stay in step.

## 6. Conclusion and License

The project shows that on a market I built, a bot that makes markets in BOND, pairs an ADR with its stock
and trades an ETF against its basket beats a BOND-only bot on all 100 seeds, and that each part adds what
its own ledger says. It also shows how much of that depends on the simulator: without the dislocation the
ADR and ETF add little, and when the bot reads the books one tick late the ETF strategy falls from 468.0
to 51.1.

### Limits

- **No real data.** Everything comes from my simulator. Profit depends on its parameters, mostly on how
  far the illiquid legs drift from fair value and on how active the informed traders are. The
  parameters were frozen before any strategy existed, and the robustness table shows the sensitivity.
  Without the dislocation, ADR and ETF add 143 on top of BOND instead of 702.
- **The bot moves first.** In every tick the exchange handles the bot's messages before the marketplace
  moves, so the book the bot reads is the book its orders meet. Arbitrage legs always fill, and informed
  traders cannot beat the bot to a gap. Legging risk is therefore zero in the default market. The
  edge-check (`results/edge_check_m3.csv`) shows realised edge equal to predicted edge exactly, which
  validates the accounting and says nothing about real execution. The latency line above is the stand-in.
- **One bot per session.** The ETC puts several teams against the marketplace. No competing market
  maker is modelled, so the fill share is optimistic.
- **Informed traders act in the same tick as a fair-value move**, so they are faster than the bot by
  design, but only in the stale quotes the marketplace leaves.
- **The BOND take rule never fires.** No marketplace order sits on the wrong side of 1000. It is covered
  by unit tests only.
- **Tuned on dev seeds, reported on test seeds.** About 29 parameter settings were tried on dev seeds
  0-49 (more than the 20 the plan allowed). Dev `full` was 2118.2 and test `full` 2158.3 (+1.9%), so
  there is no sign that tuning overfit the dev seeds.
- **Amortised fee.** The strategies price a conversion at `fee / Q` per share. Real fees are lower
  because offsetting trades close hedged positions without converting (0.56 ETF converts of 100 per
  session in `full`).
- **Sharpe is per session**, not annualised, and a session is 2000 ticks of a stationary simulator.
- The ETC scores quoted by other candidates ($20,000 in minutes, $3,394,715 over 12 rounds) come from a
  private marketplace and are not comparable. No code was copied from any of the reference repositories
  (all but one have no licence).

### Next steps

Not done: the optional C++ port was skipped (Python only). No competing market maker is modelled, and the
latency run is the only stand-in for a market where the bot does not act first.

### License

MIT, see `LICENSE` (Copyright (c) 2026 dangnguyenducanh). Third-party material keeps its own licence: the
ETC handout is not redistributed (facts restated, text not copied), the reference repositories are credited
for ideas only and no code was copied from them, and the papers cited above belong to their authors.
