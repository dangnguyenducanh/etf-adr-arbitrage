"""Sanity-check bots (SPEC 3.6). They exist to catch a simulator that gives money away.

idle          connects and sends only `ready`. Its PnL must be exactly 0.
naive_bond    the handout's Step 1: fixed 999/1001, no pennying, no inventory rule. The yardstick for
              the pennying and soft-limit logic in bot/bond.py.
random_taker  crosses the spread at random. No edge, so its PnL must be negative: it pays about the
              half-spread on every share. If it were positive, the simulator would leak value.
"""
import random

from bot.bond import FAIR, take_edges
from exchange.protocol import BUY, SELL


class Idle:
    name = "idle"

    def decide(self, state):
        return []


class RandomTaker:
    name = "random_taker"

    def __init__(self, seed, p=0.2, size=1):
        # The bot's own RNG, separate from every exchange stream (the exchange never sees it).
        self.rng = random.Random(seed)
        self.p, self.size = p, size

    def decide(self, state):
        msgs = []
        # An order that did not fill at the touch would rest; pull it so exposure stays bounded.
        for oid, o in list(state.open.items()):
            if o["acked"] and o["t_sent"] < state.t:
                msgs.append(state.cancel(oid))
        for s in state.symbols:
            # Both draws happen every tick for every symbol, so the stream does not depend on the book.
            fire, buy = self.rng.random() < self.p, self.rng.random() < 0.5
            side = BUY if buy else SELL
            bid, ask = state.touch(s)
            price = ask if buy else bid
            if not fire or price is None or state.room(s, side) < self.size:
                continue
            msgs.append(state.add(s, side, price, self.size, self.name, "take"))
        return msgs


class NaiveBond:
    name = "naive_bond"

    def __init__(self, seed=None, k=10):
        self.k = k

    def decide(self, state):
        # Same free-money rule as the real BOND strategy, so the paired difference isolates pennying
        # and the soft limit.
        taken = take_edges(state, self.name)
        if taken:
            return taken
        msgs = []
        for side, price in ((BUY, FAIR - 1), (SELL, FAIR + 1)):
            # Quote only when nothing of ours rests on that side; never cancel, never move.
            # The limit room is the only brake, so inventory can run to the limit.
            n = min(self.k, state.room("BOND", side))
            if n > 0 and not state.live(self.name, "BOND", side):
                msgs.append(state.add("BOND", side, price, n, self.name, "make"))
        return msgs


def make(name, seed, params=None):
    params = params or {}
    if name == "idle":
        return Idle()
    if name == "naive_bond":
        return NaiveBond(seed, **params)
    if name == "random_taker":
        return RandomTaker(seed, **params)
    raise KeyError(f"unknown bot {name!r}")
