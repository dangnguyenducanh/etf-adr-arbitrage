# PROGRESS

Append-only log per milestone: what was built, exact commands, measured numbers (with load average), decisions, problems.

## Decisions

Made while writing SPEC.md (2026-12-09). The owner reviews them at the end.

- **D1 Symbols.** BOND, CS, ADR, AAA, BBB, CCC, ETF mirror the ETC 2020 handout (BOND, VALBZ, VALE, GS, MS, WFC, XLF): same limits (100/10/10/100/100/100/100), fees (10 per ADR convert, 100 per ETF convert), basket (10 ETF = 3 BOND + 2 AAA + 3 BBB + 2 CCC, multiples of 10). Why: our numbers sit on the same rules as the real challenge, and generic names avoid looking like real tickers. The owner's prompt asked for "my own design": the design is ours, the rule set is ETC's.
- **D2 Lock-step clock.** Discrete ticks. Two protocol extensions (`tick` from the server, `ready` from the bot) keep exchange and bot in step. Why: exact reproducibility from a seed (orchestrator requirement), and results that do not change with host load. `--pace-ms` exists only for demos.
- **D3 One bot per session.** No competing team, unlike ETC matchups. Why: keeps the run deterministic and simple. Fill share is therefore optimistic. Stated as a limit, with `tight_books` as a partial stand-in.
- **D4 Frozen simulator.** Market parameters are frozen at the end of build step 1, before any strategy code. A later change must be logged and every run redone. Why: so the market is not tuned to suit the bot.
- **D5 Seed split.** Dev seeds 0-49 for tuning and milestone 2. Test seeds 1000-1099 for every reported table. Headline N = 100. Why: no overfitting to seeds.
- **D6 Common random numbers.** Separate RNG streams per component, and every draw is unconditional. The fair path and marketplace draws for a seed are then the same whatever the bot does, so ablations are paired.
- **D7 The BOND leg of the ETF basket is not hedged.** Its fair value is a known 1000, so it carries no price risk. BOND market making unwinds it at edge ≥ 0 instead of crossing the spread.
- **D8 Conversions recycle limits.** A hedged ADR/CS or ETF/basket position is worth 0 at the close (shared fair value), so there is no forced convert at the end. We convert only to free up limit. The fee per share is fee/Q, with defaults Q_ADR = 10 and Q_ETF = 50, and a Q sweep on dev seeds.
- **D9 Limit rule counts resting orders, for converts too.** The handout states this for orders. We extend it to converts so the invariant |q| <= L always holds.
- **D10 Self-trades allowed by the engine** (ETC semantics; the marketplace is one account standing in for many). The bot avoids them, and they are counted (expected 0).
- **D11 No new dependencies.** Standard-library asyncio and json; no pytest-asyncio (tests call `asyncio.run`); no scipy (bootstrap CIs in numpy). requirements.txt pins the versions installed in the `quant` env.
- **D12 C++ port skipped** (orchestrator note).
- **D13 The bot may read only the public part of `configs/default.yaml`** (symbols, limits, conversions, session length): information an ETC participant gets from the handout. It never receives fair values or the seed, and a test enforces this.
- **D14 Optional strategy variants are off by default.** ADR passive making (`adr.make`) and the `lasttrade_mm` baseline are tried on dev seeds only. They are not part of `full` unless dev results justify it, and then the decision is logged here.
- **D15 Ports.** The runner uses ephemeral ports. The demo default is 25000 (free on this host on 2026-12-09).

Made during build step 1 (2026-12-09):

- **D16 ADR and ETF maker intensity raised to 0.4.** With the SPEC values (ADR 0.25, ETF 0.3) the ADR book was one-sided (no bid or no ask) on 6.9% of ticks on dev seeds 0-9 (worst seed 12.5%), above the 5% sanity target. Grid in `results/liquidity_sweep_m1.csv` (idle bot, so the choice cannot depend on any strategy profit). Chosen: ADR 0.4 and ETF 0.4: mean one-sided 1.5% for both, worst seed 2.85%. Raising only ADR was not enough because the maker draws are one block, so changing one symbol's lambda also changes the draws the later symbols see (ETF went 4.05% to 4.62%). This is the only market parameter changed from the SPEC table. `configs/default.yaml` is frozen with it (D4).
- **D17 `close` is sent before the last `tick`.** SPEC 3.3 had `tick` then `close`. With that order the bot cannot tell, right after a `tick`, whether the session just ended (blow-out) and would send one more `ready` into a closed socket. Now `tick` always ends a chunk. SPEC 3.3 updated.
- **D18 "Book not empty" means two-sided.** The check counts a tick as bad when the bid or the ask is missing (strict reading), per symbol, in `onesided_pct_<SYM>` of every session row. The first two ticks of a session have thin books (marketplace has not traded yet); they count.
- **D19 Bot-side bookkeeping is cross-checked against the exchange.** The runner asserts, for every session that is not blown out, that the bot's own positions and cash (built only from `hello`, fills and convert acks) equal the exchange's. A mismatch aborts the run. It catches fill-message or accounting bugs on both sides.
- **D20 `scripts/run_sessions.py` re-executes itself with `PYTHONHASHSEED=0`** when run as a script (hash seed cannot be set from inside a running interpreter). Importing it, as the tests do, changes nothing. A first version re-executed on import and killed pytest at collection; fixed.

