# SPEC: etf-adr-arbitrage

The contract the build follows. Owner: GitHub `dangnguyenducanh`. Written 2026-12-09.
Rules from `_briefs/TEAM_RULES.md` apply everywhere (env paths, CPU pinning, caps, honesty, git).
Where this spec and the owner's prompt differ, this spec wins; the reason is in PROGRESS.md "Decisions".

---

## 1. Goal and interview story

**What we build.** A small electronic exchange (Python `asyncio`, line-delimited JSON over TCP) with
price-time-priority order books, position limits and ADR/ETF conversions, a seeded market simulator
behind it, and a trading bot that runs three strategies against it: BOND market making, ADR pairing,
and ETF creation/redemption arbitrage. It is a rebuild of the exercise Jane Street runs in its
Electronic Trading Challenge (ETC), with the exchange written by us too.

**Question it answers.** How much can a bot that knows the conversion relationships (1 ADR = 1 CS,
10 ETF = 3 BOND + 2 AAA + 3 BBB + 2 CCC) earn after conversion fees, inside hard position limits,
against noise traders and faster informed traders? Which strategy earns it, and what does each one add?

**Why a quant firm cares.** ETF market making and creation/redemption is a core business at Jane
Street, Optiver and Citadel Securities. The project shows the whole chain: matching-engine rules
(price-time priority, partial fills, limit checks that count resting orders), fair value from a
liquid leg, arbitrage net of fees, conversions used to recycle position limits, inventory skew
(Avellaneda-Stoikov), and an honest evaluation: fixed seeds, held-out test seeds, paired ablations, sanity bots.

Three talking points the owner should be able to defend:
1. **Pennying.** It captures the same uninformed flow as quoting 999/1001, at a better price.
2. **Conversions recycle limits.** A hedged pair (long ADR, short CS) is worth 0 at the close. We only
   convert to free up limit for the next trade, so the fee is the price of that limit.
3. **Lock-step simulation.** Every session is exactly reproducible from its seed and does not depend
   on host load.

**Target CV bullet** (placeholders filled only from `results/headline.json`, see section 6):
> Built a price-time-priority matching engine and a trading bot for bond, ADR and ETF arbitrage with
> conversion fees and position limits; earned [X] simulated PnL per session over [N] sessions with max
> inventory [Y], using fair-value market making, ADR pairing and ETF creation/redemption.

---

## 2. Data

There is **no external dataset**. All market data comes from our own simulator, seeded per session.
External sources are references for the rules and the method only. Nothing is downloaded at build time.

### 2.1 Reference sources (checked reachable from this host on 2026-12-09)

| Source | URL | Status | What we take from it |
|---|---|---|---|
| ETC 2020 handout (copy in a public repo, no licence) | https://raw.githubusercontent.com/jiayushe/jane-street-etc/HEAD/challenge/etc.html | 200, 32 KB | Protocol messages, position limits, fees, basket, limit rule, PnL rule, blow-out at -30,000, book depth 15 (sections "Risk limits", "Profit and loss", "The exchange protocol", "Orders", "Public feed", "Available symbols") |
| kvyuan/JaneSteetETC | https://github.com/kvyuan/JaneSteetETC | 200, no licence | ADR pairing and ETF arbitrage description (README), thresholds 2 and 150 in its code |
| manoflearning/jane-street-etc | https://github.com/manoflearning/jane-street-etc | 200, no licence | BOND 999/1001 write-up; last-trade ±2 market making; inventory cap ±30 |
| yafet-a/Jane-Street-FTTP-Trading-Bot | https://github.com/yafet-a/Jane-Street-FTTP-Trading-Bot | 200, no licence | Pennying; CS mid as ADR fair value; $3,394,715 over 12 rounds |
| EnriqueKhai/JaneStreetETC22 | https://github.com/EnriqueKhai/JaneStreetETC22 | 200, BSD-3 | ADR arb ~$300/round; fee 10 (ADR) and 100 (ETF) |
| Avellaneda & Stoikov (2008), *High-frequency trading in a limit order book*, Quant. Finance 8(3):217-224 | https://math.nyu.edu/inmemoriam/avellaneda/HighFrequencyTrading.pdf | 200, 423 KB | Eq. (1) mid-price model, eq. (8)/(29) reservation price, eq. (30) spread, Tables 1-3 |
| Glosten & Milgrom (1985), J. Financial Economics 14:71-100 | (cited, not fetched) | - | Why informed vs uninformed flow creates adverse selection for a market maker |
| Candidate resume (Alexandra Sanchez) | https://designftw.csail.mit.edu/submissions/hw5/hw5-alexsanc123/homepage/images/resume.pdf | **404** | Context only ("over $20,000 within minutes"), quoted from the brief |

**Licence limits.** The reference repos have no licence (all rights reserved), except JaneStreetETC22
(BSD-3). **We copy no code from any of them.** We restate the handout's facts (limits, fees, basket)
and cite it. We do not redistribute the handout text. Symbol names are generic so the repo does not
look like it trades real securities.

**Fallback if a reference URL dies.** Every fact we use is restated in this spec (tables below). The
build never needs the network.

### 2.2 Generated data: layout and schema

```
data/runs/<run_name>/ticks.parquet   # gitignored; one row per (seed, t) every 10 ticks
data/runs/<run_name>/fills.parquet   # gitignored; one row per bot fill or conversion
results/sessions/<run_name>.csv      # committed; one row per session (100 rows max, < 100 KB)
results/*.csv, results/headline.json, results/pnl_over_time.png   # committed summaries
```
`<run_name>` = `<config>_<dev|test>`, e.g. `full_test`.

