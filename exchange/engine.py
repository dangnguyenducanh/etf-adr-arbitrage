"""Accounts, validation, position limits, conversions and PnL marking. No I/O, clock or RNG.

Two accounts: BOT (the one TCP client, with limits) and MARKET (every simulated agent, no limits;
it stands in for many participants, so its self-trades are normal). Cash is an integer until a
blow-out flattens the bot at a float fair value, so conservation checks are exact.
"""
from exchange.book import Order, OrderBook
from exchange.protocol import BUY, SELL, convert_delta

MAX_QTY = 1_000_000   # prices and sizes must be integers with 0 < x < MAX_QTY


def _valid_qty(x):
    return isinstance(x, int) and not isinstance(x, bool) and 0 < x < MAX_QTY


class Account:
    def __init__(self, name, symbols):
        self.name = name
        self.pos = dict.fromkeys(symbols, 0)
        self.cash = 0
        # Resting size per side and symbol. The limit rule counts it (handout "Risk limits").
        self.open = {BUY: dict.fromkeys(symbols, 0), SELL: dict.fromkeys(symbols, 0)}


class Engine:
    def __init__(self, public):
        self.symbols = list(public["symbols"])
        self.limits = {s: v["limit"] for s, v in public["symbols"].items()}
        self.conversions = public["conversions"]
        self.depth = public["book_depth"]
        self.max_msgs = public["max_msgs_per_tick"]
        self.books = {s: OrderBook(s) for s in self.symbols}
        self.bot = Account("BOT", self.symbols)
        self.market = Account("MARKET", self.symbols)
        self.fair = dict.fromkeys(self.symbols, 0.0)  # the session points this at the market's fair values
        self.t = 0
        self.is_open = False
        self.fees = 0                      # conversion fees collected by the exchange
        self.created = dict.fromkeys(self.symbols, 0)  # net shares created by conversions
        self.next_oid = 1                  # global arrival number = time priority
        self.bot_ids = {}                  # bot order_id -> (symbol, exchange oid or None for converts)
        self.bot_oid = {}                  # exchange oid -> bot order_id
        self.msgs_this_tick = 0
        self.out = []                      # private messages to the bot, in event order
        self.trades = []                   # public trades since the last publish, in order
        self.changed = dict.fromkeys(self.symbols, False)
        self.fill_log = []                 # one row per bot fill or conversion, for the runner
        self.stats = dict(n_orders=0, shares_sent=0, shares_filled=0, n_cancels=0, n_converts=0,
                          conv_fees=0, n_reject_limit=0, n_reject_other=0, n_self_trades=0)

    # ---- bot messages -------------------------------------------------------------------
    def handle(self, msg):
        """Process one bot add/cancel/convert. Replies are appended to self.out."""
        typ, oid = msg["type"], msg["order_id"]
        self.msgs_this_tick += 1
        if self.msgs_this_tick > self.max_msgs:
            return self._reject(oid, "RATE_LIMIT")
        if typ == "cancel":
            # Always `out`, even for an unknown or already filled id (SPEC 3.2).
            self.stats["n_cancels"] += 1
            sym, xoid = self.bot_ids.get(oid, (None, None))
            if xoid is not None:
                self._cancel(sym, xoid)
            self.out.append({"type": "out", "order_id": oid})
            return None
        if not self.is_open:
            return self._reject(oid, "MARKET_CLOSED")
        if oid in self.bot_ids:
            return self._reject(oid, "DUPLICATE_ORDER_ID")
        sym, d, size = msg.get("symbol"), msg.get("dir"), msg.get("size")
        if not isinstance(sym, str) or sym not in self.books:
            return self._reject(oid, "UNKNOWN_SYMBOL")
        if d not in (BUY, SELL):
            return self._reject(oid, "BAD_DIR")
        if typ == "add":
            price = msg.get("price")
            if not _valid_qty(price):
                return self._reject(oid, "BAD_PRICE")
            if not _valid_qty(size):
                return self._reject(oid, "BAD_SIZE")
            if not self._room(sym, d, size):
                return self._reject(oid, "LIMIT:POSITION")
            self.out.append({"type": "ack", "order_id": oid})
            self.stats["n_orders"] += 1
            self.stats["shares_sent"] += size
            o = self._place(self.bot, sym, d, price, size, rest=True, client_id=oid)
            self.bot_ids[oid] = (sym, o.oid)
            return None
        # convert
        conv = self.conversions.get(sym)
        if conv is None:
            return self._reject(oid, "NOT_CONVERTIBLE")
        if not _valid_qty(size) or size % conv["unit"]:
            return self._reject(oid, "BAD_CONVERT_SIZE")
        delta = convert_delta(conv, sym, d, size)
        if not all(self._fits(s, dq) for s, dq in delta.items()):
            return self._reject(oid, "LIMIT:POSITION")
        for s, dq in delta.items():
            self.bot.pos[s] += dq
            self.created[s] += dq
        self.bot.cash -= conv["fee"]
        self.fees += conv["fee"]
        self.stats["n_converts"] += 1
        self.stats["conv_fees"] += conv["fee"]
        self.bot_ids[oid] = (sym, None)
        self.fill_log.append(dict(t=self.t, kind="convert", order_id=oid, symbol=sym, dir=d,
                                  price=0, size=size, fee=conv["fee"], fair_at_t=self.fair[sym]))
        self.out.append({"type": "ack", "order_id": oid})
        return None

    def _reject(self, oid, err):
        self.stats["n_reject_limit" if err == "LIMIT:POSITION" else "n_reject_other"] += 1
        self.out.append({"type": "reject", "order_id": oid, "error": err})

    def _room(self, sym, d, size):
        # Handout rule: an order is accepted only if it cannot breach the limit even if every
        # resting order on that side fills too. So |q| <= L holds at every tick, whatever fills.
        a, lim = self.bot, self.limits[sym]
        if d == BUY:
            return a.pos[sym] + a.open[BUY][sym] + size <= lim
        return a.pos[sym] - a.open[SELL][sym] - size >= -lim

    def _fits(self, sym, dq):
        # Same rule for a convert's position change (Decision D9: resting orders count here too).
        a, lim = self.bot, self.limits[sym]
        q = a.pos[sym] + dq
        return q + a.open[BUY][sym] <= lim and q - a.open[SELL][sym] >= -lim

    # ---- matching -----------------------------------------------------------------------
    def _place(self, acct, sym, side, price, size, rest, client_id=None):
        o = Order(self.next_oid, acct, side, price, size)
        self.next_oid += 1
        bot = self.bot
        if acct is bot:
            self.bot_oid[o.oid] = client_id
        fills = self.books[sym].add(o, rest)
        for maker, px, n in fills:
            buyer, seller = (acct, maker.owner) if side == BUY else (maker.owner, acct)
            buyer.pos[sym] += n
            buyer.cash -= px * n
            seller.pos[sym] -= n
            seller.cash += px * n
            self.trades.append({"type": "trade", "symbol": sym, "price": px, "size": n})
            if buyer is bot and seller is bot:
                self.stats["n_self_trades"] += 1
            if maker.owner is bot:
                bot.open[maker.side][sym] -= n
                self._bot_fill(maker, sym, px, n, done=maker.remaining == 0)
            if acct is bot:
                self._bot_fill(o, sym, px, n, done=False)
        if fills or (o.remaining and rest):
            self.changed[sym] = True
        if acct is bot:
            if o.remaining:
                bot.open[side][sym] += o.remaining
            else:
                self.out.append({"type": "out", "order_id": client_id})
        return o

    def _bot_fill(self, order, sym, px, n, done):
        cid = self.bot_oid[order.oid]
        self.out.append({"type": "fill", "order_id": cid, "symbol": sym, "dir": order.side,
                         "price": px, "size": n})
        if done:
            self.out.append({"type": "out", "order_id": cid})
        self.stats["shares_filled"] += n
        self.fill_log.append(dict(t=self.t, kind="fill", order_id=cid, symbol=sym, dir=order.side,
                                  price=px, size=n, fee=0, fair_at_t=self.fair[sym]))

    def _cancel(self, sym, xoid):
        o = self.books[sym].cancel(xoid)
        if o is None:
            return None
        self.changed[sym] = True
        if o.owner is self.bot:
            self.bot.open[o.side][sym] -= o.remaining
        return o

    # ---- marketplace and session hooks --------------------------------------------------
    def market_order(self, sym, side, price, size, ioc):
        """An order from the simulated marketplace (no limits). IOC orders never rest."""
        return self._place(self.market, sym, side, price, size, rest=not ioc)

    def cancel_market(self, sym, xoid):
        self._cancel(sym, xoid)

    def pnl(self, acct=None):
        # Handout PnL: cash plus positions marked at the hidden fair value.
        a = acct or self.bot
        return a.cash + sum(a.pos[s] * self.fair[s] for s in self.symbols)

    def blowout(self):
        """Handout rule: cancel the bot's orders and flatten it at fair value; MARKET takes the other side."""
        for cid, (sym, xoid) in self.bot_ids.items():
            if xoid is not None and self._cancel(sym, xoid) is not None:
                self.out.append({"type": "out", "order_id": cid})
        for s in self.symbols:
            q = self.bot.pos[s]
            if q:
                v = q * self.fair[s]
                self.bot.cash += v
                self.market.cash -= v
                self.market.pos[s] += q
                self.bot.pos[s] = 0
        self.is_open = False

    def publish(self):
        """End-of-tick messages: pending private ones, trades in order, then changed books."""
        msgs = self.out + self.trades
        for s in self.symbols:
            if self.changed[s]:
                buy, sell = self.books[s].snapshot(self.depth)
                msgs.append({"type": "book", "symbol": s, "buy": buy, "sell": sell})
                self.changed[s] = False
        self.out, self.trades = [], []
        return msgs
