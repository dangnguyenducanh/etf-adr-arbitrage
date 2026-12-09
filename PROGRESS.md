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