- `ticks.parquet`: `seed, t, pnl_mtm, pnl_bond, pnl_adr, pnl_etf, pnl_other, q_<SYM>... , fair_<SYM>...`
- `fills.parquet`: `seed, t, kind(fill|convert), order_id, strategy, purpose(make|take|hedge|flatten|convert), symbol, dir, price, size, fee, fair_at_t`
- `sessions/<run_name>.csv`: `seed, config, ticks, pnl_final, pnl_min, blown_out, cash, q_final_<SYM>..., maxabs_<SYM>..., max_inv_pct, n_orders, shares_sent, shares_filled, fill_rate, n_cancels, n_converts, conv_fees, n_reject_limit, n_reject_other, n_self_trades, pnl_<strategy>..., fill_rate_<strategy>..., runtime_s, load1`

Size: about 1,200 test sessions + 750 dev sessions, each 200 tick rows and a few hundred fill rows.
Estimate < 300 MB on disk (budget 1 GB).

### 2.3 Known biases of simulated data (go in the README "Data notes and limits")
- We wrote the marketplace. Profit depends on its parameters, mainly on how far the illiquid legs
  drift from fair value (`dislocation`) and on how active the informed traders are. Robustness runs
  (section 7) report this sensitivity. The simulator parameters are frozen before any strategy code is written.
- One bot per session. ETC matchups put two teams against the marketplace. We have no competing
  market maker, so our fill share is optimistic. The `tight_books` run is a partial stand-in.
- Latency is one tick for the bot. Informed traders act in the same tick the fair value moves, so
  they are faster than the bot by design.
- Published ETC PnLs come from Jane Street's private marketplace. They are **not comparable** to ours.
  The README quotes them as context only.

---

## 3. Method

### 3.1 Symbols, limits, conversions (mirrors the ETC handout; generic names)

| Our symbol | ETC analogue | Type | Position limit | Fair value | Liquidity |
|---|---|---|---|---|---|
| BOND | BOND | bond | 100 | constant 1000 | high |
| CS | VALBZ | common stock | 10 | random walk | high |
| ADR | VALE | ADR of CS | 10 | = CS fair | low |
| AAA | GS | stock | 100 | random walk | high |
| BBB | MS | stock | 100 | random walk | high |
| CCC | WFC | stock | 100 | random walk | high |
| ETF | XLF | ETF | 100 | basket NAV / 10 | low |

Conversions (handout, "Available symbols"):
- **ADR:** 1 ADR <-> 1 CS, **fee 10 per conversion** whatever the size.
- **ETF:** 10 ETF <-> 3 BOND + 2 AAA + 3 BBB + 2 CCC. Size must be a **multiple of 10**, **fee 100 per conversion**.
- `convert` with `dir=BUY` means you receive the ADR/ETF and give the basket. `SELL` is the reverse.
  Both directions pay the fee. A conversion either fully succeeds (ack) or is rejected. It never partly succeeds.

### 3.2 Exchange rules

- **Order book (price-time priority).** Bids sorted high to low, asks low to high. FIFO inside a price
  level by arrival sequence number. An incoming order that crosses trades **at the resting order's
  price**, walking levels until filled or no longer crossing. The remainder rests (all orders are
  GTC limit orders, as in ETC). Self-trades are allowed by the engine, as in ETC. The marketplace is one
  account standing in for many participants. The bot avoids self-trades, and we count them (expected 0).
- **Validation and rejects** (`reject` carries `order_id` and an error string): `UNKNOWN_SYMBOL`,
  `MARKET_CLOSED`, `BAD_PRICE` / `BAD_SIZE` (must be integers with 0 < x < 1,000,000), `DUPLICATE_ORDER_ID`,
  `LIMIT:POSITION`, `BAD_CONVERT_SIZE`, `NOT_CONVERTIBLE`, `RATE_LIMIT` (> `max_msgs_per_tick` = 50
  bot messages in one tick). Malformed JSON or a message without an order id gets `error`.
- **Position-limit rule** (handout, "Risk limits"). Here q = position, B = total open buy size in the
  symbol, S = total open sell size, L = limit. A new order is rejected unless
  `BUY:  q + B + size <= L`   and   `SELL: q - S - size >= -L`.
  For a convert with position changes Δ_s, every affected symbol must satisfy
  `q_s + Δ_s + B_s <= L_s` and `q_s + Δ_s - S_s >= -L_s`.
  (The handout only says a conversion may not "put you over any position limit". We also count
  resting orders, so the invariant `|q_s(t)| <= L_s` holds whatever fills later. Decision D9.)
- **Cancel** always answers `out`, even for an unknown id. If a cancel races a fill, two `out`s for one id are legal.
- **Book feed** is truncated to 15 levels per side, most aggressive first.
- **PnL** (handout, "Profit and loss"):
  `PnL_t = cash_t + Σ_s q_{s,t} · F_{s,t}`, where `cash_t = -Σ_fills sign·price·size - Σ conversion fees`
  and F is the hidden fair value. The exchange computes it. The bot never sees F.
- **Blow-out** (handout): if `PnL_t < -30,000`, cancel the bot's orders, flatten its positions at F_t,
  send `close` to the bot, and mark the session `blown_out`.

### 3.3 Protocol (ETC JSON protocol + two lock-step extensions)

