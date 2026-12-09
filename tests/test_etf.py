"""ETF arbitrage (SPEC M3): edge formula, leg sizes 10u : 2u : 3u : 2u, walking levels, converts, limits."""
import random

import pytest

from bot import etf, risk
from exchange.protocol import BUY, SELL
from tests.world import send, rejects, world

# One unit = 10 ETF = 3 BOND + 2 AAA + 3 BBB + 2 CCC. Basket value at these bids: 3000 + 8000 + 9000 + 5000 = 25000
# (NAV per ETF share 2500). Fee 100 / Q 50 = 2 per ETF share = 20 per unit; m = 1 per share = 10 per unit.
STOCKS = {"AAA": (4000, 4002), "BBB": (3000, 3002), "CCC": (2500, 2502)}


def books(etf_bid, etf_ask, etf_size=50, stock_size=50, extra=None):
    b = {s: ([(bid, stock_size)], [(ask, stock_size)]) for s, (bid, ask) in STOCKS.items()}
    b["ETF"] = ([(etf_bid, etf_size)] if etf_bid else [], [(etf_ask, etf_size)] if etf_ask else [])
    b.update(extra or {})
    return b


def bot(**kw):
    return etf.Etf(**kw)


def adds(out, symbol):
    return [m for m in out if m["type"] == "add" and m["symbol"] == symbol]


def test_cheap_etf_boundary_and_leg_sizes():
    # E_cheap(1) = 25000 - 10 ask - 20, must be > 10 per unit: ask 2496 -> 20 trades, ask 2497 -> 10 does not
    e, st = world(books(2400, 2497))
    assert bot().decide(st) == []
    e, st = world(books(2400, 2496, etf_size=10))
    out = bot().decide(st)
    legs = {m["symbol"]: (m["dir"], m["price"], m["size"]) for m in out if m["type"] == "add"}
    assert legs == {"ETF": (BUY, 2496, 10), "AAA": (SELL, 4000, 2), "BBB": (SELL, 3000, 3), "CCC": (SELL, 2500, 2)}
    assert not any(m["symbol"] == "BOND" for m in out)               # the BOND leg is never traded here (D7)
    assert not rejects(send(e, st, out))
    assert st.pos == {**st.pos, "ETF": 10, "AAA": -2, "BBB": -3, "CCC": -2}
    assert e.bot.cash == -24960 + 8000 + 9000 + 5000


def test_rich_etf_boundary_and_leg_sizes():
    # E_rich(1) = 10 bid - (3000 + 2*4002 + 3*3002 + 2*2502 = 25014) - 20 > 10  <=>  bid >= 2505
    e, st = world(books(2504, 2600))
    assert bot().decide(st) == []
    e, st = world(books(2505, 2600, etf_size=10))
    out = bot().decide(st)
    legs = {m["symbol"]: (m["dir"], m["price"], m["size"]) for m in out if m["type"] == "add"}
    assert legs == {"ETF": (SELL, 2505, 10), "AAA": (BUY, 4002, 2), "BBB": (BUY, 3002, 3), "CCC": (BUY, 2502, 2)}
    assert not rejects(send(e, st, out)) and st.pos["ETF"] == -10 and st.pos["AAA"] == 2


@pytest.mark.parametrize("m, ask_needed", [(0, 2497), (1, 2496), (3, 2494)])
def test_margin_moves_the_threshold_by_ten_per_unit(m, ask_needed):
    # per unit: 25000 - 10 ask - 20 > 10 m  <=>  ask < 2498 - m
    e, st = world(books(2400, ask_needed))
    assert adds(bot(m=m).decide(st), "ETF")
    e, st = world(books(2400, ask_needed + 1))
    assert not adds(bot(m=m).decide(st), "ETF")


def test_walks_levels_and_stops_when_the_next_unit_does_not_pay():
    b = books(2400, None, extra={"ETF": ([(2400, 5)], [(2490, 10), (2494, 10), (2499, 10)])})
    e, st = world(b)
    # unit 1: ETF cost 24900, E = 80. unit 2: cost 24940 more, marginal 25000-24940-20 = 40 > 10.
    # unit 3: cost 24990, marginal 25000 - 24990 - 20 = -10: stop at u = 2.
    out = bot().decide(st)
    assert [(m["dir"], m["price"], m["size"]) for m in adds(out, "ETF")] == [(BUY, 2494, 20)]
    assert [m["size"] for m in (adds(out, "AAA") + adds(out, "BBB") + adds(out, "CCC"))] == [4, 6, 4]
    send(e, st, out)
    # cash: ETF bought at 2490 x10 and 2494 x10, stocks sold at the bids; the 6 BOND of the basket are worth 6000 but are not cash
    assert e.bot.cash == -(24900 + 24940) + (4 * 4000 + 6 * 3000 + 4 * 2500)


def test_needs_a_full_unit_of_depth_on_every_leg():
    e, st = world(books(2400, 2480, etf_size=9))                   # only 9 ETF for sale: not even one unit
    assert bot().decide(st) == []
    e, st = world(books(2400, 2480, etf_size=10, stock_size=1))    # AAA bid has 1 share, a unit needs 2
    assert bot().decide(st) == []


def test_size_is_capped_by_limit_room_in_units_of_ten_and_on_every_stock_leg():
    e, st = world(books(2400, 2480, etf_size=100), pos={"ETF": 85})
    assert adds(bot().decide(st), "ETF")[0]["size"] == 10          # room 15 -> one unit
    e, st = world(books(2400, 2480, etf_size=100), pos={"AAA": -97})
    assert adds(bot().decide(st), "ETF")[0]["size"] == 10          # AAA sell room 3 -> 3 // 2 = 1 unit
    e, st = world(books(2400, 2480, etf_size=100), pos={"AAA": -99})
    assert bot().decide(st) == []                                  # room 1 < 2


