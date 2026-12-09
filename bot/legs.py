"""Helpers shared by the strategies: mids, walking a book, re-quoting a resting order.

All book arguments are lists of [price, size] as `state.book_ex_self` returns them: bids high to
low, asks low to high, our own resting size already removed.
"""
from exchange.protocol import BUY


def mid(state, symbol):
    """Mid of the best ex-self bid and ask; the last trade if a side is empty; None if neither."""
    bids, asks = state.book_ex_self(symbol)
    if bids and asks:
        return (bids[0][0] + asks[0][0]) / 2
    return state.last_trade.get(symbol)


def cost(levels, n):
    """Total price of n shares taken from the front of `levels`; None if the book is too thin."""
    total = 0
    for price, size in levels:
        k = min(n, size)
        total += price * k
        n -= k
        if n == 0:
            return total
    return None if n else 0


def worst_price(levels, n):
    """Price of the last level touched when n shares are taken from the front of `levels`."""
    for price, size in levels:
        n -= size
        if n <= 0:
            return price


def pair_walk(buys, sells, c, m, cap):
    """Buy from `buys` (asks, low to high) and sell into `sells` (bids, high to low), one share at
    a time, while the edge `sell - buy - c` stays above `m`. Prices only get worse as we walk, so the
    first share that fails ends the walk. Returns (n, [edge per share ...]) with n <= cap."""
    edges, i, j, bi, sj = [], 0, 0, 0, 0
    while len(edges) < cap and i < len(buys) and j < len(sells):
        e = sells[j][0] - buys[i][0] - c
        if e <= m:
            break
        k = min(buys[i][1] - bi, sells[j][1] - sj, cap - len(edges))
        edges += [e] * k
        bi, sj = bi + k, sj + k
        if bi == buys[i][1]:
            i, bi = i + 1, 0
        if sj == sells[j][1]:
            j, sj = j + 1, 0
    return len(edges), edges


def requote(state, strategy, symbol, side, price, k):
    """Make our resting `make` orders on `side` match (price, size k): keep the ones already at
    `price` (they hold time priority), cancel the rest, add what is missing. price None = no quote."""
    out, kept = [], 0
    for oid, o in state.live(strategy, symbol, side):
        if price is not None and o["price"] == price:
            kept += o["remaining"]
        else:
            out.append(state.cancel(oid))
    if price is not None:
        n = min(k - kept, state.room(symbol, side))
        if n > 0:
            out.append(state.add(symbol, side, price, n, strategy, "make"))
    return out


def cancel_crossed(state, strategy, symbol, side, price):
    """Cancel our own resting orders on `symbol` that an order `side` at `price` would trade against.
    Without this a take could hit our own quote (a self-trade). Cancels go first in the message list;
    the exchange handles messages in order, so they are gone by the time the take arrives."""
    out = []
    for oid, o in list(state.open.items()):
        if o["strategy"] == strategy and o["symbol"] == symbol and o["dir"] != side and not o["cancelling"]:
            if (o["price"] <= price) if side == BUY else (o["price"] >= price):
                out.append(state.cancel(oid))
    return out
