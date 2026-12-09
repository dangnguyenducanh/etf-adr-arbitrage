"""ADR pairing (SPEC M3): trades only when edge > c + m, leg sizes, walking levels, converts, limits."""
import math
import random

import pytest

from bot import adr, legs, risk
from exchange.protocol import BUY, SELL
from tests.world import send, rejects, world


def bot(**kw):
    return adr.Adr(**kw)


def msgs_by(msgs, symbol):
    return [m for m in msgs if m.get("symbol") == symbol and m["type"] == "add"]


def books(adr_bid, adr_ask, cs_bid, cs_ask, size=5):
    return {"ADR": ([(adr_bid, size)], [(adr_ask, size)]), "CS": ([(cs_bid, size)], [(cs_ask, size)])}


def test_cheap_adr_buys_adr_and_sells_cs_in_equal_size_at_the_touch():
    e, st = world(books(1990, 1995, 1999, 2001))      # ask_ADR 1995 vs bid_CS 1999: gross 4, c = 1, edge 3
    out = bot().decide(st)
    a, c = msgs_by(out, "ADR")[0], msgs_by(out, "CS")[0]
    assert (a["dir"], a["price"], a["size"]) == (BUY, 1995, 5)
    assert (c["dir"], c["price"], c["size"]) == (SELL, 1999, 5)
    replies = send(e, st, out)
    assert not rejects(replies) and st.pos["ADR"] == 5 and st.pos["CS"] == -5   # hedged pair
    assert e.bot.cash == -5 * 1995 + 5 * 1999 and e.stats["n_self_trades"] == 0


def test_rich_adr_sells_adr_and_buys_cs():
    e, st = world(books(2005, 2010, 1999, 2001))      # bid_ADR 2005 vs ask_CS 2001: edge 4 - 1 = 3
    out = bot().decide(st)
    a, c = msgs_by(out, "ADR")[0], msgs_by(out, "CS")[0]
    assert (a["dir"], a["price"], a["size"]) == (SELL, 2005, 5)
    assert (c["dir"], c["price"], c["size"]) == (BUY, 2001, 5)


@pytest.mark.parametrize("m", [0, 1, 2, 0.5])
def test_trades_only_when_the_edge_beats_the_fee_plus_margin(m):
    # c = fee / Q = 10 / 10 = 1, so the gross gap bid_CS - ask_ADR must be strictly above 1 + m
    for gap in range(0, 8):
        e, st = world(books(1980, 1990, 1990 + gap, 2020))
        out = bot(m=m).decide(st)
        assert bool(msgs_by(out, "ADR")) == (gap > 1 + m), (m, gap)


def test_walks_two_levels_while_each_share_still_pays_and_prices_at_the_worst_level():
    b = {"ADR": ([(1980, 5)], [(1995, 2), (1996, 3), (1999, 9)]), "CS": ([(2000, 4), (1998, 4)], [(2010, 5)])}
    e, st = world(b)
    # pairs: ADR 1995 x2 vs CS 2000 (edge 4), ADR 1996 x2 vs CS 2000 (edge 3), ADR 1996 x1 vs CS 1998 (edge 1: not > 0? 1998-1996-1 = 1 > 0 yes),
    # then ADR 1996 gone (3 shares used), next ADR 1999 vs CS 1998: edge -2 stop
    out = bot().decide(st)
    a, c = msgs_by(out, "ADR")[0], msgs_by(out, "CS")[0]
    assert a["size"] == c["size"] == 5 and a["price"] == 1996 and c["price"] == 1998
    send(e, st, out)
    assert e.bot.cash == -(2 * 1995 + 3 * 1996) + (4 * 2000 + 1 * 1998)
    assert out[0]["type"] == "add"


def test_size_is_capped_by_limit_room_on_both_legs():
    e, st = world(books(1980, 1990, 2005, 2010, size=50), pos={"ADR": 7, "CS": -2})
    out = bot().decide(st)
    assert msgs_by(out, "ADR")[0]["size"] == 3 and msgs_by(out, "CS")[0]["size"] == 3   # ADR room 10-7 = 3, CS room 10-2 = 8
    e, st = world(books(1980, 1990, 2005, 2010, size=50), pos={"ADR": 0, "CS": -9})
    assert msgs_by(bot().decide(st), "ADR")[0]["size"] == 1


def test_no_book_no_trade():
    e, st = world({"ADR": ([], [(1995, 5)]), "CS": ([(2000, 5)], [])})
    assert msgs_by(bot().decide(st), "ADR")[0]["size"] == 5       # ask and bid exist on the sides we need
    e, st = world({"ADR": ([], []), "CS": ([], [])})
    assert bot().decide(st) == []


def test_convert_fires_at_Q_never_below_and_with_the_right_side_and_size():
    for q, expect in ((9, None), (10, 10)):
        e, st = world(books(1980, 2030, 1990, 2020), pos={"ADR": q, "CS": -q})
        out = bot(Q=10).decide(st)
        if expect is None:
            assert out == []
        else:
            assert [(m["type"], m["symbol"], m["dir"], m["size"]) for m in out] == [("convert", "ADR", SELL, 10)]
            assert not rejects(send(e, st, out)) and st.pos["ADR"] == 0 and st.pos["CS"] == 0
    e, st = world(books(1980, 2030, 1990, 2020), pos={"ADR": -6, "CS": 6})        # mirror, Q = 5
    out = bot(Q=5).decide(st)
    assert [(m["type"], m["dir"], m["size"]) for m in out] == [("convert", BUY, 6)]
    e, st = world(books(1980, 2030, 1990, 2020), pos={"ADR": 10, "CS": -3})       # unhedged: min(10, 3) = 3 < Q
    assert bot(Q=5).decide(st) == []


