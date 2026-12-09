"""Sanity-check bots (SPEC 3.6). They exist to catch a simulator that gives money away.

idle          connects and sends only `ready`. Its PnL must be exactly 0.
random_taker  crosses the spread at random. No edge, so its PnL must be negative: it pays about the
              half-spread on every share. If it were positive, the simulator would leak value.
"""
import random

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


def make(name, seed, params=None):
    params = params or {}
    if name == "idle":
        return Idle()
    if name == "random_taker":
        return RandomTaker(seed, **params)
    raise KeyError(f"unknown bot {name!r}")
