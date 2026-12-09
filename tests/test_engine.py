import yaml

from exchange.engine import Engine
from exchange.protocol import BUY, SELL

PUBLIC = yaml.safe_load(open("configs/default.yaml"))["public"]


def make():
    e = Engine(PUBLIC)
    e.is_open = True
    e.fair = {"BOND": 1000.0, "CS": 2000.0, "ADR": 2000.0, "AAA": 4000.0, "BBB": 3000.0, "CCC": 2500.0, "ETF": 2500.0}
    return e


def send(e, **m):
    e.out.clear()
    e.handle(m)
    return list(e.out)


def add(e, oid, sym, d, px, n):
    return send(e, type="add", order_id=oid, symbol=sym, dir=d, price=px, size=n)


def rejected(msgs):
    return [m["error"] for m in msgs if m["type"] == "reject"]


def test_limit_rule_counts_open_orders_buy_side():
    e = make()
    assert add(e, 1, "CS", BUY, 1990, 6)[0]["type"] == "ack"      # q 0 + open 0 + 6 <= 10
    assert rejected(add(e, 2, "CS", BUY, 1990, 5)) == ["LIMIT:POSITION"]   # 0 + 6 + 5 = 11 > 10
    assert add(e, 3, "CS", BUY, 1990, 4)[0]["type"] == "ack"      # exactly 10 is allowed
    assert rejected(add(e, 4, "CS", BUY, 1990, 1)) == ["LIMIT:POSITION"]


def test_limit_rule_counts_open_orders_sell_side():
    e = make()
    assert add(e, 1, "CS", SELL, 2010, 7)[0]["type"] == "ack"
    assert rejected(add(e, 2, "CS", SELL, 2010, 4)) == ["LIMIT:POSITION"]   # 0 - 7 - 4 = -11 < -10
    assert add(e, 3, "CS", SELL, 2010, 3)[0]["type"] == "ack"


def test_limit_rule_uses_position_and_other_side_does_not_count():
    e = make()
    e.market_order("CS", SELL, 2000, 8, ioc=False)
    add(e, 1, "CS", BUY, 2000, 8)                    # fills: q = +8
    assert e.bot.pos["CS"] == 8
    assert rejected(add(e, 2, "CS", BUY, 1990, 3)) == ["LIMIT:POSITION"]   # 8 + 3 > 10
    assert add(e, 3, "CS", BUY, 1990, 2)[0]["type"] == "ack"
    # A resting buy does not stop a sell: a sell from +8 may go down to -10 in total.
    assert add(e, 4, "CS", SELL, 2100, 10)[0]["type"] == "ack"
    assert rejected(add(e, 5, "CS", SELL, 2100, 9)) == ["LIMIT:POSITION"]  # 8 - 10 - 9 < -10


def test_rejected_order_does_not_count_and_invariant_holds_after_fills():
    e = make()
    add(e, 1, "ADR", BUY, 2000, 10)
    assert rejected(add(e, 2, "ADR", BUY, 2000, 1)) == ["LIMIT:POSITION"]
    e.market_order("ADR", SELL, 2000, 10, ioc=True)    # the resting 10 fills
    assert e.bot.pos["ADR"] == 10 and e.bot.open[BUY]["ADR"] == 0
    assert rejected(add(e, 3, "ADR", BUY, 2000, 1)) == ["LIMIT:POSITION"]


def test_bad_inputs():
    e = make()
    assert rejected(add(e, 1, "NOPE", BUY, 10, 1)) == ["UNKNOWN_SYMBOL"]
    assert rejected(add(e, 2, "BOND", BUY, 0, 1)) == ["BAD_PRICE"]
    assert rejected(add(e, 3, "BOND", BUY, 10.5, 1)) == ["BAD_PRICE"]
    assert rejected(add(e, 4, "BOND", BUY, 10, 0)) == ["BAD_SIZE"]
    assert rejected(add(e, 5, "BOND", BUY, 10, 1_000_000)) == ["BAD_SIZE"]
    assert rejected(add(e, 6, "BOND", BUY, True, 1)) == ["BAD_PRICE"]
    assert rejected(add(e, 7, "BOND", "UP", 10, 1)) == ["BAD_DIR"]


