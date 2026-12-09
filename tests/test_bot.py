import ast
import pathlib

from bot.client import BotState, load_public

BOT_DIR = pathlib.Path("bot")


def imports(path):
    tree = ast.parse(path.read_text())
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            yield from (a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            yield n.module + "".join("." + a.name for a in n.names) if n.module == "exchange" else n.module


def test_bot_imports_only_exchange_protocol():
    for f in BOT_DIR.glob("*.py"):
        for name in imports(f):
            assert not name.startswith("exchange") or name.startswith("exchange.protocol"), (f, name)


def test_bot_only_gets_the_public_config():
    pub = load_public()
    assert set(pub) == {"ticks", "max_msgs_per_tick", "book_depth", "blowout_pnl", "symbols", "conversions"}
    assert "market" not in pub


def test_state_room_matches_the_exchange_rule():
    st = BotState(load_public())
    st.pos["CS"] = 4
    st.add("CS", "BUY", 1990, 3, "t", "make")
    st.add("CS", "SELL", 2010, 2, "t", "make")
    assert st.room("CS", "BUY") == 10 - 4 - 3
    assert st.room("CS", "SELL") == 10 + 4 - 2


def test_state_applies_fills_converts_and_rejects():
    st = BotState(load_public())
    a = st.add("BOND", "BUY", 999, 5, "t", "make")
    st.apply({"type": "ack", "order_id": a["order_id"]})
    st.apply({"type": "fill", "order_id": a["order_id"], "symbol": "BOND", "dir": "BUY", "price": 999, "size": 2})
    assert st.pos["BOND"] == 2 and st.cash == -1998 and st.open[a["order_id"]]["remaining"] == 3
    st.apply({"type": "out", "order_id": a["order_id"]})
    assert not st.open
    c = st.convert("ETF", "BUY", 10, "t")
    st.apply({"type": "ack", "order_id": c["order_id"]})
    assert st.pos["ETF"] == 10 and st.pos["BOND"] == 2 - 3 and st.cash == -1998 - 100
    r = st.add("AAA", "BUY", 1, 1, "t", "make")
    st.apply({"type": "reject", "order_id": r["order_id"], "error": "BAD"})
    assert not st.open and st.rejects == [(r["order_id"], "BAD")]
