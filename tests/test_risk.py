"""risk.can_add / can_convert against the real engine (property test), stale cancels, message cap, A-S skew."""
import random

import pytest

from bot import risk
from bot.client import BotState, load_public
from exchange.engine import Engine
from exchange.protocol import BUY, SELL

PUBLIC = load_public()
BASE = {"BOND": 1000, "CS": 2000, "ADR": 2000, "AAA": 4000, "BBB": 3000, "CCC": 2500, "ETF": 2500}


def fresh():
    e = Engine(PUBLIC)
    e.is_open = True
    e.fair = {s: float(p) for s, p in BASE.items()}
    return e, BotState(PUBLIC)


def sync(e, st):
    for m in e.out:
        st.apply(m)
    e.out.clear()


def test_can_add_and_can_convert_agree_with_the_engine_on_random_states():
    """1,000+ random states built by really driving the engine: resting orders, partial fills,
    cancels, converts. Whatever the state, the pre-check says yes exactly when the engine accepts."""
    rng = random.Random(7)
    checked = accepted = rejected = 0
    for episode in range(60):
        e, st = fresh()
        for step in range(50):
            e.msgs_this_tick = 0
            sym = rng.choice(e.symbols)
            base = BASE[sym]
            kind = rng.choice(["add", "add", "add", "convert", "cancel", "market_rest", "market_ioc"])
            if kind == "market_rest":
                e.market_order(sym, rng.choice([BUY, SELL]), base + rng.randint(-3, 3), rng.randint(1, 12), ioc=False)
            elif kind == "market_ioc":
                e.market_order(sym, rng.choice([BUY, SELL]), base + rng.choice([-5, 5]), rng.randint(1, 15), ioc=True)
            elif kind == "cancel" and st.open:
                e.handle(st.cancel(rng.choice(sorted(st.open))))
            elif kind == "convert":
                sym = rng.choice(["ADR", "ETF"])
                size = rng.choice([1, 3, 10] if sym == "ADR" else [5, 10, 20, 30, 50])
                side = rng.choice([BUY, SELL])
                expect = risk.can_convert(st, sym, side, size)
                e.handle(st.convert(sym, side, size, "t"))
                got = not any(m["type"] == "reject" for m in e.out)
                assert expect == got, (episode, step, sym, side, size, st.pos)
                checked += 1
                accepted += got
                rejected += not got
            elif kind == "add":
                side, size = rng.choice([BUY, SELL]), rng.randint(1, 80 if sym in ("BOND", "AAA", "BBB", "CCC", "ETF") else 15)
                expect = risk.can_add(st, sym, side, size)
                e.handle(st.add(sym, side, base + rng.randint(-3, 3), size, "t", "make"))
                got = not any(m["type"] == "reject" for m in e.out)
                assert expect == got, (episode, step, sym, side, size, st.pos)
                checked += 1
                accepted += got
                rejected += not got
            sync(e, st)
            # the bot's view and the exchange's agree, and the limits hold
            assert st.pos == e.bot.pos and st.cash == e.bot.cash
            assert all(abs(e.bot.pos[s]) <= e.limits[s] for s in e.symbols)
    assert checked >= 1000 and accepted > 200 and rejected > 200      # both outcomes are well covered


def test_can_add_rejects_non_positive_sizes_and_can_convert_checks_the_unit():
    e, st = fresh()
    assert not risk.can_add(st, "BOND", BUY, 0)
    assert risk.can_add(st, "BOND", BUY, 100) and not risk.can_add(st, "BOND", BUY, 101)
    assert not risk.can_convert(st, "ETF", BUY, 15)         # not a multiple of 10
    assert risk.can_convert(st, "ETF", BUY, 10)
    assert not risk.can_convert(st, "NOPE", BUY, 10)


def test_cancel_frees_room_inside_the_same_tick():
    e, st = fresh()
    a = st.add("CS", BUY, 1990, 10, "t", "make")
    assert not risk.can_add(st, "CS", BUY, 1)
    st.cancel(a["order_id"])
    assert risk.can_add(st, "CS", BUY, 10)


def test_stale_cancels_make_by_age_and_take_after_one_tick():
    st = BotState(PUBLIC)
    st.t = 0
    ids = {p: st.add("BOND", BUY, 999, 1, "bond", p)["order_id"] for p in ("make", "take", "hedge")}
    for oid in ids.values():
        st.open[oid]["acked"] = True
    assert risk.stale_cancels(st, max_age=20) == []                                   # age 0: nothing
    st.t = 1
    got = {m["order_id"] for m in risk.stale_cancels(st, max_age=20)}
    assert got == {ids["take"], ids["hedge"]}                                         # age 1: IOC emulation
    st.t = 21
    assert {m["order_id"] for m in risk.stale_cancels(st, max_age=20)} == {ids["make"]}   # others already cancelling
    st2 = BotState(PUBLIC)
    st2.t = 0
    o = st2.add("BOND", BUY, 999, 1, "bond", "make")["order_id"]
    st2.open[o]["acked"] = True
    st2.t = 500
    assert risk.stale_cancels(st2, max_age=None) == []                                # None = never refresh makes


def test_cap_messages_drops_adds_first_and_unregisters_them():
    st = BotState(PUBLIC)
    keep = st.add("BOND", BUY, 999, 5, "t", "make")
    c = st.cancel(keep["order_id"])
    drop = st.add("BOND", SELL, 1001, 5, "t", "make")
    out = risk.cap_messages(st, [keep, c, drop], limit=2)
    assert out == [keep, c] and drop["order_id"] not in st.open
    out = risk.cap_messages(st, [c, st.add("BOND", SELL, 1002, 1, "t", "make")], limit=1)
    assert out == [c]


def test_reservation_price_is_avellaneda_stoikov_eq_29():
    # r = s - q * gamma * sigma^2 * (T - t); long 5 shares, gamma 0.001, sigma^2 0.25, 1000 ticks left
    assert risk.reservation_price(2000.0, 5, 0.001, 0.25, 1000) == pytest.approx(2000 - 5 * 0.001 * 0.25 * 1000)
    assert risk.reservation_price(2000.0, -5, 0.001, 0.25, 1000) > 2000      # short: quote higher
    assert risk.reservation_price(2000.0, 5, 0.0, 0.25, 1000) == 2000.0     # gamma 0: no skew


def test_ewma_var_tracks_squared_changes_and_ignores_missing_mids():
    v = risk.EwmaVar(half_life=10)
    assert v.update(None) == 0.0 and v.update(100.0) == 0.0          # first mid: no change yet
    for i in range(1, 400):
        x = v.update(100.0 + (i % 2) * 2.0)                          # alternating +-2: squared change 4
    assert x == pytest.approx(4.0, rel=1e-3)
    assert v.update(None) == x                                        # a missing mid changes nothing
