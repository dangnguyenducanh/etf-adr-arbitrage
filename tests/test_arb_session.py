"""Legging backstop, and end-to-end sessions of bond_adr / full over loopback TCP (SPEC M3 checks)."""
import pandas as pd
import pytest

from bot import risk
from bot.main import Composite
from exchange.protocol import BUY, SELL, convert_delta
from scripts.run_sessions import attribution
from tests.test_session import run
from tests.world import rejects, send, world


FULL = {"bond": {"k": 30, "soft": 50}, "adr": {"Q": 10, "m": 0}, "etf": {"Q": 50, "m": 1}}


def bot(names=("bond", "adr", "etf"), **kw):
    return Composite(list(names), FULL, **kw)


# ---- legging backstop -----------------------------------------------------------------------
def test_legging_flattens_a_stray_leg_after_two_ticks_and_not_before():
    b = {"CS": ([(1999, 6)], [(2001, 6)]), "ADR": ([(1990, 5)], [(2010, 5)])}
    e, st = world(b, pos={"ADR": 5})                       # long 5 ADR, the CS hedge never happened
    lg = risk.Legging(after=2)
    assert lg.decide(st) == []                              # first sighting: strategies may still hedge
    out = lg.decide(st)                                     # second consecutive decision with e != 0
    assert [(m["symbol"], m["dir"], m["price"], m["size"]) for m in out] == [("CS", SELL, 1999, 5)]
    assert not rejects(send(e, st, out)) and risk.exposures(st)["CS"] == 0
    assert lg.decide(st) == [] and lg.age == {}             # flat again: counter reset


def test_legging_skips_a_leg_a_strategy_already_traded_and_respects_tolerance():
    b = {"CS": ([(1999, 6)], [(2001, 6)])}
    e, st = world(b, pos={"ADR": 5})
    lg = risk.Legging(after=2)
    lg.decide(st)
    assert lg.decide(st, skip={"CS"}) == []                 # the strategy's own CS order is in flight
    lg = risk.Legging(after=2, tol={"CS": 5})
    lg.decide(st)
    assert lg.decide(st) == []                              # |e| = 5 is within the tolerance


def test_legging_catches_a_hedge_that_the_message_cap_dropped():
    # A strategy sent both legs but the second was lost (here: we deliver only the ADR leg to the engine).
    from bot import adr
    b = {"ADR": ([(1980, 5)], [(1995, 5)]), "CS": ([(2000, 5)], [(2002, 5)])}
    e, st = world(b)
    out = adr.Adr().decide(st)
    assert len(out) == 2
    send(e, st, [out[0]])                                   # only the ADR buy arrives
    st.unsend(out[1]["order_id"])
    st.books["ADR"] = e.books["ADR"].snapshot(15)           # the cheap ADR ask is gone, so no new arbitrage is open
    assert st.pos["ADR"] == 5 and st.pos["CS"] == 0
    c = bot(("adr",))
    first, second = c.decide(st), c.decide(st)
    assert not [m for m in first if m.get("symbol") == "CS" and m["type"] == "add"]
    flat = [m for m in second if m.get("symbol") == "CS" and m["type"] == "add"]
    assert [(m["dir"], m["size"]) for m in flat] == [(SELL, 5)]


# ---- attribution --------------------------------------------------------------------------------
def test_attribution_sums_to_the_exchange_pnl_by_hand():
    conv = {"ADR": {"fee": 10, "unit": 1, "basket": {"CS": 1}},
            "ETF": {"fee": 100, "unit": 10, "basket": {"BOND": 3, "AAA": 2, "BBB": 3, "CCC": 2}}}
    fair = {"BOND": 1000.0, "CS": 2000.0, "ADR": 2000.0, "AAA": 4000.0, "BBB": 3000.0, "CCC": 2500.0, "ETF": 2500.0}
    fills = [dict(strategy="bond", kind="fill", symbol="BOND", dir="BUY", price=999, size=4, fee=0),
             dict(strategy="etf", kind="fill", symbol="ETF", dir="BUY", price=2496, size=10, fee=0),
             dict(strategy="etf", kind="fill", symbol="AAA", dir="SELL", price=4000, size=2, fee=0),
             dict(strategy="etf", kind="fill", symbol="BBB", dir="SELL", price=3000, size=3, fee=0),
             dict(strategy="etf", kind="fill", symbol="CCC", dir="SELL", price=2500, size=2, fee=0),
             dict(strategy="etf", kind="convert", symbol="ETF", dir="SELL", price=0, size=10, fee=100),
             dict(strategy="bond", kind="fill", symbol="BOND", dir="SELL", price=1001, size=3, fee=0),
             dict(strategy="zzz", kind="fill", symbol="CS", dir="BUY", price=1999, size=1, fee=0)]
    got = attribution(fills, conv, fair)
    assert got["bond"] == 4 * 1 + 3 * 1                      # edge per share vs 1000
    assert got["etf"] == (25000 - 24960) - 100               # basket (incl 3 BOND at 1000) minus ETF cost, minus fee
    assert got["other"] == 1.0                               # unknown tags go to "other"
    # exchange view: cash + marked positions
    cash = -4 * 999 - 24960 + 8000 + 9000 + 5000 - 100 + 3 * 1001 - 1999
    pos = {"BOND": 4 - 3 + 3, "CS": 1}
    assert cash + sum(q * fair[s] for s, q in pos.items()) == pytest.approx(sum(got.values()))