Client to exchange (one JSON object per line, `\n` terminated):
```
{"type":"hello","team":"BOT"}
{"type":"add","order_id":N,"symbol":"SYM","dir":"BUY"|"SELL","price":N,"size":N}
{"type":"cancel","order_id":N}
{"type":"convert","order_id":N,"symbol":"ADR"|"ETF","dir":"BUY"|"SELL","size":N}
{"type":"ready","t":N}                       # extension: "I am done for tick t"
```
Exchange to client:
```
{"type":"hello","symbols":[{"symbol":"SYM","position":N},...,{"symbol":"USD","position":N}],"ticks":T}
{"type":"open","symbols":[...]}   {"type":"close","symbols":[...]}   {"type":"error","error":"MSG"}
{"type":"book","symbol":"SYM","buy":[[price,size],...],"sell":[[price,size],...]}
{"type":"trade","symbol":"SYM","price":N,"size":N}
{"type":"ack","order_id":N}   {"type":"reject","order_id":N,"error":"MSG"}
{"type":"fill","order_id":N,"symbol":"SYM","dir":"BUY","price":N,"size":N}
{"type":"out","order_id":N}
{"type":"tick","t":N}                         # extension: end of tick t's market data
```
On the last tick (or after a blow-out) `close` is sent before `tick(t)`, so `tick` always ends a chunk and
the bot knows right after it whether another `ready` is due (Decision D17).
`hello` also carries `ticks` (session length T), which the skew formula needs. **No message ever
carries a fair value or the seed.** A test checks this.

### 3.4 Lock-step clock (why sessions are reproducible)

The session is T discrete ticks (`T = 2000`, about 0.15 s each if mapped onto a 5-minute ETC round).
The server runs one loop, with no other tasks touching the book:
1. **Bot phase.** Read the bot's messages in arrival order and process each at once (ack/reject/fill/out
   go out immediately), until `ready(t)`. TCP keeps one connection's order, so this phase is deterministic.
2. **Fair update** (section 3.5). Expire marketplace maker orders older than `maker_order_life` = 30 ticks.
3. **Marketplace**, symbols in config order. For each symbol: informed traders first, then makers, then takers.
4. **Mark to market, check blow-out, log** (every 10 ticks to `ticks.parquet`, every tick in memory for max inventory).
5. **Publish**: `trade` messages in the order they happened, then one coalesced `book` per symbol that
   changed this tick, then `tick(t)`.

Determinism rules: no wall clock in any decision (exchange or bot); `PYTHONHASHSEED=0` in the runner;
never iterate over a set of strings; RNG only from per-component `numpy.random.Generator(PCG64)` streams
spawned from `SeedSequence(seed)`: 0 = fair walks, 1 = dislocation, 2 = makers, 3 = takers, 4 = informed.
**Every random draw is unconditional**: it is drawn even when the action is not possible. So the
fair-value path and the marketplace's random draws for a seed are the same whatever the bot does (common
random numbers, Decision D6). Ablations are then paired comparisons.

`--pace-ms N` (server CLI) sleeps N ms per tick for human demos. Results never come from paced runs.

### 3.5 Market simulator (`exchange/market.py`)

Fair values (hidden):
- `F_BOND = 1000` always (handout).
- `F_s,t+1 = F_s,t + σ_s ε_t`, ε ~ N(0,1), for s in {CS, AAA, BBB, CCC}. This is the discrete form of
  A-S eq. (1), `dS_u = σ dW_u` (arithmetic Brownian motion).
- `F_ADR,t = F_CS,t` (handout: "fair value ... always equal across the two").
- `F_ETF,t = (3·F_BOND + 2·F_AAA + 3·F_BBB + 2·F_CCC) / 10` (handout basket). The ETF has its own
  volatility `σ_ETF = sqrt((2σ_AAA)² + (3σ_BBB)² + (2σ_CCC)²)/10 = 0.261` per tick at default σs.

Perceived price for the illiquid legs (the source of mispricing):
- `P_s,t = F_s,t + d_s,t` for s in {ADR, ETF}; for the other symbols `P = F`.
- `d_{t+1} = (1-φ) d_t + σ_d ε_t` (AR(1), discrete Ornstein-Uhlenbeck). Its stationary standard deviation
  is `sd_d = σ_d / sqrt(1-(1-φ)²)` (standard AR(1) result). The config gives `sd_d`, and the code derives
  `σ_d`. `d_0` is drawn from the stationary law, so there is no burn-in.

Agents (all trade from one `MARKET` account with no limits; Glosten-Milgrom-style mix of uninformed and informed flow):
- **Makers (uninformed liquidity).** Each tick, a Poisson(λ_s) number of orders per symbol. Side is a fair
  coin. Price is `round(P - h)` for buys and `round(P + h)` for sells, with h ~ U{h_lo..h_hi}. Size ~ U{1..m}.
  The order is cancelled after 30 ticks.
- **Takers (uninformed demand).** With probability μ_s per tick: random side, size ~ U{1..m_take},
  priced at the best opposite level. They take only that level, and any remainder is cancelled at once (IOC).
- **Informed traders.** With probability ι_s per tick: if `best_ask < F - θ`, buy U{1..m_take} at the
  best ask; else if `best_bid > F + θ`, sell at the best bid. They use the **true** F. These are the
  traders who pick off stale quotes, the bot's included.

Default parameters (frozen in `configs/default.yaml` at the end of build step 1; any later change
reruns everything and is logged):

