"""Test helpers: a real Engine plus a BotState kept in sync, so strategy messages can be replayed
against the exchange's own rules instead of a copy of them."""
from bot.client import BotState, load_public
from exchange.engine import Engine
from exchange.protocol import BUY, SELL

PUBLIC = load_public()
BASE = {"BOND": 1000, "CS": 2000, "ADR": 2000, "AAA": 4000, "BBB": 3000, "CCC": 2500, "ETF": 2500}


def world(books=None, pos=None, t=5):
    """books: {symbol: (bids, asks)} with bids/asks [(price, size)]. Each level is one market order
    resting in the engine, so the engine's book and the bot's view are the same."""
    e = Engine(PUBLIC)
    e.is_open = True
    e.fair = {s: float(p) for s, p in BASE.items()}
    st = BotState(PUBLIC)
    st.T, st.t = 2000, t
    for s, (bids, asks) in (books or {}).items():
        for p, n in bids:
            e.market_order(s, BUY, p, n, ioc=False)
        for p, n in asks:
            e.market_order(s, SELL, p, n, ioc=False)
    for s, q in (pos or {}).items():
        e.bot.pos[s] = st.pos[s] = q
    e.out.clear()
    e.trades.clear()
    for s in e.symbols:
        b, a = e.books[s].snapshot(15)
        st.books[s] = (b, a)
    return e, st


def send(e, st, msgs):
    """Deliver strategy messages to the engine (one tick), feed the replies back to the bot."""
    e.msgs_this_tick = 0
    for m in msgs:
        e.handle(m)
    replies, e.out = e.out, []
    for r in replies:
        st.apply(r)
    return replies


def rejects(replies):
    return [r for r in replies if r["type"] == "reject"]