# ---- real sessions -----------------------------------------------------------------------------
@pytest.mark.parametrize("names", [("bond", "adr"), ("bond", "adr", "etf")])
def test_session_checks_no_rejects_no_self_trades_hedged_and_edges_as_predicted(names):
    converts = 0
    for seed in range(3):
        s, st = run(bot(names), seed, ticks=500)
        r, eng = s.result(), s.eng
        converts += r["n_converts"]
        assert r["n_reject_limit"] == 0 and r["n_reject_other"] == 0 and r["n_self_trades"] == 0
        assert st.pos == eng.bot.pos and st.cash == eng.bot.cash
        assert r["shares_filled"] > 0
        # hedged by construction: no net exposure to CS, AAA, BBB or CCC at any tick
        assert all(r[f"maxexp_{x}"] < 1e-9 for x in ("CS", "AAA", "BBB", "CCC"))
        # every position limit held at every tick (max |q| is tracked on the exchange side at each tick)
        assert all(r[f"maxabs_{x}"] <= eng.limits[x] for x in eng.symbols)
        # the ADR/ETF convert fees are what the exchange charged
        assert r["conv_fees"] == sum(f["fee"] for f in eng.fill_log if f["kind"] == "convert")
    assert converts > 0


def test_full_session_is_deterministic_and_does_not_change_the_market():
    a = run(bot(), 4, ticks=300)[0].result()
    b = run(bot(), 4, ticks=300)[0].result()
    c = run(bot(("bond",)), 4, ticks=300)[0].result()
    assert a["log_sha256"] == b["log_sha256"]
    assert a["fair_sha256"] == c["fair_sha256"] and a["maker_sha256"] == c["maker_sha256"]
    assert a["pnl_final"] != c["pnl_final"]


def test_adr_and_etf_arbitrage_never_trade_a_leg_alone_so_exposure_stays_zero_in_a_full_run():
    from scripts.run_sessions import run_one
    row, ticks, fills = run_one(("full", {"bot": "strategies", "strategies": ["bond", "adr", "etf"], "params": FULL,
                                           "risk": {"max_age": None}}, 7, 600))
    f = pd.DataFrame(fills)
    assert abs(row["pnl_bond"] + row["pnl_adr"] + row["pnl_etf"] + row["pnl_other"] - row["pnl_final"]) < 1e-6
    arb = f[(f.kind == "fill") & f.group.notna()]
    # both legs of an entry have the same share count (ADR vs CS), and the ETF legs follow 10 : 2 : 3 : 2
    for (grp, strat), g in arb.groupby(["group", "strategy"]):
        sz = g.groupby("symbol")["size"].sum()
        if strat == "adr":
            assert sz["ADR"] == sz["CS"]
        else:
            assert sz["AAA"] * 5 == sz["ETF"] and sz["BBB"] * 10 == sz["ETF"] * 3 and sz["CCC"] * 5 == sz["ETF"]


def test_delay_makes_strategies_read_old_books_but_current_positions():
    e, st = world({"ADR": ([(1980, 5)], [(1995, 5)]), "CS": ([(2000, 5)], [(2002, 5)])})
    c = Composite(["adr"], {"adr": {"Q": 10, "m": 0}}, delay=1)
    assert c.decide(st) != []                                   # first tick: no older book yet, uses the current one
    st.books["ADR"] = ([[1980, 5]], [[2050, 5]])                # the ADR ask has moved away since
    assert c.decide(st) != []                                   # still trades off the stale (previous) book: ask 1995
    assert st.books["ADR"][1] == [[2050, 5]]                    # and the live books are put back afterwards
    st.books["ADR"] = ([[1980, 5]], [[2060, 5]])
    msgs = c.decide(st)                                         # reads the 2050 book now: no arbitrage open
    assert not [m for m in msgs if m["type"] == "add" and m["price"] == 1995]