def test_duplicate_order_id_even_after_the_order_died():
    e = make()
    assert add(e, 1, "BOND", BUY, 990, 1)[0]["type"] == "ack"
    assert rejected(add(e, 1, "BOND", BUY, 990, 1)) == ["DUPLICATE_ORDER_ID"]
    send(e, type="cancel", order_id=1)
    assert rejected(add(e, 1, "BOND", BUY, 990, 1)) == ["DUPLICATE_ORDER_ID"]


def test_market_closed():
    e = make()
    e.is_open = False
    assert rejected(add(e, 1, "BOND", BUY, 990, 1)) == ["MARKET_CLOSED"]
    assert send(e, type="cancel", order_id=1) == [{"type": "out", "order_id": 1}]   # cancels always answer


def test_rate_limit():
    e = make()
    for i in range(50):
        assert add(e, i + 1, "BOND", BUY, 900 - i % 5, 1)[0]["type"] == "ack"
    assert rejected(add(e, 999, "BOND", BUY, 900, 1)) == ["RATE_LIMIT"]
    e.msgs_this_tick = 0                               # the session resets this every tick
    assert add(e, 1000, "BOND", BUY, 900, 1)[0]["type"] == "ack"


def test_cancel_unknown_id_gives_out():
    e = make()
    assert send(e, type="cancel", order_id=42) == [{"type": "out", "order_id": 42}]


def test_out_after_full_fill_and_double_out_when_cancel_races_fill():
    e = make()
    add(e, 1, "BOND", SELL, 1001, 5)
    e.out.clear()
    e.market_order("BOND", BUY, 1001, 5, ioc=True)
    kinds = [(m["type"], m["order_id"]) for m in e.out]
    assert kinds == [("fill", 1), ("out", 1)]          # the fill, then `out` because it is complete
    # The bot's cancel was already in flight: a second `out` for the same id is legal (SPEC 3.2).
    assert send(e, type="cancel", order_id=1) == [{"type": "out", "order_id": 1}]


def test_partial_fill_then_cancel_releases_open_size():
    e = make()
    add(e, 1, "BOND", SELL, 1001, 5)
    e.market_order("BOND", BUY, 1001, 2, ioc=True)
    assert e.bot.open[SELL]["BOND"] == 3 and e.bot.pos["BOND"] == -2
    send(e, type="cancel", order_id=1)
    assert e.bot.open[SELL]["BOND"] == 0 and e.books["BOND"].best(SELL) is None


def test_incoming_order_fills_at_resting_price_and_acks_first():
    e = make()
    e.market_order("BOND", SELL, 1000, 3, ioc=False)
    msgs = add(e, 1, "BOND", BUY, 1005, 5)
    assert [m["type"] for m in msgs] == ["ack", "fill"]
    assert msgs[1]["price"] == 1000 and msgs[1]["size"] == 3
    assert e.bot.pos["BOND"] == 3 and e.bot.cash == -3000 and e.bot.open[BUY]["BOND"] == 2


def test_adr_convert_positions_fee_and_both_directions():
    e = make()
    assert send(e, type="convert", order_id=1, symbol="ADR", dir=BUY, size=4)[0]["type"] == "ack"
    assert (e.bot.pos["ADR"], e.bot.pos["CS"], e.bot.cash) == (4, -4, -10)
    assert send(e, type="convert", order_id=2, symbol="ADR", dir=SELL, size=4)[0]["type"] == "ack"
    assert (e.bot.pos["ADR"], e.bot.pos["CS"], e.bot.cash) == (0, 0, -20)   # the fee is paid both ways
    assert e.fees == 20 and e.stats["n_converts"] == 2


