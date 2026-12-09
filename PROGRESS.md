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
