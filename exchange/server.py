"""Lock-step exchange session and its asyncio TCP server.

Each tick t runs one loop, and nothing else touches the book (SPEC 3.4):
  1. Bot phase: the bot's messages in arrival order, each answered at once, until ready(t).
  2. Fair-value update; marketplace maker orders older than maker_order_life are pulled.
  3. Marketplace: per symbol in config order, informed traders, then makers, then takers.
  4. Mark to market, blow-out check, log.
  5. Publish: pending private messages, trades in order, one book per changed symbol, tick(t).
TCP keeps one connection's order and no decision reads a clock, so a session is a pure function
of (config, seed, bot). The SHA-256 of everything in and out (plus the fair path) proves it.

CLI (one session, then exit):
  python -m exchange.server --seed 1 --port 25000 --pace-ms 20
"""
import argparse
import asyncio
import hashlib

import yaml

from exchange import protocol as P
from exchange.engine import Engine
from exchange.market import Market

LOG_EVERY = 10   # ticks between rows of ticks.parquet


def load_config(path="configs/default.yaml"):
    with open(path) as f:
        return yaml.safe_load(f)


class Session:
    def __init__(self, cfg, seed, tap=None):
        pub = cfg["public"]
        self.T = pub["ticks"]
        self.blowout_pnl = pub["blowout_pnl"]
        self.eng = Engine(pub)
        self.mkt = Market(cfg["market"], pub, seed)
        self.eng.fair = self.mkt.fair   # the engine marks PnL with the market's live dict
        self.symbols = self.eng.symbols
        self.t = 0
        self.started = self.done = self.blown_out = False
        self.hash = hashlib.sha256()    # event log: every line in and out (books and trades carry the market's effect)
        self.fair_hash = hashlib.sha256()
        self.tap = tap                  # optional list that receives every outbound chunk (no-leak test)
        self.tick_rows = []
        self.pnl_min = 0.0
        self.maxabs = dict.fromkeys(self.symbols, 0)
        self.one_sided = dict.fromkeys(self.symbols, 0)   # ticks that ended with no bid or no ask
        # net exposure to each non-constant fair-value driver, e_leg = q_leg + sum (w/unit) q_conv (SPEC 3.7)
        self.exp_legs = {leg: [(c, w / v["unit"]) for c, v in pub["conversions"].items() for l, w in v["basket"].items() if l == leg]
                         for leg in dict.fromkeys(l for v in pub["conversions"].values() for l in v["basket"])
                         if cfg["market"]["fair"].get(leg, {}).get("sigma", 1) > 0}
        self.maxexp = dict.fromkeys(self.exp_legs, 0.0)

    def _emit(self, msgs):
        data = b"".join(P.encode(m) for m in msgs)
        self.hash.update(data)
        if self.tap is not None:
            self.tap.append(data)
        return data

    def _positions(self):
        a = self.eng.bot
        return [{"symbol": s, "position": a.pos[s]} for s in self.symbols] + \
               [{"symbol": "USD", "position": a.cash}]

    def on_line(self, line):
        """Handle one line from the bot. Returns (bytes to send, whether it was ready(t))."""
        self.hash.update(b"<" + line)
        try:
            msg = P.check_client(P.decode(line))
        except P.ProtocolError as e:
            return self._emit([{"type": "error", "error": str(e)}]), False
        typ = msg["type"]
        if typ == "hello":
            if self.started:
                return self._emit([{"type": "error", "error": "ALREADY_STARTED"}]), False
            self.started = self.eng.is_open = True
            return self._emit([{"type": "hello", "symbols": self._positions(), "ticks": self.T},
                               {"type": "open", "symbols": self.symbols}]), False
        if not self.started:
            return self._emit([{"type": "error", "error": "HELLO_FIRST"}]), False
        if typ == "ready":
            # A wrong tick number is reported but still ends the phase, so a buggy bot cannot stall the loop.
            bad = msg["t"] != self.t
            return self._emit([{"type": "error", "error": "BAD_READY_TICK"}] if bad else []), True
        self.eng.handle(msg)
        out, self.eng.out = self.eng.out, []
        return self._emit(out), False

    def end_tick(self):
        """Steps 2-5 of the tick loop. Returns the bytes to publish."""
        eng, mkt, t = self.eng, self.mkt, self.t
        mkt.update_fair()
        mkt.expire(t, eng)
        mkt.trade(t, eng)
        # The fair path has its own hash: the CRN test needs it to match across different bots.
        self.fair_hash.update(("F%d:" % t + ",".join(repr(mkt.fair[s]) for s in self.symbols)).encode())

        pnl = eng.pnl()
        self.pnl_min = min(self.pnl_min, pnl)
        for s in self.symbols:
            q = abs(eng.bot.pos[s])
            if q > self.maxabs[s]:
                self.maxabs[s] = q
            book = eng.books[s]
            self.one_sided[s] += not (book.prices["BUY"] and book.prices["SELL"])
        for leg, parts in self.exp_legs.items():
            e = abs(eng.bot.pos[leg] + sum(w * eng.bot.pos[c] for c, w in parts))
            if e > self.maxexp[leg]:
                self.maxexp[leg] = e
        if t % LOG_EVERY == 0 or t == self.T - 1:
            row = {"t": t, "pnl_mtm": pnl}
            row.update({f"q_{s}": eng.bot.pos[s] for s in self.symbols})
            row.update({f"fair_{s}": mkt.fair[s] for s in self.symbols})
            self.tick_rows.append(row)
        if pnl < self.blowout_pnl:
            eng.blowout()
            self.blown_out = self.done = True

        msgs = eng.publish()
        self.t += 1
        eng.t = self.t
        eng.msgs_this_tick = 0
        if self.done or self.t == self.T:
            # `close` goes before the last `tick`, so `tick` always ends a chunk and the bot knows
            # right after it whether to send another ready.
            msgs.append({"type": "close", "symbols": self.symbols})
            self.done = True
            eng.is_open = False
        msgs.append({"type": "tick", "t": t})
        return self._emit(msgs)

    def result(self):
        """One row of results/sessions/<run>.csv (the runner adds seed, config, runtime)."""
        eng, a = self.eng, self.eng.bot
        lim = eng.limits
        row = dict(ticks=self.t, pnl_final=eng.pnl(), pnl_min=self.pnl_min,
                   blown_out=self.blown_out, cash=a.cash)
        row.update({f"q_final_{s}": a.pos[s] for s in self.symbols})
        row.update({f"maxabs_{s}": self.maxabs[s] for s in self.symbols})
        row.update({f"maxexp_{leg}": v for leg, v in self.maxexp.items()})
        row["max_inv_pct"] = 100.0 * max(self.maxabs[s] / lim[s] for s in self.symbols)
        row.update(eng.stats)
        row["fill_rate"] = eng.stats["shares_filled"] / eng.stats["shares_sent"] if eng.stats["shares_sent"] else float("nan")
        # % of ticks that ended with no bid or no ask (the strict reading of "book not empty").
        n = max(self.t, 1)
        row.update({f"onesided_pct_{s}": 100.0 * self.one_sided[s] / n for s in self.symbols})
        row["book_empty_pct"] = max(row[f"onesided_pct_{s}"] for s in self.symbols)
        row["log_sha256"] = self.hash.hexdigest()
        row["fair_sha256"] = self.fair_hash.hexdigest()      # CRN checks: same seed, same fair path
        row["maker_sha256"] = self.mkt.maker_hash.hexdigest()  # ... and same maker order stream
        return row