Made during build step 2 (2026-12-09):

- **D21 No age-based refresh of `make` orders by default** (`risk.max_age = null`). SPEC 3.6 said to cancel a make order older than 20 ticks. On dev seeds 0-19 that cost half the BOND PnL (mean 461 with the 20-tick refresh against 964 with a 100-tick one and 973 with none, k = 10, soft = 50): the new order joins the back of its price level and loses time priority, and BOND's fair value never moves, so there is nothing stale to remove. Strategies still re-price a quote as soon as its target changes. `max_age` stays a parameter of the risk layer; ADR and ETF can turn it on if dev seeds show a gain. `take` / `hedge` orders are still cancelled after one tick (IOC emulation).
- **D22 BOND parameters tuned on dev seeds 0-49** (`scripts/sweep.py`, `results/tuning_bond_m2.csv`, 5 sizes x 4 soft limits): `k_bond = 30`, `soft_bond = 50`. Size matters most (k = 5 / 10 / 20 / 30 / 50 at soft 50: mean PnL 629 / 975 / 1276 / 1336 / 1339); it flattens at about 30, so 30 it is. The soft limit costs PnL when BOND is traded alone (k = 30: 1557 with no soft limit against 1336 with soft 50), but a large BOND position would use up the limit room that the ETF's BOND leg needs (+-3 BOND per 10 ETF). So soft = 50 stays from the SPEC, and step 3 retunes `k_bond` and `soft_bond` together with the ETF. The dev table below is therefore optimistic by selection; the reported tables use test seeds.
- **D23 `naive_bond` also takes edges below/above 1000** (same `take_edges` as the real BOND strategy) and quotes only when nothing of its own rests on a side. So the paired difference to `bond_only` is quoting, not the free-money rule. (The take rule never fires in the default market: no marketplace order is ever on the wrong side of 1000.)
- **D24 Message cap is enforced in the risk layer** (`risk.cap_messages`, 50 per tick, cancels last to be dropped; a dropped add is unregistered so it does not eat limit room). BOND alone sends fewer than 10 messages a tick, so it never triggers; step 3 needs it. `bot/main.py` composes strategies in fixed order (bond, adr, etf) and exists as a CLI (`python -m bot.main --port P --strategies bond`).

Made during build step 3 (2026-12-09 / 2026-12-10):

- **D25 Arbitrage legs are sent together and walk the book.** An ADR or ETF entry is one `add` per leg in the same tick, each priced at the worst level it needs, so it sweeps several levels at their own (resting) prices. A leg is sized so that every share still beats the threshold (`legs.pair_walk` for ADR, a unit-by-unit loop for the ETF), and by limit room on every leg. In this lock-step exchange the bot's messages are handled before the marketplace moves in a tick, so the book we read is the book our orders meet: both legs fill in full. The entry edge is locked, and the realised edge equals the predicted one exactly (`results/edge_check_m3.csv`: gap 0.0 on 716 ADR and 2324 ETF entries). This is a property of the simulator, not a finding about markets: **the bot always wins the race and has no legging risk in the default market.** The README must say so. The `delay` run (D31) is the stand-in for a market where it does not.
- **D26 Fee per share is fee / Q.** ADR: c = 10 / Q_ADR, ETF: c = 100 / Q_ETF per ETF share (10 c per 10-ETF unit). A conversion fires when at least Q hedged shares are held (ADR: min(q_ADR, -q_CS) >= Q; ETF: whole 10-ETF units hedged on every stock leg, at least Q ETF, shrunk until the BOND leg fits its limit). Take comes before convert: an offsetting gap closes a hedged position for free, with no fee. No convert at the close (D8). Because of that the amortised fee overstates the true fee: in `full_test` the ETF entries pay an amortised 1.0 per share but the real fees are 0.56 converts x 100 per session.
- **D27 Passive ADR quotes (`adr.make`) are on, with skew.** On dev seeds the quotes at `r +- h` (h = c + half the CS spread + 1) add +63.05 to BOND+ADR (paired, CI [37.7, 86.7], 74% of seeds). Hedging each fill at once (`hedge_above` 0) makes the A-S skew a no-op, because no exposure survives a tick (gamma 0, 3e-4 and 1e-3 give the identical 1559.06). So the chosen setting is `hedge_above` 3 and gamma 3e-4: carry up to 3 shares of CS exposure, hedge the excess in CS at the touch, and let the skew pull the carry back. Paired against the same quotes with gamma 0, the skew adds +11.51 (CI [-1.1, 24.6]): **not significant**. Against hedging at once: +3.51 (CI [-12.5, 18.8]): equal within noise. I took it because it had the highest dev mean (1562.57) and because it keeps the skew testable in the step-4 ablation, not because it was shown to be better. Larger carry (`hedge_above` 6) is worse (1535 at gamma 0, 1555 at gamma 3e-4 and 1e-3) and its PnL std is higher.
- **D28 BOND retuned together with the ETF** (D22 asked for this): k 50, soft 70 (dev 2118.17 against 1996.43 at 30/50). Soft 70 is better than 50 in the full bot, so the soft limit's cost shrinks once ETF conversions need BOND room only sometimes. `bond_only` keeps its M2 parameters (30 / 50) so the step-2 tables still reproduce; `bond_final` is BOND alone with 50 / 70, so the increments bond_final -> bond_adr -> full are like for like. Step 4 should use `bond_final` for the first line of the PnL-over-time plot and for the "full minus ADR / ETF" bars, and may show `bond_only` too.
- **D29 ETF: Q = 100, m = 0** (dev, `results/tuning_etf_m3.csv`, `tuning_etf2_m3.csv`). Mean PnL by (m, Q): Q 20: 1631 (m 0), 1596 (m 1), 1580 (m 2); Q 50: 1876 / 1815 / 1753; Q 100: 1996 (m 0), 1877 (m -1, Q 100). A margin above 0 only loses trades. A larger Q spreads the fee over more shares. The price of Q = 100 is risk: in `full_test` the ETF position sits at the limit on 3% of logged ticks and above 90 on 6%; mean/std per session (Sharpe) falls from 9.87 (Q 50, m 0) to 8.56. I chose by mean PnL, the stated objective, and report the Sharpe. Step 4's Q sweep (10, 20, 100 plus the default) shows the full curve.
- **D30 Tuning used more grid points than the SPEC's 20.** Points run on dev seeds 0-49: ADR margin x Q (6), ADR quotes x gamma x carry (6 + 3), ETF margin x Q (6 + 3 new), BOND size x soft (4) = 29 evaluations. Selection on dev is therefore a little optimistic; the test seeds 1000-1099 were not touched until all parameters were frozen. Dev full mean 2118.17, test full mean 2158.33 (+1.9%, no sign of overfitting to dev).
- **D31 Latency robustness hook.** `Composite(delay=n)` (`risk.delay` in the config) makes the strategies read the books as they were n ticks ago while positions and own orders stay current. Used only for the `full_delay1` probe (dev seeds). Step 4 can run it on test seeds as a robustness line.
- **D32 Exposure and the legging backstop.** `risk.exposures` nets each stock's position with the converted symbols' weight (e_CS = q_CS + q_ADR, e_AAA = q_AAA + 0.2 q_ETF ...). `risk.Legging` flattens an exposure in the liquid leg when it has been above the tolerance for 2 consecutive decisions and no strategy traded that leg this tick. It never fired in a default session (0 `flatten` orders in 100 test sessions, a test breaks a hedge on purpose). The exchange now also logs `maxexp_<leg>` per session.
- **D33 The CLI takes `--config`.** `python -m bot.main --port P --config full` runs the tuned bot; `--strategies` still gives class defaults (adr.make off, BOND 30 / 50).