| sym | F0 | σ/tick | λ makers | h range | size | μ takers | take size | ι informed | θ |
|---|---|---|---|---|---|---|---|---|---|
| BOND | 1000 | 0 | 1.0 | 1-5 | 1-20 | 0.15 | 1-10 | 0.05 | 1 |
| CS | 2000 | 0.5 | 1.0 | 1-4 | 1-10 | 0.20 | 1-5 | 0.10 | 1 |
| ADR | =CS | - | 0.4 | 2-8 | 1-5 | 0.05 | 1-3 | 0.03 | 2 |
| AAA | 4000 | 0.8 | 0.8 | 1-5 | 1-10 | 0.15 | 1-5 | 0.10 | 1 |
| BBB | 3000 | 0.6 | 0.8 | 1-5 | 1-10 | 0.15 | 1-5 | 0.10 | 1 |
| CCC | 2500 | 0.5 | 0.8 | 1-5 | 1-10 | 0.15 | 1-5 | 0.10 | 1 |
| ETF | 2500 | (0.261) | 0.4 | 2-10 | 1-10 | 0.05 | 1-10 | 0.03 | 2 |

Dislocation: ADR `φ=0.02, sd_d=3.0`; ETF `φ=0.02, sd_d=4.0`.
Build step 1 may retune these only to pass the sanity checks in section 5 (books never empty for more
than 5% of ticks; random taker loses). It records the final values in PROGRESS. (Done: λ for ADR and ETF
raised to 0.4, see PROGRESS D16.)

### 3.6 Bot (`bot/`)

**State** (`bot/client.py`): positions (from `hello`, then `fill` and convert `ack`), open orders
`{id: symbol, dir, price, remaining, strategy, purpose, t_sent}`, books, last trade per symbol.
**Book ex-self:** the bot subtracts its own resting size at each price before using the book. Without
this it would "penny" itself. Unacked orders count toward limit usage. Order ids count up from 1.
Every order carries a strategy tag, and the runner writes the tags to `fills.parquet`.
Strategies are **pure functions** `decide(state, params) -> [Add|Cancel|Convert]`, called once per tick
in a fixed order (bond, adr, etf). The risk layer filters their output.

Notation: `bid_s`, `ask_s` = best ex-self prices; `mid_s = (bid_s + ask_s)/2`, or the last trade if one
side is empty (no trade yet means skip). Q = conversion batch size; m = extra margin; all in price units.

**BOND (fair value market making; handout "Step 1")**
- Take: buy every ask level `< 1000`; sell every bid level `> 1000`. Edge per share = `|1000 - p|`.
- Make (pennying): `bid = min(bid_BOND + 1, 999)` (999 if no bid); `ask = max(ask_BOND - 1, 1001)`
  (1001 if no ask). Size `k_bond` (default 10).
  Why: takers hit the best price. If we are best at 996 instead of 999, we get the same uninformed
  flow at 4 per share instead of 1. BOND has no informed flow because its fair value never moves.
- "When safe": if `q_BOND > soft_bond` (default 50), stop bidding and offer at 1000. Mirror this when short.
  A trade at 1000 has zero edge at a known fair value, so it frees limit for free.
- Identity check (BOND-only runs): `PnL = Σ_fills sign·size·(1000 - p)` exactly.

**ADR pairing (handout "Step 2"; kvyuan README; yafet-a)**
- Fair: `F̂_ADR = mid_CS` (the liquid leg prices the illiquid one).
- Conversion cost per share `c = fee_ADR / Q_ADR` (default `Q_ADR = 10`, so `c = 1.0`).
- Cheap ADR: if `ask_ADR < bid_CS - c - m_adr`, buy n ADR at `ask_ADR` **and** sell n CS at `bid_CS`
  in the same tick, with `n = min(ask size, CS bid size, ADR buy room, CS sell room)`.
  Locked edge per share = `bid_CS - ask_ADR - c`. Rich ADR is the mirror case
  (`bid_ADR > ask_CS + c + m_adr`: sell ADR, buy CS).
- Convert: when `min(q_ADR, -q_CS) >= Q_ADR`, send `convert ADR SELL k` (ADR becomes CS, both legs go to flat).
  Mirror with `BUY`. Total cost of one convert = `fee_ADR`.
- **No convert at the close.** ADR and CS share one fair value, so a hedged pair is worth 0 at
  mark-to-market. Converting has one purpose: to recycle the ±10 limit for the next trade (Decision D8).
- Optional `adr.make` (default off; tried on dev seeds): passive ADR quotes at `r ± h_adr` with
  `h_adr = c + (ask_CS - bid_CS)/2 + 1`. A fill gets hedged in CS at the touch next tick.

**ETF creation/redemption (handout "Step 3"; kvyuan README)**
- NAV per ETF share from the market: `N̂ = (3·1000 + 2·mid_AAA + 3·mid_BBB + 2·mid_CCC) / 10`. BOND is
  valued at its known 1000.
- Executable edge per 10-ETF unit, with `c_etf = fee_ETF / Q_ETF` per ETF share (default `Q_ETF = 50`, so `c_etf = 2`):
  - Cheap ETF (buy ETF, redeem it into the basket, sell the basket): `E_cheap = (3000 + 2·bid_AAA + 3·bid_BBB + 2·bid_CCC) - 10·ask_ETF - 10·c_etf`.
  - Rich ETF (buy the basket, create ETF from it, sell ETF): `E_rich = 10·bid_ETF - (3000 + 2·ask_AAA + 3·ask_BBB + 2·ask_CCC) - 10·c_etf`.
  - Trade u units (10u ETF) when `E > 10·m_etf`. Cheap case: buy 10u ETF and sell 2u AAA, 3u BBB, 2u CCC
    at the touch. u is capped by top-of-book depth and by limit room on every leg.
