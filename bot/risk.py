"""Risk layer (SPEC 3.6): limit pre-check, stale-order cancels, message cap, Avellaneda-Stoikov skew.

Why a pre-check at all: the exchange rejects an order that could breach a position limit, and a
reject is a wasted message plus a decision the strategy thought it had made. The bot applies the
exchange's own rule first (SPEC 3.2) so the target is 0 `LIMIT:POSITION` rejects. A property test
(tests/test_risk.py) drives the real engine and checks that `can_add` / `can_convert` agree with it.
"""
from bot.legs import worst_price
from exchange.protocol import BUY, SELL, convert_delta


def can_add(state, symbol, side, size):
    """True exactly when the exchange accepts an `add` of this size: q + B + size <= L (buy) or
    q - S - size >= -L (sell), with B and S the open sizes the bot already has (SPEC 3.2).
    Price validity is the strategy's business."""
    return size > 0 and state.room(symbol, side) >= size


def can_convert(state, symbol, side, size):
    """Same rule for a convert: every affected symbol s must keep q_s + d_s + B_s <= L_s and
    q_s + d_s - S_s >= -L_s (Decision D9, resting orders count). Size must be a multiple of the unit."""
    conv = state.conv.get(symbol)
    if conv is None or size <= 0 or size % conv["unit"]:
        return False
    for s, dq in convert_delta(conv, symbol, side, size).items():
        q, L = state.pos[s] + dq, state.limits[s]
        if q + state.open_size(s, BUY) > L or q - state.open_size(s, SELL) < -L:
            return False
    return True


def stale_cancels(state, max_age=None):
    """Cancel orders that have outlived their purpose.

    `make` orders older than max_age ticks (None = never): a quote that sat there that long may have
    been priced from a fair value that has moved. Strategies already re-price a quote when its target
    changes, so this is a safety net, and it has a cost: the new order joins the back of its price
    level and loses time priority. On BOND (fair value never moves) it cost half the PnL, see
    PROGRESS Decision D21. `take` / `hedge` / `flatten` orders after one tick: the exchange has
    only GTC orders, so an order meant to cross that did not fill would rest and become exposure;
    cancelling it next tick emulates IOC. Orders sent this tick are not yet in `open` with an older
    t_sent, so they are never touched here.
    """
    out = []
    for oid, o in list(state.open.items()):
        if o["cancelling"] or not o["acked"]:
            continue
        age = state.t - o["t_sent"]
        if (max_age is not None and age > max_age) if o["purpose"] == "make" else (age >= 1):
            out.append(state.cancel(oid))
    return out


def cap_messages(state, msgs, limit):
    """Keep at most `limit` messages (the exchange answers more with RATE_LIMIT). Cancels go first so
    they are the last to be dropped; a dropped add is unregistered so it does not eat limit room."""
    rank = {"cancel": 0, "convert": 1, "add": 2}
    order = sorted(range(len(msgs)), key=lambda i: (rank[msgs[i]["type"]], i))[:limit]
    keep = set(order)
    for i, m in enumerate(msgs):
        if i not in keep:
            state.unsend(m["order_id"])
    return [m for i, m in enumerate(msgs) if i in keep]


def reservation_price(fair_hat, exposure, gamma, sigma2, ticks_left):
    """A-S eq. (29): r(s, t) = s - q * gamma * sigma^2 * (T - t).

    s is our fair value estimate, q the net exposure to its driver, gamma the risk aversion. A long
    book (q > 0) lowers r, so we quote lower: we sell more easily and buy less. Quotes are then
    floor(r - h) and ceil(r + h).
    """
    return fair_hat - exposure * gamma * sigma2 * ticks_left


class EwmaVar:
    """EWMA of squared price changes per tick: our sigma^2 estimate for the skew (half-life in ticks).
    Uses only changes we have seen, so it cannot look ahead."""

    def __init__(self, half_life=100.0):
        self.alpha = 1 - 0.5 ** (1.0 / half_life)
        self.last = None
        self.var = 0.0

    def update(self, mid):
        if mid is not None and self.last is not None:
            self.var += self.alpha * ((mid - self.last) ** 2 - self.var)
        if mid is not None:
            self.last = mid
        return self.var


def exposures(state):
    """Net exposure of the book to each non-constant fair-value driver, in shares of that leg:
    e_leg = q_leg + sum over conversions of (weight / unit) * q_converted_symbol. A hedged ADR/CS pair
    has e_CS = 0; a hedged ETF/basket position has e_AAA = e_BBB = e_CCC = 0. BOND is left out: its
    fair value is the constant 1000 (handout), so holding it carries no price risk."""
    out = {}
    for sym, conv in state.conv.items():
        for leg, w in conv["basket"].items():
            if leg != "BOND":
                out[leg] = out.get(leg, state.pos[leg]) + w * state.pos[sym] / conv["unit"]
    return out


class Legging:
    """Backstop for a hedge leg that did not fill (SPEC 3.6 "Legging"). If |exposure| to a driver has
    stayed above `tol` for `after` consecutive decisions, cross the spread in the liquid leg to
    flatten it (purpose `flatten`). Strategies normally hedge in the same tick, so this should never
    fire in a default session; a test breaks a hedge on purpose to see it work. `skip` lists symbols a
    strategy already sent an order in this tick, so we never hedge twice."""

    def __init__(self, after=2, tol=None):
        self.after, self.tol, self.age = after, tol or {}, {}

    def decide(self, state, skip=()):
        out = []
        for leg, e in exposures(state).items():
            if abs(e) <= self.tol.get(leg, 0) + 1e-9:
                self.age.pop(leg, None)
                continue
            self.age[leg] = self.age.get(leg, 0) + 1
            if self.age[leg] < self.after or leg in skip:
                continue
            side = SELL if e > 0 else BUY
            bids, asks = state.book_ex_self(leg)
            levels = bids if side == SELL else asks
            n = min(int(abs(e) + 0.5), state.room(leg, side), sum(s for _, s in levels))
            if n > 0:
                owner = next(s.lower() for s, c in state.conv.items() if leg in c["basket"])
                out.append(state.add(leg, side, worst_price(levels, n), n, owner, "flatten"))
        return out