## Log


### Step 1 / M1: exchange, simulator, protocol, dummy bot (2026-12-09)

Found at start: an earlier run had left `configs/default.yaml` and `exchange/{book,engine,market,protocol,server}.py` uncommitted and no background jobs. I read all of it, kept it, fixed what the tests found, and added everything else. Nothing was redone.

**Built.** `exchange/` (order book, engine with limit rule and conversions, simulator, protocol, lock-step server), `bot/client.py` (state + connection, imports only `exchange.protocol`), `bot/baselines.py` (`idle`, `random_taker`), `bot/dummy.py`, `scripts/run_sessions.py`, `scripts/summarize.py` (bootstrap CI), `scripts/bench_runtime.py`, `scripts/liquidity_sweep.py`, `configs/experiments.yaml`, 76 tests in `tests/`.

**Tests.** `PYTHONNOUSERSITE=1 python -m pytest -q tests` gives 76 passed in 15 s. Beyond the SPEC checklist, tests: the limit rule holds at every tick for a bot that ignores its own room check (and it does get rejected); blow-out flattens, closes and conserves cash; book depth is capped at 15 and sorted; the bot-side books equal the exchange's; the log hash is the same under `PYTHONHASHSEED` 0 and 12345 (separate processes) and differs for a different bot. I checked that the tests can fail by breaking the code on purpose, one change at a time, and each of these was caught: limit rule ignoring resting orders, trade at the incoming price, LIFO inside a level, ETF NAV divisor, conversion fee dropped, a `fair` field added to `hello`, limit check removed, and a maker price that depends on the bot's position (CRN violation).

**Frozen market** (`configs/default.yaml`, D4/D16): as the SPEC 3.5 table with ADR and ETF maker lambda 0.4. Reference checks, all in `tests/test_market.py` and passing: `F_ETF == (3*1000 + 2 F_AAA + 3 F_BBB + 2 F_CCC)/10` and `F_ADR == F_CS` exactly at every tick of 50 x 2000; sample std of the step within 2% of sigma for CS, AAA, BBB, CCC; ETF NAV step std within 2% of 0.261; dislocation std within 10% of `sd_d` and lag-1 autocorrelation within 0.01 of 1 - phi; two-sided books on >= 95% of ticks on dev seeds 0-9 (idle bot).

**Sanity runs** (`python scripts/run_sessions.py --config idle --seeds 0:10 --workers 2`, then `--config random_taker --seeds 0:50 --workers 2`, both `taskset -c 20-23`; `python scripts/summarize.py sanity --runs idle_dev random_taker_dev --out results/sanity_m1.csv`):