- **The BOND leg is not hedged.** Its fair value is a known constant, so holding it carries no price
  risk. The conversion leaves us long (or short) 3u BOND, and the BOND market maker unwinds it at ≥ +0 edge (Decision D7).
- Convert: when the hedged ETF inventory is at least `Q_ETF`, send `convert ETF SELL Q_ETF` (cheap case;
  ETF goes to basket, AAA/BBB/CCC shorts go to flat, BOND +0.3·Q_ETF), or `BUY` in the rich case.
  This also requires BOND limit room.
- ETF limit 100 with `Q_ETF = 50` allows one convert batch plus one in flight. The Q sweep (section 7)
  tests the fee-per-share vs limit-usage trade-off: Q ∈ {10, 20, 50, 100}.

**Risk (`bot/risk.py`)**
- **Limit pre-check** = the exchange rule from section 3.2, applied to positions plus open plus unacked
  orders. Target: **0 `LIMIT:POSITION` rejects** in every run.
- **Inventory skew** (A-S eq. (29), `r(s,t) = s - q·γ·σ²·(T - t)`). For any quoting strategy we use
  `r = F̂ - e·γ·σ̂²·(T - t)`. Here e is the **net exposure** to that fair-value driver: `q_ADR + q_CS` for
  the CS/ADR pair, and `q_i + (w_i/10)·q_ETF` for basket stock i. σ̂² is an EWMA of squared mid changes
  per tick (half-life 100 ticks), and T - t is the number of ticks left. BOND has σ = 0, so it uses
  the soft-limit rule instead. γ is tuned on dev seeds from {0, 1e-4, 3e-4, 1e-3}. Quotes are
  `floor(r - h)` / `ceil(r + h)`, then clipped by the strategy's own edge rule.
- **Stale orders.** Cancel a `make` order when its price is no longer the target or its age is over 20
  ticks. Cancel `take`/`hedge` orders after 1 tick (IOC emulation, since the exchange only has GTC orders).
- **Legging.** If a hedge leg did not fill, `|e|` stays above 0. After 2 ticks, cross the spread in the
  liquid leg to flatten (`purpose=flatten`). The README reports residual exposure.
- Never send an order that would cross the bot's own resting order. Stay under 50 messages per tick.

*Step 4: messages leave the bot with every cancel first (PROGRESS D36), so a re-quoted bid cannot trade with the old ask. `Adr` and `Etf` take `convert` (default true) for the `full_no_convert` ablation.*

*Step 3 final parameters and the changes from the defaults above are in PROGRESS D25-D33 (ADR quotes on with carry 3 and gamma 3e-4; ETF Q 100, m 0; BOND k 50, soft 70; walking several book levels; `risk.Legging`; `delay`).*

**Baselines (`bot/baselines.py`)**
- `idle`: connects and sends only `ready`. PnL must be exactly 0.
- `random_taker`: each tick, for each symbol, with probability 0.2 it buys or sells size 1 at the touch
  (crossing), limit-aware. With no edge, expected PnL ≈ −(half-spread × volume) < 0. This is the sanity
  check that the simulator does not give away money.
- `naive_bond`: fixed 999/1001, size 10, no pennying, no skew. This is the handout's Step 1 and what the
  reference repos describe.