def test_take_before_convert_when_an_offsetting_gap_is_open():
    # long ADR / short CS, and now the ADR is rich: sell ADR, buy CS closes the pair at a profit and no fee is paid
    e, st = world(books(2005, 2030, 1990, 2001), pos={"ADR": 10, "CS": -10})
    out = bot().decide(st)
    assert {m["type"] for m in out} == {"add"} and msgs_by(out, "ADR")[0]["dir"] == SELL


def test_own_quote_in_the_way_is_cancelled_before_the_take_and_never_traded_against():
    e, st = world(books(1980, 1995, 1999, 2001))
    q = st.add("ADR", SELL, 1995, 3, "adr", "make")             # our own ask sitting at the price we are about to lift
    send(e, st, [q])
    e.out.clear()
    b, a = e.books["ADR"].snapshot(15)
    st.books["ADR"] = (b, a)
    out = bot().decide(st)
    assert out[0]["type"] == "cancel" and out[0]["order_id"] == q["order_id"]
    send(e, st, out)
    assert e.stats["n_self_trades"] == 0


def test_replayed_on_the_real_engine_takes_fill_completely_and_never_breach_limits():
    rng = random.Random(3)
    took = 0
    for _ in range(300):
        a_bid = 2000 + rng.randint(-8, 4)
        b = {"ADR": ([(a_bid, rng.randint(1, 9)), (a_bid - 1, 5)], [(a_bid + rng.randint(1, 6), rng.randint(1, 9)), (a_bid + 9, 9)]),
             "CS": ([(1999, rng.randint(1, 9)), (1998, 6)], [(2001, rng.randint(1, 9)), (2002, 6)])}
        pos = {"ADR": rng.randint(-10, 10), "CS": rng.randint(-10, 10)}
        e, st = world(b, pos)
        out = bot(m=rng.choice([0, 1])).decide(st)
        replies = send(e, st, out)
        assert not rejects(replies)
        takes = [m for m in out if m["type"] == "add"]
        if takes:
            took += 1
            assert all(abs(e.bot.pos[s]) <= e.limits[s] for s in e.symbols)
            assert not any(e.bot.open[side][s] for side in (BUY, SELL) for s in e.symbols)   # nothing rests: IOC-like
    assert took > 50


def test_make_quotes_rest_inside_the_bound_hedge_and_skew():
    e, st = world(books(1980, 2030, 1999, 2001))
    x = bot(make=True, k=5)
    out = x.decide(st)
    adds = msgs_by(out, "ADR")
    # fair 2000, c = 1, half CS spread 1, margin 1 -> h = 3: bid 1997, ask 2003
    assert sorted((m["dir"], m["price"], m["size"]) for m in adds) == [(BUY, 1997, 5), (SELL, 2003, 5)]
    # inventory skew (A-S eq. 29): long exposure pushes both quotes down
    x2 = bot(make=True, k=5, gamma=1e-3, hedge_above=5)
    x2.var.var = 0.25
    st.pos["ADR"], st.pos["CS"] = 4, 0                         # e = +4; (T - t) = 1994 ticks left
    out2 = {m["dir"]: m["price"] for m in msgs_by(x2.decide(st), "ADR")}
    shift = 4 * 1e-3 * 0.25 * (2000 - 5 - 1)
    assert out2[BUY] == math.floor(2000 - shift - 3) and out2[SELL] == math.ceil(2000 - shift + 3)   # r = mid CS - shift
    assert out2[BUY] < 1997 and out2[SELL] < 2003        # both quotes moved down by the skew
    # a fill leaves exposure e != 0 -> hedge it in CS at the touch, next tick
    hedge = bot(make=True).hedge(st)
    assert [(m["symbol"], m["dir"], m["size"], m["price"]) for m in hedge] == [("CS", SELL, 4, 1999)]
    st.pos["ADR"] = 0
    assert bot(make=True).hedge(st) == []


def test_make_quote_never_crosses_the_book():
    e, st = world(books(1980, 1990, 1999, 2001))     # ADR ask at 1990 is below the target bid 1997
    out = bot(make=True, m=10).decide(st)            # m = 10: no take is open, only the quote
    bids = [m["price"] for m in msgs_by(out, "ADR") if m["dir"] == BUY]
    assert bids == [1989]                            # clipped to ask - 1 instead of 1997


def test_convert_off_never_converts_and_still_takes():
    e, st = world(books(1980, 2030, 1990, 2020), pos={"ADR": 10, "CS": -10})
    assert [m["type"] for m in bot(Q=10).decide(st)] == ["convert"]
    assert bot(Q=10, convert=False).decide(st) == []
    e, st = world(books(1990, 1995, 1999, 2001))
    assert msgs_by(bot(convert=False).decide(st), "ADR")          # the arbitrage itself is unchanged


def test_composite_sends_cancels_before_adds_so_a_moved_quote_never_trades_with_its_own_old_quote():
    # Found in step 4 (PROGRESS D36): CS jumps up, the ADR bid target moves above our resting ask. If the new bid
    # went out before the cancel of the old ask, the bid would cross it and trade with ourselves.
    from bot.main import Composite
    b = {"ADR": ([(1990, 5)], [(2060, 5)]), "CS": ([(2030, 5)], [(2032, 5)])}
    e, st = world(b)
    own = st.add("ADR", SELL, 2005, 5, "adr", "make")             # an old ask, now far below the new fair value
    assert not rejects(send(e, st, [own]))
    out = Composite(["adr"], {"adr": dict(make=True, k=5)}).decide(st)
    kinds = [m["type"] for m in out]
    assert "cancel" in kinds and "add" in kinds and kinds.index("add") > max(i for i, k in enumerate(kinds) if k == "cancel")
    assert not rejects(send(e, st, out)) and e.stats["n_self_trades"] == 0