| run | n | mean PnL | 95% CI | median | std | limit rejects | blow-outs |
|---|---|---|---|---|---|---|---|
| idle_dev | 10 | 0.00 | [0.00, 0.00] | 0.00 | 0.00 | 0 | 0 |
| random_taker_dev | 50 | -4443.96 | [-4651.44, -4237.53] | -4385.75 | 755.85 | 0 | 0 |

Idle is exactly 0. The random taker's CI excludes 0 by a wide margin. It fills about 2755 shares per session, at an average cost per share (price vs hidden fair at the fill, from `data/runs/random_taker_dev/fills.parquet`) of about 1.1 for BOND, AAA, BBB, CCC, 0.9 for CS, 2.8 for ADR and 3.1 for ETF, which is the half-spread the simulator is built to charge. Nothing looks too good; the simulator does not hand out money to a no-edge bot. Its max inventory reaches 100% of the limit in every session (random side, small limits on CS and ADR).

**Demo** (`python -m exchange.server --seed 1 --port 25000 --pace-ms 20` and `python -m bot.dummy --port 25000`):
```
t=   0  BOND -/-  CS -/-  ADR -/-  AAA 3997/4004  BBB -/-  CCC 2495/-  ETF 2500/-
t=   4  BOND 999/1005  CS 1998/2003  ADR 1999/-  AAA 3997/4004  BBB 2999/3006  CCC 2497/2500  ETF 2500/-
...
t=1998  BOND 999/1001  CS 1975/1977  ADR 1974/1983  AAA 3996/3999  BBB 3033/3035  CCC 2521/2522  ETF 2512/2521
session closed after tick 1999
exchange: session over after 2000 ticks, bot PnL 0.00, orders 0, fills 0 shares
```

**Runtime** (`taskset -c 22 python scripts/bench_runtime.py`, `results/runtime_m1.csv`): one 2000-tick `random_taker` session, 5 repetitions, wall median 0.77 s (min 0.62, max 1.00), CPU median 0.55 s, load average 86 at the time (24 cores, so wall time is noisy). The SPEC estimate was 2-5 s, so this is several times faster than planned; T stays 2000. Identical log hash in all 5 repetitions. Peak RSS 112 MB for one process; the 50-session run with 2 workers peaked at 303 MB (`/usr/bin/time -v`, includes parquet writing in the parent). 50 sessions took 39 s wall on 2 workers at load 85-89.

**Problems / notes.**
- Delete hook: a `rm -rf data/runs/smoke` for my own gitignored scratch directory was blocked by a guard hook and I did not work around it. `data/runs/smoke/` still exists and is gitignored; harmless, delete it by hand if wanted.
- The first two ticks of a session have thin books, so t = 0 decisions are made blind. Strategies must handle empty books (SPEC says skip when no mid).
- Sizes: `data/runs/random_taker_dev` is 2.5 MB; far below the 1 GB budget.


### Step 2 / M2: bot core and BOND strategy (2026-12-09)

**Built.** `bot/risk.py` (limit pre-checks `can_add` / `can_convert`, `stale_cancels`, `cap_messages`, A-S reservation price and EWMA variance for the later skew), `bot/bond.py` (take, penny, soft limit, top-up, `penny` switch for the ablation), `bot/main.py` (composite bot, CLI), `naive_bond` in `bot/baselines.py`, `bot/client.py` extended (`book_ex_self`, `live`, cancel-aware limit room: a cancel sent in a tick frees room for the orders after it, as the exchange does), `scripts/sweep.py` (dev-seed grid), `scripts/summarize.py` (modes `table` with paired differences, and `bond-checks`), configs `bond_only`, `bond_nosoft`, `bond_nopenny`, `naive_bond`, `naive_bond_k30` and two `_wide` diagnostics in `configs/experiments.yaml`.

