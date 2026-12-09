from exchange.book import Order, OrderBook
from exchange.protocol import BUY, SELL


def mk(book, oid, side, price, size, rest=True):
    o = Order(oid, "x", side, price, size)
    return o, book.add(o, rest)


def test_fifo_inside_a_level():
    b = OrderBook("X")
    mk(b, 1, SELL, 101, 5)
    mk(b, 2, SELL, 101, 5)
    _, fills = mk(b, 3, BUY, 101, 6)
    # Order 1 arrived first, so it fills completely before order 2 gets anything.
    assert [(m.oid, px, n) for m, px, n in fills] == [(1, 101, 5), (2, 101, 1)]
    assert b.orders[2].remaining == 4


def test_better_price_first_even_if_later():
    b = OrderBook("X")
    mk(b, 1, SELL, 102, 5)
    mk(b, 2, SELL, 101, 5)          # later but cheaper
    _, fills = mk(b, 3, BUY, 105, 3)
    assert [(m.oid, px) for m, px, n in fills] == [(2, 101)]
    mk(b, 4, BUY, 90, 5)
    mk(b, 5, BUY, 95, 5)            # better bid arrives later
    _, fills = mk(b, 6, SELL, 80, 2)
    assert [(m.oid, px) for m, px, n in fills] == [(5, 95)]


def test_trades_at_resting_price_not_incoming_price():
    b = OrderBook("X")
    mk(b, 1, SELL, 100, 5)
    _, fills = mk(b, 2, BUY, 110, 5)
    assert fills[0][1] == 100       # the aggressive buyer pays the resting 100, not its own 110


def test_partial_fill_leaves_remainder_resting():
    b = OrderBook("X")
    mk(b, 1, SELL, 100, 3)
    o, fills = mk(b, 2, BUY, 100, 10)
    assert sum(n for *_, n in fills) == 3
    assert o.remaining == 7 and b.orders[2] is o
    assert b.snapshot(15) == ([[100, 7]], [])


def test_ioc_remainder_does_not_rest():
    b = OrderBook("X")
    mk(b, 1, SELL, 100, 3)
    o, _ = mk(b, 2, BUY, 100, 10, rest=False)
    assert o.remaining == 7 and 2 not in b.orders and b.best(BUY) is None


def test_multi_level_sweep_stops_at_limit_price():
    b = OrderBook("X")
    for oid, (px, n) in enumerate([(100, 2), (101, 2), (102, 2), (103, 2)], start=1):
        mk(b, oid, SELL, px, n)
    o, fills = mk(b, 9, BUY, 102, 10)
    assert [(px, n) for _, px, n in fills] == [(100, 2), (101, 2), (102, 2)]   # 103 is above the limit
    assert o.remaining == 4 and b.best(BUY) == 102 and b.best(SELL) == 103


def test_cancel_removes_order_and_empty_level():
    b = OrderBook("X")
    mk(b, 1, BUY, 99, 5)
    mk(b, 2, BUY, 99, 5)
    assert b.cancel(1).oid == 1
    assert b.snapshot(15)[0] == [[99, 5]]
    assert b.cancel(2).oid == 2 and b.best(BUY) is None and b.prices[BUY] == []
    assert b.cancel(2) is None       # already gone
    assert b.cancel(77) is None      # never existed


def test_snapshot_depth_and_order():
    b = OrderBook("X")
    for i in range(20):
        mk(b, i + 1, BUY, 100 - i, 1)
        mk(b, 100 + i, SELL, 101 + i, 1)
    bids, asks = b.snapshot(15)
    assert len(bids) == len(asks) == 15
    assert bids[0] == [100, 1] and bids[-1] == [86, 1]     # most aggressive first
    assert asks[0] == [101, 1] and asks[-1] == [115, 1]


def test_non_crossing_orders_do_not_trade():
    b = OrderBook("X")
    mk(b, 1, SELL, 101, 5)
    _, fills = mk(b, 2, BUY, 100, 5)
    assert fills == [] and b.best(BUY) == 100 and b.best(SELL) == 101
