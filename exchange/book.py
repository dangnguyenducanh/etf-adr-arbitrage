"""Price-time-priority limit order book for one symbol. Pure: no I/O, no clock, no accounts.

Rules (SPEC 3.2): bids high to low, asks low to high, FIFO inside a price level. An incoming order
that crosses trades at the RESTING order's price, walking levels until it is filled or no longer
crosses. The remainder rests unless the caller asks for immediate-or-cancel.
"""
from bisect import insort
from collections import deque

from exchange.protocol import BUY, SELL


class Order:
    __slots__ = ("oid", "owner", "side", "price", "size", "remaining")

    def __init__(self, oid, owner, side, price, size):
        # oid is the exchange's global arrival number, so a lower oid is also earlier in time.
        self.oid = oid
        self.owner = owner
        self.side = side
        self.price = price
        self.size = size
        self.remaining = size


class OrderBook:
    def __init__(self, symbol):
        self.symbol = symbol
        self.levels = {BUY: {}, SELL: {}}   # price -> deque of resting Orders, oldest first
        self.prices = {BUY: [], SELL: []}   # sorted ascending; best bid is [-1], best ask is [0]
        self.orders = {}                    # oid -> resting Order

    def best(self, side):
        p = self.prices[side]
        if not p:
            return None
        return p[-1] if side == BUY else p[0]

    def add(self, order, rest=True):
        """Match `order`, then rest what is left if `rest`. Returns [(maker, price, size), ...]."""
        opp = SELL if order.side == BUY else BUY
        prices, levels = self.prices[opp], self.levels[opp]
        fills = []
        while order.remaining and prices:
            best = prices[0] if opp == SELL else prices[-1]
            if (best > order.price) if order.side == BUY else (best < order.price):
                break
            q = levels[best]
            while order.remaining and q:
                maker = q[0]
                n = min(order.remaining, maker.remaining)
                order.remaining -= n
                maker.remaining -= n
                fills.append((maker, best, n))     # trade at the resting order's price
                if maker.remaining == 0:
                    q.popleft()
                    del self.orders[maker.oid]
            if not q:
                del levels[best]
                prices.pop(0 if opp == SELL else -1)
        if order.remaining and rest:
            self._rest(order)
        return fills

    def _rest(self, order):
        lv = self.levels[order.side]
        if order.price not in lv:
            lv[order.price] = deque()
            insort(self.prices[order.side], order.price)
        lv[order.price].append(order)
        self.orders[order.oid] = order

    def cancel(self, oid):
        """Remove a resting order. Returns it, or None if it is not resting (filled or unknown)."""
        order = self.orders.pop(oid, None)
        if order is None:
            return None
        q = self.levels[order.side][order.price]
        q.remove(order)  # ponytail: O(level length); levels hold a few dozen orders at most
        if not q:
            del self.levels[order.side][order.price]
            self.prices[order.side].remove(order.price)
        return order

    def snapshot(self, depth):
        """Top `depth` levels per side as [[price, total size], ...], most aggressive first."""
        bp = self.prices[BUY][::-1][:depth]
        ap = self.prices[SELL][:depth]
        lv = self.levels
        return ([[p, sum(o.remaining for o in lv[BUY][p])] for p in bp],
                [[p, sum(o.remaining for o in lv[SELL][p])] for p in ap])