**Tests.** `PYTHONNOUSERSITE=1 python -m pytest -q tests` gives 103 passed in 15 s (27 new). New: `tests/test_bond.py` (16 tests on hand-built books: empty book gives 999/1001; pennying inside the best other order; joins at 999/1001 instead of crossing the bound; 1000 random books and positions keep bid <= 999 and ask >= 1001 except exactly 1000 in flatten mode; no bid when q > soft, no ask when q < -soft; own order is not mistaken for the market; keeps an order at the target, moves one that is not; tops up a partial fill; ignores orders being cancelled; size capped by limit room; take rule on both sides, capped by room), `tests/test_risk.py` (the property test: 3000 random steps built by driving the real `Engine` with resting market orders, partial fills, cancels, adds and converts; `can_add` / `can_convert` agree with the engine on all of them, 1000+ checked with both outcomes well covered; plus stale-cancel, message-cap and A-S formula tests), `tests/test_bond_session.py` (real sessions over TCP for `bond_only` and `naive_bond`: 0 rejects, 0 self-trades, bot books equal the exchange's, every BOND fill has edge >= 0, PnL identity within 1e-9, same seed gives the same log hash, fair path and maker stream equal across bots). Mutation checks (each caught by a failing test, then reverted): `can_add` ignoring open orders, cancel not marking the order, `can_convert` ignoring open orders, pennying past 999, bidding while heavily long, a book that is not ex-self.

**Tuning (dev seeds 0-49, no test seed touched).** `python scripts/sweep.py --config bond_only --seeds 0:50 --out results/tuning_bond_m2.csv --set params.bond.k=5,10,20,30,50 --set params.bond.soft=30,50,70,1000` (4 min). Chosen k = 30, soft = 50 (D22). `risk.max_age` was chosen on seeds 0-19 in a scratch probe (D21).

**Runs** (`taskset -c 20-23 python scripts/run_sessions.py --config <c> --seeds 0:50 --workers 2`, load average 33-43, about 0.44 s median per 2000-tick session). Table from `results/summary_m2_dev.csv`, produced by `python scripts/summarize.py table --runs naive_bond_dev naive_bond_k30_dev bond_nopenny_dev bond_nosoft_dev bond_only_dev --out results/summary_m2_dev.csv --pair ... --pair-out results/paired_m2_dev.csv`:

| run (dev seeds 0-49, N = 50) | what | mean PnL | 95% CI | median | std | Sharpe | max abs q_BOND (max / median) | fill rate |
|---|---|---|---|---|---|---|---|---|
| naive_bond | 999/1001, size 10 (handout Step 1) | 841.30 | [829.2, 853.4] | 839.5 | 43.7 | 19.23 | 100 / 57.5 | 0.982 |
| naive_bond_k30 | same, size 30 | 1228.32 | [1208.8, 1247.8] | 1222.5 | 70.7 | 17.37 | 100 / 83.5 | 0.971 |
| bond_nopenny | top-up, fixed 999/1001, size 30, no soft limit | 1564.08 | [1539.5, 1588.3] | 1566.0 | 88.8 | 17.62 | 100 / 98.5 | 0.965 |
| bond_nosoft | pennying, size 30, no soft limit | 1556.52 | [1531.9, 1580.2] | 1556.0 | 87.5 | 17.79 | 100 / 99.0 | 0.860 |
| **bond_only** | pennying, size 30, soft limit 50 | 1335.92 | [1299.7, 1372.2] | 1354.5 | 132.0 | 10.12 | 60 / 58.0 | 0.584 |

Fill rate is pooled filled shares over shares sent. It falls with the size quoted because a size-30 order is rarely filled in full; it is not a quality measure here. Sharpe is per session (mean / std, not annualised).

Paired differences on the same seeds (`results/paired_m2_dev.csv`; Delta = first minus second, 95% bootstrap CI):

| comparison | mean Delta | 95% CI | share of seeds first is better |
|---|---|---|---|
| bond_only - naive_bond (the headline comparison) | +494.62 | [460.7, 528.6] | 1.00 |
| bond_only - naive_bond_k30 (same size) | +107.60 | [72.8, 141.5] | 0.84 |
| bond_nosoft - naive_bond_k30 (top-up + pennying) | +328.20 | [317.2, 339.3] | 1.00 |
| bond_nopenny - naive_bond_k30 (top-up alone) | +335.76 | [323.8, 347.8] | 1.00 |
| **bond_nosoft - bond_nopenny (pennying alone)** | **-7.56** | [-11.4, -3.7] | 0.22 |
| bond_only - bond_nosoft (soft limit) | -220.60 | [-252.5, -189.9] | 0.00 |

**What this says, honestly.** The expectation "pennying >= naive" holds for the whole BOND strategy (+495 on 841, CI excludes 0, better on every seed). But the decomposition shows where it comes from:
1. Most of the gain is **size and depth**, not pennying: a larger order (10 to 30: +387) and topping up a partly filled order so full depth always rests at the touch (+336 more). Takers hit the best level only, and a naive order with 2 shares left behind a hit of 8 leaves us thin for a tick.
2. **Pennying alone does not help in the default market (-7.6, CI [-11.4, -3.7])**. The mean edge per share is 1.004 for pennying and 1.000 for fixed quotes: the marketplace's best bid and ask are almost always already 999 and 1001 (maker half-spread starts at 1, 30 live orders per side on average), so there is nothing to penny, and every time the best other order moves we cancel and re-quote and lose time priority. This goes in the README under "What didn't work".
3. Pennying does pay where there is room: diagnostic runs with the BOND maker half-spread in [3, 8] (`bond_nosoft_wide`, `bond_nopenny_wide`, dev seeds 0-49, `results/summary_m2_wide_dev.csv`): mean PnL 3356.84 against 1602.98, paired Delta +1753.86 (CI [1721.4, 1784.9]), edge per share 2.095 against 1.000. The default market is unchanged. So pennying stays in the bot (it costs 0.5% here, and it earns double when the book is wider), and the README states the limit.
4. The **soft limit costs 14% of BOND PnL** (-220.6, CI [-252.5, -189.9]) in a BOND-only world, where inventory carries no price risk, and cuts the maximum |q_BOND| from 100 to 60 (median 99 to 58) and the Sharpe from 17.8 to 10.1 (the PnL std goes up because the zero-edge flatten fills and the lower flow add variance). Its job is to keep limit room for the ETF's BOND leg; step 3 tests that in the full bot and may change `soft_bond`.

**Acceptance checks** (`python scripts/summarize.py bond-checks ...` -> `results/bond_checks_m2_dev.csv`, exit code 0 means all pass; also written for the wide diagnostics): 0 `LIMIT:POSITION` rejects, 0 other rejects (so the 50-message cap never bites), 0 self-trades, 0 blow-outs in all 350 sessions; every BOND fill has edge >= 0 (min edge 1 for `naive_bond*` and `bond_nopenny`/`bond_nosoft`, 0 for `bond_only`, which flattens at exactly 1000); the BOND PnL identity `PnL = sum sign*size*(1000 - p)` holds with max difference 0.0 (below 1e-9) in every session. Mean edge per share in `bond_only` is 0.953 (flatten fills at 0 drag it below 1). Bot-side positions and cash equal the exchange's in every session (the runner's assert from D19).