- (optional, only if time) `lasttrade_mm`: quotes the last trade ±2 on every symbol (manoflearning's main strategy).

### 3.7 Metrics (definitions used everywhere)
- Session PnL `X_i` = exchange-side `PnL_T` (section 3.2), after fees, marked at hidden fair value.
- Mean PnL with a **95% percentile-bootstrap CI** (10,000 resamples, RNG seed 0). Also median, std, `P(PnL<0)`.
- **Sharpe across sessions** = `mean_i(X_i) / std_i(X_i)` (ddof=1). This is per-session, not annualised,
  and it matches the ETC goal of not doing badly in any single round.
- **Max inventory** `Y = max_i max_s max_t |q_{s,i,t}| / L_s` (in % of limit), from exchange-side positions
  at every tick. Also reported per symbol in shares (max and median over sessions), plus max |net exposure|.
- **Fill rate** = filled shares / shares sent in `add` orders (bot only), overall and per strategy.
- **Strategy attribution**: per-strategy sub-ledgers built from tagged fills and converts:
  `PnL_k = cash_k + Σ_s q_{k,s,T}·F_{s,T}`. Check: `Σ_k PnL_k = PnL_T` (|diff| < 1e-6) in every session.
- **Paired ablation effect** `Δ_i = X_i(full) - X_i(full minus k)` on the same seeds. Report mean Δ with a
  bootstrap 95% CI.

---

## 4. Repo layout

```
etf-adr-arbitrage/
├── SPEC.md  PROGRESS.md  README.md  requirements.txt  .gitignore
├── configs/
│   ├── default.yaml       # public: symbols, limits, conversions, ticks, rate limit
│   │                      # hidden: market (σ, F0, agents, dislocation) - the bot must not read this part
│   └── experiments.yaml   # named configs = bot flags/params + sim overrides
├── exchange/
│   ├── book.py            # OrderBook: price-time priority add/cancel/match, top-15 snapshot; pure, no I/O
│   ├── engine.py          # accounts, validation, limit checks, conversions, PnL marking, event log
│   ├── market.py          # fair values (RW + AR(1)), makers/takers/informed, CRN RNG streams
│   ├── protocol.py        # JSON-lines encode/decode/validate; message constants (bot imports only this)
│   └── server.py          # asyncio TCP server, lock-step loop; CLI: python -m exchange.server
├── bot/
│   ├── client.py          # asyncio client, BotState, book ex-self, order ids, dispatch, tag log
│   ├── risk.py            # limit pre-check, A-S skew, soft limits, stale cancel, legging flatten
│   ├── bond.py            # BOND market making + pennying
│   ├── adr.py             # ADR pairing + convert
│   ├── etf.py             # ETF creation/redemption arbitrage + convert
│   ├── baselines.py       # idle, random_taker, naive_bond (+ optional lasttrade_mm)
│   ├── dummy.py           # M1: connect, print books
│   └── main.py            # CLI: python -m bot.main --port P --strategies bond,adr,etf
├── scripts/
│   ├── run_sessions.py    # config x seeds; server + bot in one process over 127.0.0.1:0; Pool(workers)
│   ├── summarize.py       # results/*.csv + results/headline.json
│   └── plot_pnl.py        # results/pnl_over_time.png
├── tests/                 # test_book, test_engine, test_market, test_protocol, test_bot, test_session
├── results/               # committed: sessions/*.csv, summaries, headline.json, one plot (< 1 MB)
├── data/runs/             # gitignored
└── logs/                  # gitignored
```
Rules: `bot/` imports `exchange.protocol` only. A test greps for any other `exchange.*` import. Tests
are plain pytest. Async tests call `asyncio.run(...)`, so there is no pytest-asyncio dependency.

---

## 5. Milestones (owner's prompt) with acceptance checks

All runs: `taskset -c 20-23`, `PYTHONHASHSEED=0`, `OMP/MKL/OPENBLAS_NUM_THREADS=2`, `CUDA_VISIBLE_DEVICES=""`.
**Dev seeds 0-49** are for tuning and milestone 2. **Test seeds 1000-1099** are for every reported table
(Decision D5). Test seeds are never used to choose a parameter.

**M1. Exchange + tests + dummy bot**
- pytest covers: FIFO inside a level; better price first; trade at the resting price; partial fill
  leaves the remainder resting; multi-level sweep; cancel of an unknown id gives `out`; double `out`
  when a cancel races a fill; `out` after a full fill; the limit rule with open orders (both sides);
  ADR and ETF converts (positions, fee, `BAD_CONVERT_SIZE` for 15 ETF, rejects at the limit);
  duplicate id; closed market; `RATE_LIMIT`; protocol round-trip for every message type; malformed
  line gives `error`.
- Accounting: in every trade, buyer and seller cash/shares net to zero. `Σ_accounts cash + fees collected = 0`.
- Simulator reference values:
  - `F_ETF == (3·1000 + 2F_AAA + 3F_BBB + 2F_CCC)/10` and `F_ADR == F_CS` at every tick (exact).
  - Sample std of ΔF over 50×2000 ticks is within 2% of the configured σ for CS, AAA, BBB, CCC (expected sampling error about 0.2%).
  - Sample std of d is within 10% of `sd_d`.
  - Books on every symbol are non-empty on ≥ 95% of ticks.
- **CRN:** for the same seed, the fair path and the maker order stream are identical with `idle` and with `random_taker`.
- **Determinism:** two separate runs of seed 7 with `random_taker` give the same SHA-256 of the exchange event log.
- **No leak:** no message to the client contains `fair` or `seed`.
- Sanity: `idle` PnL == 0 exactly on 10 dev seeds. `random_taker` mean PnL < 0 with the 95% CI excluding 0 on dev seeds 0-49.
- Demo: `python -m exchange.server --seed 1 --port 25000 --pace-ms 20` and
  `python -m bot.dummy --port 25000` prints books. The output snippet goes in PROGRESS.
- Runtime: one 2000-tick session with `random_taker`, median of 5 on core 22, with `uptime`. If it is over
  10 s, drop T to 1000 and log a Decision.

**M2. BOND strategy alone, 50 dev seeds**
- Unit tests on `bond.decide` with hand-built books: bid ≤ 999 and ask ≥ 1001 except in flatten mode
  (exactly 1000); pennying stays inside the 999/1001 bound; no bid while `q > soft_bond`.
- Property test: for 1,000 random (positions, open orders, order) states, `risk.can_send` returns
  True exactly when `engine` accepts.
- `run_sessions --config bond_only --seeds 0:50` and `--config naive_bond --seeds 0:50`, logging PnL and inventory every tick.
- Checks: 0 limit rejects; every BOND fill has edge ≥ 0; the BOND PnL identity holds (|diff| < 1e-9);
  0 self-trades.
- PROGRESS table: mean/median/std PnL, Sharpe, max |q_BOND|, fill rate for naive vs pennying, plus
  the paired Δ CI. Expectation: pennying ≥ naive. If not, it goes in "What didn't work" with the numbers.

**M3. ADR then ETF; table by strategy**
- Unit tests: ADR/ETF `decide` trades only when edge > c + m; leg sizes match basket weights
  (2u/3u/2u); converts fire at `Q`, never with a partial or invalid size; no limit breach.
- Tuning on dev seeds (≤ 20 configs × 50 seeds): `k_bond`, `soft_bond`, γ, `m_adr`, `adr.make`, `Q_ETF`,
  `m_etf`. The chosen values and the grid go in PROGRESS and `configs/experiments.yaml`.
- Test seeds 1000-1099 for `bond_only`, `bond_adr`, `full`, `naive_bond`, `random_taker`, giving
  `results/summary_main.csv` and `results/by_strategy.csv`: PnL by strategy, Sharpe across sessions,
  max inventory, fill rate, converts per session.
- Checks: attribution sum (|diff| < 1e-6) in every session; 0 limit rejects; 0 self-trades; blow-outs
  counted (expected 0).
- Reference comparison: realised ADR edge per round trip vs the predicted `bid_CS - ask_ADR - c` at
  entry (mean gap reported; legging explains the rest).

**M4. Ablation (each strategy off, one at a time)**
- Test seeds 1000-1099: `full_no_bond`, `full_no_adr`, `full_no_etf`, `full_no_skew`, `full_no_convert`
  give `results/ablation.csv` with mean PnL, paired Δ vs `full` (95% CI), Sharpe, max inventory.
- Interaction note: without BOND market making, the ETF's BOND leg is not unwound. The table shows it.
- A-S reference: skew on vs off. A-S Table 1 (γ=0.1, 1000 sims) has the inventory strategy at profit
  65.0 vs 68.4 (-5%), std(profit) 6.6 vs 12.7 (-48%), std(final q) 2.9 vs 8.4 (-65%). Table 3 (γ=1):
  31.4 vs 44.0, std 5.0 vs 11.0, std(q) 1.7 vs 5.1. We expect the same direction (lower PnL std and lower
  inventory at a small mean cost). We report our ratios next to theirs. A different direction is
  investigated and written up.

**M5. README**
- Opens with the results table (from `results/summary_main.csv`), then the key plot, market design,
  strategies with the math above, ablation and robustness tables, "What didn't work" with numbers,
  reproduce steps (generic commands), data notes and limits (section 2.3), references.
- Every number names its source file and the command that produced it. The CV bullet is filled from
  `results/headline.json`.

---

## 6. Measurement plan for the CV bullet

| Placeholder | Metric | Protocol | Produced by |
|---|---|---|---|
| **[X]** | Mean session PnL of `full` (after conversion fees, marked at hidden fair value), with 95% bootstrap CI and median | Config `full`, test seeds 1000-1099, T = 2000 ticks, default market | `python scripts/run_sessions.py --config full --seeds 1000:1100 --workers 2`, then `python scripts/summarize.py` writes `results/headline.json: pnl_mean, pnl_ci95, pnl_median` |
| **[N]** | Number of sessions in that run | 100 (seeds 1000-1099); if the runtime check forces it, ≥ 50 | `headline.json: n_sessions` |
| **[Y]** | `max_i max_s max_t |q| / L_s` in % of limit, plus the symbol where it happens | Same run, exchange-side positions at every tick | `headline.json: max_inv_pct, max_inv_symbol, max_inv_by_symbol` |

Wording once filled: "earned $X mean simulated PnL per session (95% CI [a, b]) over N = 100 sessions
with max inventory Y% of the position limit". `[X]` stays empty until `headline.json` exists.

---

## 7. Experiments matrix, results tables, key plot

| Run | Bot | Market | Seeds | Purpose |
|---|---|---|---|---|
| idle | idle | default | dev 0-9 | PnL == 0 sanity |
| random_taker | random_taker | default | dev 0-49, test | no free money sanity |
| naive_bond | naive_bond | default | dev, test | handout baseline |
| bond_only | BOND | default | dev, test | M2 |
| bond_adr | BOND+ADR | default | test | M3 |
| **full** | BOND+ADR+ETF, skew, convert | default | test | **headline** |
| full_no_{bond,adr,etf,skew,convert} | full minus one | default | test | M4 ablations (paired) |
| no_dislocation | full | `sd_d = 0` for ADR, ETF | test 1000-1049 | profit from staleness only |
| high_vol | full | σ × 2 | test 1000-1049 | robustness |
| more_informed | full | ι × 3 | test 1000-1049 | adverse selection |
| tight_books | full | maker h ∈ [1,2], λ × 1.5 | test 1000-1049 | competition proxy |
| etf_q_{10,20,100} | full, Q_ETF varied | default | dev | fee vs limit trade-off |
| tuning grid | see M3 | default | dev | parameter choice |

README tables (columns):
- **Main** (`results/summary_main.csv`): run | strategies | N | mean PnL | 95% CI | median | std |
  Sharpe | P(PnL<0) | max inv % (max / median) | fill rate | converts/session | limit rejects | blow-outs.
- **By strategy** (`results/by_strategy.csv`, `full`): strategy | mean PnL | share of total | Sharpe |
  fill rate | max |q| per symbol it touches.
- **Ablation** (`results/ablation.csv`): run | mean PnL | Δ vs full (paired, 95% CI) | Sharpe | max inv %.
- **Robustness** (`results/robustness.csv`): same columns as Main.

**The one key plot** `results/pnl_over_time.png`: mean mark-to-market PnL against tick for `bond_only`,
`bond_adr` and `full` on test seeds, with 10-90% bands across sessions (from `ticks.parquet`). This shows
both how much each strategy adds and how steadily it is earned. Under 1 MB.

---

## 8. Resource plan

- **CPU:** cores 20-23, shared with three other projects. `taskset -c 20-23`, `--workers 2`, thread env vars = 2.
  The timing check uses core 22 only.
- **GPU:** none. `CUDA_VISIBLE_DEVICES=""`.
- **RAM:** below 300 MB per worker, below 1 GB total (cap 3 GB). Measured with `/usr/bin/time -v` in M1 and M3.
- **Disk:** `data/runs` < 300 MB, `results/` < 10 MB (budget 1 GB).
- **Runtime:** measured today, transport plus JSON alone costs 0.38-0.41 ms per lock-step tick (2000
  ticks, 13 messages down and 7 up, core 22, load average 79). With matching, the marketplace and
  strategies we estimate 1-2.5 ms/tick, so **2-5 s per 2000-tick session**. Total ≈ 1,200 test + 750 dev
  sessions ≈ 2 h CPU, about **1 h wall** on 2 workers. Runs over 5 minutes start with
  `setsid nohup ... > logs/<name>.log 2>&1 &` and are polled. Results do not depend on host load (lock
  step); only `runtime_s` does, and it is logged with `load1`.
- **Ports:** the runner uses ephemeral ports (`127.0.0.1:0`). The demo defaults to 25000 (free on 2026-12-09) and is configurable.

---

## 9. Risks and mitigations; out of scope

| Risk | Mitigation |
|---|---|
| Non-determinism (asyncio scheduling, hash seed, wall clock) | Lock-step loop processes the bot in arrival order; `PYTHONHASHSEED=0`; no sets of strings; no clock in decisions; SHA-256 determinism test |
| A simulator built to flatter the bot | Parameters frozen before any strategy exists; sanity bots; robustness runs incl. `no_dislocation`; README states what profit depends on |
| Leakage (bot sees fair value or seed) | Protocol never sends them; test scans every outbound message; `bot/` may import only `exchange.protocol` |
| Overfitting parameters to seeds | Dev/test split (0-49 vs 1000-1099) |
| Accounting bugs inflate PnL | Conservation test, BOND identity, attribution-sum check, idle == 0, random taker < 0 |
| Legging risk (one arb leg fills, the other does not) | Hedge in the same tick, flatten after 2 ticks, report residual exposure; the A-S skew pulls inventory back |
| Shared limits across strategies (ETF BOND leg vs BOND market making) | One position book and the risk pre-check; the ablation shows the interaction |
| Python too slow | Coalesced book messages, `cProfile` on one session; fallback T = 1000 (Decision) |
| Readers compare with real ETC numbers | Section 2.3 wording goes verbatim into the README |

**Out of scope:** the C++ port (orchestrator note); several competing bots/teams; the ETC plain-text
protocol; real market data; latency modelling beyond one tick; real ETF creation-unit mechanics
(authorised participants, settlement, cash components); borrow fees; reconnecting in the middle of a
session; any web UI.

---

## 10. Build steps

**Step 1 — Exchange, simulator, protocol, dummy bot (M1)**
- Milestones: M1.
- Goal: a deterministic lock-step exchange (`exchange/*`), the market simulator with frozen default
  parameters, the JSON protocol, the baseline bots `idle` and `random_taker`, the dummy bot, and a
  minimal `scripts/run_sessions.py` that runs a named config over seeds and writes the per-session CSV
  and parquet logs.
- Acceptance: every M1 check in section 5 passes (pytest green: matching, partial fills, cancels,
  conversions, limits, protocol, accounting conservation, simulator reference values, CRN, determinism
  hash, no-leak scan); idle PnL == 0; random_taker mean PnL < 0 with the CI excluding 0 (dev seeds);
  the dummy-bot demo output and the session runtime (median of 5, with `uptime`) are recorded in
  PROGRESS; `configs/default.yaml` is frozen; commit `feat: exchange, market simulator and dummy bot`.

**Step 2 — Bot core and BOND strategy (M2)**
- Milestones: M2.
- Goal: `bot/client.py` (state, book ex-self, order ids, tags), `bot/risk.py` (limit pre-check, soft
  limits, stale cancel, A-S skew), `bot/bond.py`, `naive_bond`, `scripts/summarize.py`; 50 dev
  sessions each for `bond_only` and `naive_bond`.
- Acceptance: the `bond.decide` unit tests and the risk/engine property test pass; 0 limit rejects;
  every BOND fill has edge ≥ 0; the BOND PnL identity holds in every session; the PROGRESS table
  (mean/median/std PnL, Sharpe, max inventory, fill rate, paired Δ pennying vs naive) comes from
  `results/sessions/*_dev.csv`; commit `feat: bond market-making strategy`.

**Step 3 — ADR pairing, ETF arbitrage, main tables (M3)**
- Milestones: M3.
- Goal: `bot/adr.py` and `bot/etf.py` with conversions and legging control; per-strategy attribution
  in the runner; tuning on dev seeds; the main runs on test seeds 1000-1099.
- Acceptance: the ADR/ETF unit tests pass; attribution sums to the exchange PnL (|diff| < 1e-6) in every
  session; 0 limit rejects and 0 self-trades; `results/summary_main.csv` and `results/by_strategy.csv`
  hold PnL by strategy, Sharpe across sessions, max inventory, fill rate and converts for `bond_only`,
  `bond_adr`, `full`, `naive_bond` and `random_taker` (N = 100 each); the tuning grid and the chosen
  values are in PROGRESS; commit `feat: ADR pairing and ETF creation/redemption strategies`.

**Step 4 — Ablations, robustness, README and polish (M4 + M5)**
- Milestones: M4, M5.
- Goal: the ablation, robustness and ETF-Q sweep runs; `results/ablation.csv`, `results/robustness.csv`,
  `results/sweep_etf_q.csv`, `results/headline.json`, `results/pnl_over_time.png`; the README; a final
  clean-up pass.
- Acceptance: the paired Δ with 95% CI for each of the five ablations (N = 100); the skew ablation is
  compared with A-S Tables 1 and 3; the README follows section 5 M5 and TEAM_RULES (results table first,
  one plot, math, "What didn't work" with numbers, generic reproduce commands, data limits, references);
  every README number traces to a `results/` file and a command; the CV bullet's X/N/Y come from
  `headline.json`; the full pytest suite passes; no file over 5 MB and no data committed; commit
  `docs: README with results`.
