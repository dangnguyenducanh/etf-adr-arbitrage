"""bond.decide on hand-built books (SPEC M2): bounds, pennying, flatten mode, own orders, take rule."""
import random

from bot import bond
from bot.client import BotState, load_public
from exchange.protocol import BUY, SELL


def state(bids=(), asks=(), q=0):
    st = BotState(load_public())
    st.books["BOND"] = ([list(b) for b in bids], [list(a) for a in asks])
    st.pos["BOND"] = q
    return st


def adds(msgs, side):
    return [m for m in msgs if m["type"] == "add" and m["dir"] == side]


def own_order(st, side, price, size, acked=True):
    """A resting order of ours, as if sent earlier; the book must contain it too."""
    msg = st.add("BOND", side, price, size, bond.NAME, "make")
    st.open[msg["order_id"]]["acked"] = acked
    return msg["order_id"]


def test_empty_book_quotes_999_and_1001():
    msgs = bond.decide(state(), k=10)
    assert [(m["dir"], m["price"], m["size"]) for m in msgs] == [(BUY, 999, 10), (SELL, 1001, 10)]


def test_pennies_one_tick_inside_the_best_other_order():
    msgs = bond.decide(state(bids=[(996, 5), (995, 9)], asks=[(1004, 3)]), k=10)
    assert adds(msgs, BUY)[0]["price"] == 997 and adds(msgs, SELL)[0]["price"] == 1003


def test_joins_the_level_instead_of_going_past_999_and_1001():
    msgs = bond.decide(state(bids=[(999, 5)], asks=[(1001, 3)]), k=10)
    assert adds(msgs, BUY)[0]["price"] == 999 and adds(msgs, SELL)[0]["price"] == 1001


def test_quote_bounds_hold_on_random_books_and_positions():
    rng = random.Random(1)
    for _ in range(1000):
        bids = sorted({rng.randint(990, 1004) for _ in range(rng.randint(0, 4))}, reverse=True)
        asks = sorted({rng.randint(996, 1010) for _ in range(rng.randint(0, 4))})
        # no crossing books and nothing to take: take rule has its own tests
        bids = [b for b in bids if b <= 1000]
        asks = [a for a in asks if a >= 1000]
        q = rng.randint(-100, 100)
        soft = 50
        msgs = bond.decide(state([(b, 3) for b in bids], [(a, 3) for a in asks], q), k=30, soft=soft)
        for m in adds(msgs, BUY):
            assert m["price"] <= 999 or (m["price"] == 1000 and q < -soft)       # flatten mode is exactly 1000
        for m in adds(msgs, SELL):
            assert m["price"] >= 1001 or (m["price"] == 1000 and q > soft)
        if q > soft:
            assert not adds(msgs, BUY)
        if q < -soft:
            assert not adds(msgs, SELL)


def test_heavy_long_offers_at_exactly_1000_and_stops_bidding():
    msgs = bond.decide(state(bids=[(997, 5)], asks=[(1003, 5)], q=51), k=10, soft=50)
    assert not adds(msgs, BUY)
    assert [(m["price"], m["size"]) for m in adds(msgs, SELL)] == [(1000, 10)]


def test_heavy_short_bids_at_exactly_1000_and_stops_offering():
    msgs = bond.decide(state(bids=[(997, 5)], asks=[(1003, 5)], q=-51), k=10, soft=50)
    assert not adds(msgs, SELL)
    assert [(m["price"], m["size"]) for m in adds(msgs, BUY)] == [(1000, 10)]


def test_at_the_soft_limit_exactly_it_still_quotes_both_sides():
    msgs = bond.decide(state(q=50), k=10, soft=50)
    assert adds(msgs, BUY) and adds(msgs, SELL)


def test_own_resting_order_is_not_mistaken_for_the_market():
    st = state()
    oid = own_order(st, BUY, 998, 10)
    own_order(st, SELL, 1002, 10)
    st.books["BOND"] = ([[998, 10], [997, 4]], [[1002, 10], [1003, 4]])     # book includes our orders
    # best other bid is 997, so the target is 998: exactly where we already are. Nothing to do.
    assert bond.decide(st, k=10) == []
    assert oid in st.open and not st.open[oid]["cancelling"]


def test_keeps_an_order_at_the_target_and_moves_one_that_is_not():
    st = state()
    old = own_order(st, BUY, 997, 10)
    st.books["BOND"] = ([[997, 10], [995, 5]], [])        # best other bid 995: target 996, we sit at 997
    msgs = bond.decide(st, k=10)
    assert {"type": "cancel", "order_id": old} in msgs
    assert [m["price"] for m in adds(msgs, BUY)] == [996]


def test_does_not_penny_itself_when_alone():
    st = state()
    own_order(st, BUY, 999, 10)
    own_order(st, SELL, 1001, 10)
    st.books["BOND"] = ([[999, 10]], [[1001, 10]])
    assert bond.decide(st, k=10) == []        # ex-self book is empty -> target 999/1001, already resting


def test_tops_up_a_partly_filled_order_without_cancelling_it():
    st = state()
    oid = own_order(st, BUY, 999, 30)
    st.apply({"type": "fill", "order_id": oid, "symbol": "BOND", "dir": BUY, "price": 999, "size": 12})
    st.books["BOND"] = ([[999, 18]], [])
    msgs = bond.decide(st, k=30, soft=1000)
    assert [(m["price"], m["size"]) for m in adds(msgs, BUY)] == [(999, 12)]
    assert not [m for m in msgs if m["type"] == "cancel" and m["order_id"] == oid]


def test_orders_being_cancelled_are_ignored_but_still_leave_the_ex_self_book():
    st = state()
    oid = own_order(st, BUY, 999, 10)
    st.books["BOND"] = ([[999, 10]], [])
    st.cancel(oid)                      # e.g. the risk layer cancelled it
    msgs = bond.decide(st, k=10)
    assert [(m["price"], m["size"]) for m in adds(msgs, BUY)] == [(999, 10)]    # re-quoted, not duplicated


def test_size_never_exceeds_limit_room():
    assert adds(bond.decide(state(q=95), k=30, soft=1000), BUY)[0]["size"] == 5      # 5 shares of buy room left
    assert adds(bond.decide(state(q=-95), k=30, soft=1000), SELL)[0]["size"] == 5    # 5 shares of sell room left
    assert adds(bond.decide(state(q=-95), k=30, soft=1000), BUY)[0]["size"] == 30    # plenty of buy room


def test_takes_asks_below_fair_and_bids_above_fair_only():
    st = state(bids=[(1002, 4), (1001, 3), (999, 9)], asks=[(998, 5), (999, 2), (1000, 7), (1003, 5)])
    msgs = bond.decide(st, k=10)
    assert [(m["dir"], m["price"], m["size"]) for m in msgs] == [
        (BUY, 998, 5), (BUY, 999, 2), (SELL, 1002, 4), (SELL, 1001, 3)]
    assert all(m["type"] == "add" for m in msgs)        # takes only, no quotes on a book we just crossed


def test_take_is_limited_by_room():
    msgs = bond.decide(state(asks=[(998, 50)], q=90), k=10)
    assert [(m["dir"], m["size"]) for m in msgs] == [(BUY, 10)]


def test_penny_off_quotes_fixed_999_and_1001():
    msgs = bond.decide(state(bids=[(996, 5)], asks=[(1004, 3)]), k=10, penny=False)
    assert adds(msgs, BUY)[0]["price"] == 999 and adds(msgs, SELL)[0]["price"] == 1001