**Demo.** `python -m exchange.server --seed 1 --port 25011` and `python -m bot.main --port 25011 --strategies bond`: bot ends with BOND -4, cash 5243, so PnL = 5243 - 4 * 1000 = 1243, the same number the exchange prints (1243.00, 278 orders, 1324 shares filled).

**Problems / notes.**
- First version of the strategy followed SPEC 3.6 literally (refresh a make order after 20 ticks) and came out *below* the naive bot (461 vs 837 on seeds 0-19). Investigated: the refresh loses queue priority (D21). Logged rather than hidden.
- The BOND take rule never fires in the default market (no marketplace order is on the wrong side of 1000, informed traders only trade through true fair value). It is unit-tested but earns nothing here.
- The hook that blocks `rm` was not worked around; scratch smoke CSVs are covered by a `.gitignore` line instead of being deleted.
- Sizes: `data/runs/*_dev` for the 7 new runs are small (a few MB each).


### Step 3 / M3: ADR pairing, ETF arbitrage, main tables (2026-12-09 / 2026-12-10)

**Built.** `bot/adr.py` (pair take, convert, optional quotes with A-S skew and CS hedge), `bot/etf.py` (basket edge, unit-by-unit book walk, convert), `bot/legs.py` (mid, book walk, `pair_walk`, `requote`, `cancel_crossed`, shared with `bond.py`), `bot/risk.py` extended (`exposures`, `Legging`), `bot/main.py` (adr and etf registered, legging backstop, `delay`, `--config`), `bot/client.py` (shares sent per strategy, `notes` for the entry log, `unsend`), per-strategy attribution in `scripts/run_sessions.py` (`pnl_<bond|adr|etf|other>`, `shares_sent_*`, `shares_filled_*`, `fill_rate_*`, and the runner asserts that the sub-ledgers sum to the exchange PnL within 1e-6), `maxexp_<leg>` in `exchange/server.py`, and three new `scripts/summarize.py` modes (`main`, `by-strategy`, `edge-check`). Tests: `tests/test_adr.py` (15), `tests/test_etf.py` (13), `tests/test_arb_session.py` (9), `tests/world.py` (helper: a real `Engine` plus a `BotState` kept in sync, so strategy messages are replayed against the exchange's own rules).

**Tests.** `PYTHONNOUSERSITE=1 python -m pytest -q tests` gives 140 passed in 12 s. What they check beyond the SPEC list: the take threshold at the exact boundary for several margins (ADR gap > 1 + m, ETF edge per unit > 10 m, hand-computed basket values); walking levels stops at the first share or unit that does not pay and prices each leg at its worst level; limit room caps every leg (ADR 10, ETF in units of 10, each stock leg); thin books (9 ETF for sale, 1 AAA on the bid) give no trade; converts fire at Q and never below, in the right direction, only for whole units, and are shrunk or skipped when the BOND leg would breach its limit; take before convert; 300 random books replayed on the real engine each for ADR and ETF: no reject, every take fills fully, nothing rests, limits hold, and the ETF position stays exactly hedged; own quote in the way is cancelled before the take (0 self-trades); legging flattens after 2 ticks and not before, skips a leg a strategy traded, respects the tolerance, and catches a hedge whose order was dropped; attribution of a hand-built ledger (sub-ledgers add up to cash plus marked positions); real 500-tick sessions of `bond_adr` and `full` over TCP (0 rejects, 0 self-trades, bot books equal the exchange's, zero net exposure to CS/AAA/BBB/CCC at every tick, every limit held at every tick, convert fees equal the exchange's); same seed gives the same log hash and the same fair path and maker stream as a BOND-only run. **Mutation checks**: 15 deliberate breaks, 14 caught by a failing test (ADR ignores the fee, ADR convert sides swapped, ADR converts below Q, ETF forgets the BOND leg, ETF cheap/rich sign swapped, ETF ignores the fee, ETF convert skips the limit pre-check, ETF tests total instead of marginal edge, `pair_walk` ignores the room cap, `pair_walk` prices every share at the best ask, own quote not cancelled, legging never fires, exposure nets the wrong ETF weight, attribution drops the convert fee). The one miss is an equivalent mutant (`pair_walk` skipping to the next level instead of stopping: asks only rise, so the next level fails too).

**Tuning** (dev seeds 0-49 only, `taskset -c 8-15`, 4 workers; `python scripts/sweep.py --config <c> --seeds 0:50 --out results/tuning_*_m3.csv --set ...`; the first BOND-only grid is `results/tuning_bond_m2.csv`). Mean PnL:

| stage | grid | result (mean dev PnL) | file |
|---|---|---|---|
| ADR (BOND 30/50) | m {0,1,2} x Q {5,10}, no quotes | m 0, Q 10: 1499.5; m 1: 1457.8; m 2: 1420.8; Q 5 is 67 / 49 / 45 worse | `tuning_adr_m3.csv` |
| ADR quotes | carry (`hedge_above`) {0,3} x gamma {0, 3e-4, 1e-3} | hedge 0: 1559.1 for every gamma; hedge 3: 1551.1 / 1562.6 / 1562.6 | `tuning_adr_make_m3.csv` |
| ADR quotes | carry 6 x gamma {0, 3e-4, 1e-3} | 1535.1 / 1555.4 / 1554.9 | `tuning_adr_make6_m3.csv` |
| ETF (full) | m {0,1,2} x Q {20,50} | Q 50: 1876.3 / 1814.6 / 1752.5; Q 20: 1631.2 / 1596.1 / 1580.1 | `tuning_etf_m3.csv` |
| ETF (full) | m {-1,0} x Q {50,100} | m 0, Q 100: 1996.4 (best); m -1: 1823.9 (Q 50), 1877.3 (Q 100) | `tuning_etf2_m3.csv` |
| BOND with the ETF | k {30,50} x soft {50,70} | 30/50: 1996.4; 30/70: 2088.1; 50/50: 2001.2; 50/70: 2118.2 | `tuning_bond_full_m3.csv` |

Chosen: ADR Q 10, m 0, quotes on (k 5, carry 3, gamma 3e-4); ETF Q 100, m 0; BOND k 50, soft 70. See D26-D30 for the reasons and for what is and is not significant.

**Main table (test seeds 1000-1099, N = 100, T = 2000)**, produced by `taskset -c 8-15 python scripts/run_sessions.py --config <c> --seeds 1000:1100 --workers 4` for `naive_bond random_taker bond_only bond_final bond_adr full` (log `logs/m3_test_runs.log`, load average 30-35, 11-17 s per 100 sessions), then `python scripts/summarize.py main --runs random_taker_test naive_bond_test bond_only_test bond_final_test bond_adr_test full_test --out results/summary_main.csv --pair bond_final_test:naive_bond_test --pair bond_adr_test:bond_final_test --pair full_test:bond_adr_test --pair full_test:bond_final_test --pair full_test:naive_bond_test --pair-out results/paired_main.csv`. Sharpe is per session (mean / std), max inventory is % of the limit of the most-used symbol:

| run | strategies | mean PnL | 95% CI | median | std | Sharpe | P(PnL<0) | max inv % (max / median) | fill rate | converts / session | limit rejects | self-trades | blow-outs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| random_taker | random taker | -4390.66 | [-4536.5, -4247.6] | -4384.3 | 746.2 | -5.88 | 1.00 | 100 / 100 | 1.000 | 0 | 0 | 0 | 0 |
| naive_bond | fixed 999/1001, size 10 | 844.41 | [834.6, 854.1] | 840.0 | 50.0 | 16.88 | 0 | 100 / 57 | 0.982 | 0 | 0 | 0 | 0 |
| bond_only (M2 params) | BOND 30/50 | 1346.92 | [1313.6, 1380.4] | 1354.5 | 169.8 | 7.93 | 0 | 60 / 58 | 0.594 | 0 | 0 | 0 | 0 |
| bond_final | BOND 50/70 | 1449.21 | [1417.2, 1481.4] | 1453.0 | 161.6 | 8.97 | 0 | 80 / 77 | 0.547 | 0 | 0 | 0 | 0 |
| bond_adr | BOND + ADR | 1687.70 | [1653.9, 1722.0] | 1689.4 | 172.4 | 9.79 | 0 | 100 / 100 | 0.398 | 1.68 | 0 | 0 | 0 |
| **full** | BOND + ADR + ETF | **2158.33** | [2110.1, 2208.3] | 2146.9 | 247.3 | 8.73 | 0 | 100 / 100 | 0.452 | 2.24 | 0 | 0 | 0 |

Paired differences on the same seeds (`results/paired_main.csv`; Delta = first minus second): bond_final - naive_bond +604.80 [575.9, 634.3]; bond_adr - bond_final +238.49 [225.9, 251.2]; **full - bond_adr +470.63 [432.6, 510.3]**; full - bond_final +709.12 [666.6, 753.6]; full - naive_bond +1313.92 [1267.9, 1361.6]. The first is better on every one of the 100 seeds in each pair. "Max inventory 100%" is ADR and CS (limit 10): the ADR position is at its limit on 27% of logged ticks. In shares (`full_test`): BOND 80, CS 10, ADR 10, ETF 100, AAA 20, BBB 30, CCC 20; net exposure to CS up to 8 (the carried quote fills), to AAA/BBB/CCC exactly 0.

**By strategy** (`python scripts/summarize.py by-strategy --runs full_test --out results/by_strategy.csv`): BOND 1451.80 [1420.5, 1482.9] (67.3% of the total, Sharpe 9.15, fill rate 0.550); ADR 238.49 [225.9, 251.2] (11.0%, Sharpe 3.73, 1.68 converts/session; fill rate 0.119 because the passive quotes are rarely filled); ETF 468.04 [431.4, 506.7] (21.7%, Sharpe 2.40, 0.56 converts/session, fill rate 1.000). The ADR line equals the paired bond_adr - bond_final difference exactly; ETF is 2.6 below the paired full - bond_adr difference, which is the BOND leg the BOND market maker unwinds at edge (the ETF's own ledger holds that leg at 1000). Attribution adds to the exchange PnL in every session (max |diff| = 0.0).

**Reference comparison** (`python scripts/summarize.py edge-check --runs full_test bond_adr_test --out results/edge_check_m3.csv`): realised edge per share of each entry against the edge predicted from the book at entry. ADR: 716 entries, 2.37 shares each, predicted at the touch 1.320, after walking levels 1.280, realised 1.280, gap to the walk-adjusted prediction 0.0 (max |gap| 0.0), gap to the touch prediction -0.04. ETF: 2324 entries, 10.09 ETF each, predicted 1.237 / 1.227, realised 1.227, gaps 0.0 and -0.01. All entries are balanced (both legs filled alike), so the realised edge cannot differ from the prediction here. That is D25: it validates the accounting, it does not say anything about real legging.

**Latency probe** (dev seeds, not a reported table; `taskset -c 8-15 python scripts/run_sessions.py --config full_delay1 --seeds 0:50 --workers 4`; `results/summary_m3_dev.csv`, `results/paired_m3_delay_dev.csv`): with the strategies reading the books one tick late, `full` falls from 2118.17 to 1678.88 (paired -439.29, CI [-544.0, -344.3], worse on 98% of seeds). BOND is unchanged (1433.8), ADR holds (221.6, mostly its quotes) and **the ETF falls from 456.6 to 23.5 with a worst session of -1139.5**: stale ETF legs miss, the exposure rests for a tick or two and the backstop flattens it at the spread. 0 rejects, 1 self-trade in 1 session, net exposure to CS up to 8, to the basket stocks up to 6.2. The safety layer works, and it is what makes the ETF strategy fragile in a market where the bot is not first. Step 4 should rerun this on test seeds as a robustness line.

**Runtime and memory.** `full` median 0.65 s per 2000-tick session on test seeds (0.77 s on dev, max 2.15 s with load), load average 31; 20 sessions on 2 workers: 6.7 s wall, peak RSS 149 MB (`/usr/bin/time -v`). Rerunning dev seeds 0-19 with 2 workers gives the same log hashes and PnL as the 4-worker run, so results do not depend on the worker count. Demo: `python -m exchange.server --seed 1 --port 25022` and `python -m bot.main --port 25022 --config full` gave bot PnL 2478.51, the same as seed 1 in `results/sessions/full_dev.csv`.

**Dev vs test.** Dev (`results/summary_m3_dev.csv`, N = 50): bond_final 1432.42, bond_adr 1659.07, full 2118.17. Test: 1449.21, 1687.70, 2158.33. The test numbers are 1-2% higher; no sign that the dev tuning overfit.

**Honest limits to carry into the README.**
- The bot always acts before the marketplace in a tick, so its arbitrage fills are certain and the informed traders cannot beat it to a gap. A real marketplace gives no such guarantee (see the latency probe).
- ADR and ETF profit depends on the dislocation parameters (`sd_d` 3 and 4) and on stale maker quotes (30-tick life). The `no_dislocation` robustness run in step 4 shows what is left without them.
- Max inventory is 100% because ADR/CS have a limit of only 10. The ETF reaches its limit of 100 too (D29), a cost of Q = 100.
- The ADR and ETF Sharpe ratios (3.7, 2.4) are much lower than BOND's (9.1): they are less steady.
- Skew adds nothing that can be told from noise (D27); the step-4 ablation will most likely show that again, and the README should say it.

**Problems / notes.**
- First tuning pass left `bond_adr_dev` overwritten after the BOND retune (the config changed from 30/50 to 50/70); fixed by adding `bond_adr_s30` for the ADR-stage pairing, and rerunning the probes. Files `results/paired_m3_dev.csv` (ADR-stage pairs) and `results/paired_m3_delay_dev.csv` are the regenerated ones; the earlier `paired_m3_adr_dev.csv` was deleted.
- `data/runs/{smoke,full_rss,full_smoke}` are scratch directories (gitignored). The guard hook blocks `rm -r` so they stay.
- Self-trades happened only in the delayed-book probe (1 in 50 sessions): an order built from a stale book can cross our own quote that has appeared since. `cancel_crossed` uses the same stale book there. Not a problem with real-time books.
- BOND take rule still never fires (unchanged from step 2).
- Step 4 notes: use `bond_final` as the BOND baseline; ablations to define as configs (`full_no_bond`, `full_no_adr`, `full_no_etf`, `full_no_skew` = `gamma: 0`, `full_no_convert`); the interaction without BOND market making is that the ETF's BOND leg then sits unwound (the ETF convert needs BOND room); `delay` exists for a latency line; `scripts/summarize.py` has `main`, `by-strategy`, `edge-check`; the 100-seed plot needs `data/runs/*_test/ticks.parquet` (kept locally, gitignored).