def test_etf_convert_basket_fee_and_size_rule():
    e = make()
    assert rejected(send(e, type="convert", order_id=1, symbol="ETF", dir=BUY, size=15)) == ["BAD_CONVERT_SIZE"]
    assert rejected(send(e, type="convert", order_id=2, symbol="ETF", dir=BUY, size=0)) == ["BAD_CONVERT_SIZE"]
    assert send(e, type="convert", order_id=3, symbol="ETF", dir=BUY, size=20)[0]["type"] == "ack"
    p = e.bot.pos
    assert (p["ETF"], p["BOND"], p["AAA"], p["BBB"], p["CCC"]) == (20, -6, -4, -6, -4)
    assert e.bot.cash == -100
    send(e, type="convert", order_id=4, symbol="ETF", dir=SELL, size=20)
    assert all(v == 0 for v in e.bot.pos.values()) and e.bot.cash == -200


def test_convert_rejected_when_any_leg_would_pass_its_limit():
    e = make()
    # ADR BUY 11 would need CS -11 (limit 10) and ADR +11 (limit 10)
    assert rejected(send(e, type="convert", order_id=1, symbol="ADR", dir=BUY, size=11)) == ["LIMIT:POSITION"]
    # 100 ETF would need BOND -30 (fine) but ETF +100 is at the limit, and AAA -20 fine: this one fits.
    assert send(e, type="convert", order_id=2, symbol="ETF", dir=BUY, size=100)[0]["type"] == "ack"
    # Now ETF is at +100: another BUY 10 breaks the ETF limit.
    assert rejected(send(e, type="convert", order_id=3, symbol="ETF", dir=BUY, size=10)) == ["LIMIT:POSITION"]
    assert e.stats["n_converts"] == 1                  # a rejected convert never partly succeeds
    assert e.bot.pos["ETF"] == 100 and e.bot.pos["BOND"] == -30


def test_convert_counts_resting_orders_decision_d9():
    e = make()
    add(e, 1, "ADR", BUY, 1900, 8)                     # resting buy 8 ADR
    # ADR +4 would make q = 4, plus resting 8 = 12 > 10, so it is rejected although |q| is small.
    assert rejected(send(e, type="convert", order_id=2, symbol="ADR", dir=BUY, size=4)) == ["LIMIT:POSITION"]
    assert send(e, type="convert", order_id=3, symbol="ADR", dir=BUY, size=2)[0]["type"] == "ack"


def test_not_convertible_symbol():
    e = make()
    assert rejected(send(e, type="convert", order_id=1, symbol="BOND", dir=BUY, size=1)) == ["NOT_CONVERTIBLE"]


def test_conservation_cash_shares_and_fees():
    e = make()
    e.market_order("BOND", SELL, 1001, 10, ioc=False)
    e.market_order("CS", BUY, 1999, 6, ioc=False)
    add(e, 1, "BOND", BUY, 1002, 7)
    add(e, 2, "CS", SELL, 1990, 5)
    add(e, 3, "AAA", BUY, 100, 3)
    send(e, type="convert", order_id=4, symbol="ETF", dir=SELL, size=10)
    e.market_order("BOND", BUY, 1100, 50, ioc=True)
    # Every trade nets to zero between buyer and seller; fees are the only cash that leaves the accounts.
    assert e.bot.cash + e.market.cash + e.fees == 0
    for s in e.symbols:
        assert e.bot.pos[s] + e.market.pos[s] == e.created[s]    # only conversions create or destroy shares
    assert e.created["ETF"] == -10 and e.created["BOND"] == 3


def test_pnl_formula_and_blowout():
    e = make()
    e.market_order("AAA", SELL, 3990, 10, ioc=False)
    add(e, 1, "AAA", BUY, 3990, 10)
    assert e.pnl() == -39900 + 10 * 4000.0
    e.fair["AAA"] = 0.0
    e.blowout()
    assert e.pnl() == -39900 and e.bot.pos["AAA"] == 0 and not e.is_open
    assert e.bot.cash + e.market.cash + e.fees == 0


def test_self_trade_is_allowed_and_counted():
    e = make()
    add(e, 1, "BOND", SELL, 1000, 2)
    add(e, 2, "BOND", BUY, 1000, 2)
    assert e.stats["n_self_trades"] == 1 and e.bot.pos["BOND"] == 0 and e.bot.cash == 0
    assert e.bot.open[BUY]["BOND"] == 0 and e.bot.open[SELL]["BOND"] == 0
