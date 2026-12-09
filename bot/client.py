"""Bot-side connection and state. Imports only `exchange.protocol` from the exchange package
(SPEC section 4, rule enforced by tests/test_bot.py): the bot never sees fair values or the seed.

BotState mirrors what the exchange tells us: positions (from `hello`, then fills and convert acks),
cash, open orders, the latest book per symbol, the last trade per symbol. A strategy is any object
with `decide(state) -> [message dicts]`; it builds orders with state.add/cancel/convert, which
assign order ids and record the strategy tag used by the runner for per-strategy accounting.
"""
import asyncio

import yaml

from exchange import protocol as P


def load_public(path="configs/default.yaml"):
    """The public part of the config only (symbols, limits, conversions, session length): what an
    ETC participant learns from the handout (Decision D13). The hidden `market` block is dropped
    here, at the door, so no bot code can read it by accident."""
    with open(path) as f:
        return yaml.safe_load(f)["public"]


class BotState:
    def __init__(self, public):
        self.symbols = list(public["symbols"])
        self.limits = {s: v["limit"] for s, v in public["symbols"].items()}
        self.conv = public["conversions"]
        self.T = None
        self.t = -1                         # last tick whose market data we have seen
        self.pos = dict.fromkeys(self.symbols, 0)
        self.cash = 0
        self.books = {s: ([], []) for s in self.symbols}   # symbol -> (bids, asks), [[price, size], ...]
        self.last_trade = {}
        self.open = {}                      # order_id -> dict(symbol, dir, price, remaining, strategy, purpose, t_sent, acked)
        self.tags = {}                      # order_id -> (strategy, purpose); kept after the order dies
        self._next_id = 1
        self.closed = False
        self.rejects = []                   # (order_id, error), for tests and logs
        self.pending_convert = {}           # order_id -> (symbol, dir, size) until acked
        self.sent = {}                      # strategy -> shares in adds the exchange accepted (for per-strategy fill rate)
        self.notes = {}                     # order_id -> dict(group, pred_best, pred_avg): arb entry log for the edge check

    # ---- building messages --------------------------------------------------------------
    def _new(self, strategy, purpose):
        oid, self._next_id = self._next_id, self._next_id + 1
        self.tags[oid] = (strategy, purpose)
        return oid

    def add(self, symbol, side, price, size, strategy, purpose, note=None):
        oid = self._new(strategy, purpose)
        self.sent[strategy] = self.sent.get(strategy, 0) + size
        if note:
            self.notes[oid] = note
        # Counted against limit room at once, before the ack: unacked orders may still rest.
        self.open[oid] = dict(symbol=symbol, dir=side, price=price, remaining=size, size=size,
                              strategy=strategy, purpose=purpose, t_sent=self.t, acked=False, cancelling=False)
        return {"type": "add", "order_id": oid, "symbol": symbol, "dir": side, "price": price, "size": size}

    def unsend(self, oid):
        """Forget an order the exchange never accepted (rejected, or dropped by the message cap), so
        it neither eats limit room nor counts as shares sent."""
        o = self.open.pop(oid, None)
        if o:
            self.sent[o["strategy"]] -= o["size"]
        self.pending_convert.pop(oid, None)

    def cancel(self, oid):
        # The exchange handles messages in order, so a cancel sent now frees limit room for the
        # orders that follow it in this same tick. Mark it so `room` agrees with the exchange.
        if oid in self.open:
            self.open[oid]["cancelling"] = True
        return {"type": "cancel", "order_id": oid}

    def convert(self, symbol, side, size, strategy, purpose="convert"):
        oid = self._new(strategy, purpose)
        self.pending_convert[oid] = (symbol, side, size)
        return {"type": "convert", "order_id": oid, "symbol": symbol, "dir": side, "size": size}

    # ---- limit room (the exchange rule, SPEC 3.2) -----------------------------------------
    def open_size(self, symbol, side):
        return sum(o["remaining"] for o in self.open.values()
                   if o["symbol"] == symbol and o["dir"] == side and not o["cancelling"])

    def room(self, symbol, side):
        """Largest size of a new order the exchange would accept now."""
        L, q = self.limits[symbol], self.pos[symbol]
        if side == P.BUY:
            return L - q - self.open_size(symbol, P.BUY)
        return L + q - self.open_size(symbol, P.SELL)

    def live(self, strategy, symbol, side, purpose="make"):
        """This strategy's orders that are resting and not being cancelled, oldest first."""
        return [(oid, o) for oid, o in self.open.items()
                if o["strategy"] == strategy and o["symbol"] == symbol and o["dir"] == side
                and o["purpose"] == purpose and not o["cancelling"]]

    def book_ex_self(self, symbol):
        """The book without our own resting size. Without this a strategy that pennies the best bid
        would see its own order as the best bid and keep pennying itself. Cancelling orders are
        still in the exchange's book at decision time, so they are subtracted too."""
        own = {}
        for o in self.open.values():
            if o["symbol"] == symbol and o["acked"]:
                key = (o["dir"], o["price"])
                own[key] = own.get(key, 0) + o["remaining"]
        bids, asks = self.books[symbol]
        return ([[p, n - own.get((P.BUY, p), 0)] for p, n in bids if n - own.get((P.BUY, p), 0) > 0],
                [[p, n - own.get((P.SELL, p), 0)] for p, n in asks if n - own.get((P.SELL, p), 0) > 0])

    def touch(self, symbol):
        bids, asks = self.books[symbol]
        return (bids[0][0] if bids else None), (asks[0][0] if asks else None)

    # ---- applying server messages ---------------------------------------------------------
    def apply(self, m):
        typ = m["type"]
        if typ == "hello":
            self.T = m["ticks"]
            for row in m["symbols"]:
                if row["symbol"] in self.pos:
                    self.pos[row["symbol"]] = row["position"]
                else:
                    self.cash = row["position"]     # the USD row
        elif typ == "book":
            self.books[m["symbol"]] = (m["buy"], m["sell"])
        elif typ == "trade":
            self.last_trade[m["symbol"]] = m["price"]
        elif typ == "ack":
            o = self.open.get(m["order_id"])
            if o:
                o["acked"] = True
            conv = self.pending_convert.pop(m["order_id"], None)
            if conv:
                sym, side, size = conv
                for s, dq in P.convert_delta(self.conv[sym], sym, side, size).items():
                    self.pos[s] += dq
                self.cash -= self.conv[sym]["fee"]
        elif typ == "reject":
            self.unsend(m["order_id"])
            self.pending_convert.pop(m["order_id"], None)
            self.rejects.append((m["order_id"], m["error"]))
        elif typ == "fill":
            sign = 1 if m["dir"] == P.BUY else -1
            self.pos[m["symbol"]] += sign * m["size"]
            self.cash -= sign * m["price"] * m["size"]
            o = self.open.get(m["order_id"])
            if o:
                o["remaining"] -= m["size"]
        elif typ == "out":
            self.open.pop(m["order_id"], None)
        elif typ == "tick":
            self.t = m["t"]
        elif typ == "close":
            self.closed = True


async def _read_until(reader, state, typ):
    """Apply server lines to `state` until one of type `typ` has been applied. False at EOF."""
    while True:
        line = await reader.readline()
        if not line:
            return False
        m = P.decode(line)
        state.apply(m)
        if m["type"] == typ:
            return True


async def play(host, port, strategy, public, team="BOT"):
    """Connect, say hello, then once per tick: decide, send orders plus ready(t), read until tick(t).

    The server ends every chunk with `tick`, and puts `close` before the last `tick`, so after a
    tick the bot knows whether the session is over (end of T ticks or blow-out) and never writes
    to a finished session. Returns the final BotState.
    """
    reader, writer = await asyncio.open_connection(host, port)
    state = BotState(public)
    try:
        writer.write(P.encode({"type": "hello", "team": team}))
        if await _read_until(reader, state, "open"):
            for t in range(state.T):
                # At t = 0 the books are empty: the marketplace has not traded yet.
                msgs = strategy.decide(state)
                writer.write(b"".join(P.encode(m) for m in msgs) + P.encode({"type": "ready", "t": t}))
                await writer.drain()
                if not await _read_until(reader, state, "tick") or state.closed:
                    break
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionError:
            pass
    return state