async def serve(session, reader, writer, pace_ms=0):
    """Drive one session over one connection until close or disconnect."""
    try:
        while not session.done:
            line = await reader.readline()
            if not line:            # bot disconnected: the session ends where it is
                session.done = True
                break
            data, ready = session.on_line(line)
            if data:
                writer.write(data)
            if ready:
                writer.write(session.end_tick())
                await writer.drain()
                if pace_ms:
                    await asyncio.sleep(pace_ms / 1000)   # demos only; never in result runs
        await writer.drain()
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionError:
            pass


async def start(session, host="127.0.0.1", port=0, pace_ms=0):
    """Listen for one bot. Returns (server, bound port, future done when the session ends)."""
    done = asyncio.get_running_loop().create_future()
    busy = False

    async def handler(reader, writer):
        nonlocal busy
        if busy:                    # one bot per session (Decision D3)
            writer.close()
            return
        busy = True
        try:
            await serve(session, reader, writer, pace_ms)
            done.set_result(None)
        except Exception as e:      # surface server bugs to whoever awaits `done`
            done.set_exception(e)

    server = await asyncio.start_server(handler, host, port)
    return server, server.sockets[0].getsockname()[1], done


async def _main(args):
    session = Session(load_config(args.config), args.seed)
    server, port, done = await start(session, args.host, args.port, args.pace_ms)
    print(f"exchange: seed {args.seed}, {session.T} ticks, listening on {args.host}:{port}", flush=True)
    async with server:
        await done
    r = session.result()
    print(f"exchange: session over after {r['ticks']} ticks, bot PnL {r['pnl_final']:.2f}, "
          f"orders {r['n_orders']}, fills {r['shares_filled']} shares", flush=True)


def main():
    ap = argparse.ArgumentParser(description="Serve one lock-step exchange session to one bot.")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=25000)
    ap.add_argument("--pace-ms", type=float, default=0, help="sleep per tick, for human demos only")
    ap.add_argument("--config", default="configs/default.yaml")
    asyncio.run(_main(ap.parse_args()))


if __name__ == "__main__":
    main()