def test_convert_needs_at_least_Q_hedged_and_a_multiple_of_ten():
    hedged = {"ETF": 50, "AAA": -10, "BBB": -15, "CCC": -10}
    e, st = world(books(2400, 2600), hedged)
    out = bot(Q=50).decide(st)
    assert [(m["type"], m["symbol"], m["dir"], m["size"]) for m in out] == [("convert", "ETF", SELL, 50)]
    assert not rejects(send(e, st, out))
    assert st.pos["ETF"] == 0 and st.pos["AAA"] == 0 and st.pos["BBB"] == 0 and st.pos["CCC"] == 0 and st.pos["BOND"] == 15
    assert e.bot.cash == -100                                      # the fee
    # 40 hedged < Q = 50: wait
    e, st = world(books(2400, 2600), {"ETF": 40, "AAA": -8, "BBB": -12, "CCC": -8})
    assert bot(Q=50).decide(st) == []
    # ETF 50 but stocks only hedge 4 units: convert what is hedged only if it reaches Q
    e, st = world(books(2400, 2600), {"ETF": 50, "AAA": -8, "BBB": -15, "CCC": -10})
    assert bot(Q=50).decide(st) == []
    out = bot(Q=30).decide(st)
    assert [(m["dir"], m["size"]) for m in out] == [(SELL, 40)]
    # mirror: short ETF, long the basket stocks -> create ETF (BUY)
    e, st = world(books(2400, 2600), {"ETF": -50, "AAA": 10, "BBB": 15, "CCC": 10, "BOND": -15})
    out = bot().decide(st)
    assert [(m["dir"], m["size"]) for m in out] == [(BUY, 50)]
    assert not rejects(send(e, st, out)) and st.pos["BOND"] == -30 and st.pos["ETF"] == 0


def test_convert_is_skipped_or_shrunk_when_the_bond_leg_would_breach_its_limit():
    hedged = {"ETF": 50, "AAA": -10, "BBB": -15, "CCC": -10, "BOND": 90}   # +15 BOND would make 105
    e, st = world(books(2400, 2600), hedged)
    assert bot(Q=50).decide(st) == []
    hedged["ETF"], hedged["AAA"], hedged["BBB"], hedged["CCC"] = 70, -14, -21, -14
    e, st = world(books(2400, 2600), {**hedged, "BOND": 82})              # 70 -> +21 = 103 no; 60 -> +18 = 100 yes
    out = bot(Q=50).decide(st)
    assert [(m["type"], m["size"]) for m in out] == [("convert", 60)]
    assert not rejects(send(e, st, out))


def test_take_comes_before_convert():
    hedged = {"ETF": 50, "AAA": -10, "BBB": -15, "CCC": -10}
    e, st = world(books(2510, 2600), hedged)         # ETF bid 2510: rich, selling it back closes the position at a profit
    out = bot().decide(st)
    assert {m["type"] for m in out} == {"add"} and adds(out, "ETF")[0]["dir"] == SELL


def test_replayed_on_the_real_engine_every_take_fills_fully_stays_hedged_and_within_limits():
    rng = random.Random(11)
    took = 0
    for _ in range(300):
        nav = 25000
        shift = rng.randint(-25, 25)
        b = books(2500 + shift - rng.randint(0, 6), 2500 + shift + rng.randint(0, 6),
                  etf_size=rng.randint(5, 40), stock_size=rng.randint(2, 30),
                  extra=None)
        b["ETF"] = ([(2500 + shift - 2, rng.randint(5, 40)), (2500 + shift - 3, 30)],
                    [(2500 + shift + 2, rng.randint(5, 40)), (2500 + shift + 3, 30)])
        e, st = world(b, {"ETF": rng.choice([0, 0, 10, 40, -30]), "BOND": rng.randint(-60, 60)})
        # keep the starting state hedged so exposure must stay zero
        q = st.pos["ETF"]
        for s, w in (("AAA", 2), ("BBB", 3), ("CCC", 2)):
            e.bot.pos[s] = st.pos[s] = -w * q // 10
        out = bot(m=rng.choice([0, 1])).decide(st)
        replies = send(e, st, out)
        assert not rejects(replies)
        if any(m["type"] == "add" for m in out):
            took += 1
            assert not any(e.bot.open[side][s] for side in (BUY, SELL) for s in e.symbols)   # nothing rests
        assert all(abs(e.bot.pos[s]) <= e.limits[s] for s in e.symbols)
        assert all(abs(x) < 1e-9 for x in risk.exposures(st).values())                 # still hedged
    assert took > 60


def test_risk_exposures_net_the_converted_symbols():
    e, st = world(pos={"ETF": 10, "AAA": -2, "BBB": -3, "CCC": -2, "ADR": 4, "CS": -4})
    assert all(abs(v) < 1e-9 for v in risk.exposures(st).values())
    st.pos["ETF"] = 7
    ex = risk.exposures(st)
    assert ex["AAA"] == pytest.approx(-2 + 1.4) and ex["BBB"] == pytest.approx(-3 + 2.1) and "BOND" not in ex


def test_convert_off_never_converts():
    hedged = {"ETF": 50, "AAA": -10, "BBB": -15, "CCC": -10}
    e, st = world(books(2400, 2600), hedged)
    assert [m["type"] for m in bot(Q=50).decide(st)] == ["convert"]
    assert bot(Q=50, convert=False).decide(st) == []
