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

## Log

(empty: build starts at step 1)
