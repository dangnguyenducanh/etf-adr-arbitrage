"""BOND strategy (SPEC 3.6, handout "Step 1"): market making around a fair value we know exactly, 1000.

Three ideas:
1. Take free money. An ask below 1000 is worth buying, a bid above 1000 is worth selling: the edge per
   share is |1000 - p|, with no price risk because BOND's fair value never moves.
2. Penny. Uninformed takers hit the best price on a side. If our bid is best at 996 instead of 999, we
   get the same flow at 4 per share instead of 1. BOND has no informed flow (its fair value never
   moves), so being first costs us nothing. Never bid above 999 or ask below 1001: that keeps edge >= 1.
3. Flatten when heavy. Past `soft` shares long we stop bidding and offer at exactly 1000 (edge 0): a
   trade at the known fair value frees limit room for free. Mirror image when short.

`decide(state, ...)` returns the messages for this tick. It reads the book without our own orders
(`state.book_ex_self`), so a resting order of ours is never mistaken for the market.
"""
from exchange.protocol import BUY, SELL

FAIR = 1000
NAME = "bond"


def take_edges(state, strategy=NAME, symbol="BOND"):
    """Cross every level that is on the right side of fair value, as far as limit room allows."""
    bids, asks = state.book_ex_self(symbol)
    out = []
    for price, size in asks:
        n = min(size, state.room(symbol, BUY))
        if price >= FAIR or n <= 0:
            break
        out.append(state.add(symbol, BUY, price, n, strategy, "take"))
    for price, size in bids:
        n = min(size, state.room(symbol, SELL))
        if price <= FAIR or n <= 0:
            break
        out.append(state.add(symbol, SELL, price, n, strategy, "take"))
    return out


def targets(state, soft, penny=True):
    """(bid, ask) prices we want to rest at, None for no quote on that side. penny=False quotes a
    fixed 999/1001 (used only by the ablation that isolates what pennying adds)."""
    bids, asks = state.book_ex_self("BOND")
    q = state.pos["BOND"]
    # penny the best other order, but never closer to fair value than 999 / 1001
    bid = min(bids[0][0] + 1, FAIR - 1) if bids and penny else FAIR - 1
    ask = max(asks[0][0] - 1, FAIR + 1) if asks and penny else FAIR + 1
    if q > soft:
        return None, FAIR       # heavy long: only sell, at fair value
    if q < -soft:
        return FAIR, None
    return bid, ask


def requote(state, side, price, k):
    """Make our resting `side` orders match (price, k): keep the ones already at `price` (they hold
    time priority), cancel the rest, add what is missing."""
    out, kept = [], 0
    for oid, o in state.live(NAME, "BOND", side):
        if price is not None and o["price"] == price:
            kept += o["remaining"]
        else:
            out.append(state.cancel(oid))
    if price is not None:
        n = min(k - kept, state.room("BOND", side))
        if n > 0:
            out.append(state.add("BOND", side, price, n, NAME, "make"))
    return out


def decide(state, k=30, soft=50, penny=True):
    taken = take_edges(state)
    if taken:       # the book we read is stale after crossing it; quote again next tick
        return taken
    bid, ask = targets(state, soft, penny)
    return requote(state, BUY, bid, k) + requote(state, SELL, ask, k)


class Bond:
    name = NAME

    def __init__(self, k=30, soft=50, penny=True):
        self.k, self.soft, self.penny = k, soft, penny

    def decide(self, state):
        return decide(state, self.k, self.soft, self.penny)
