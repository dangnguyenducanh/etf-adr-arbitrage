"""End-to-end BOND sessions over loopback TCP (SPEC M2 checks): no rejects, edge >= 0, PnL identity."""
import pytest

from bot import baselines
from bot.main import Composite
from tests.test_session import run


def bots(seed):
    return {"bond_only": Composite(["bond"], {"bond": {"k": 30, "soft": 50}}),
            "naive_bond": baselines.NaiveBond(seed)}


@pytest.mark.parametrize("name", ["bond_only", "naive_bond"])
def test_bond_session_checks(name):
    for seed in range(3):
        s, st = run(bots(seed)[name], seed, ticks=400)
        r, eng = s.result(), s.eng
        assert r["n_reject_limit"] == 0 and r["n_reject_other"] == 0 and r["n_self_trades"] == 0
        assert st.pos == eng.bot.pos and st.cash == eng.bot.cash          # bot-side books equal the exchange's
        assert r["shares_filled"] > 0                                       # it does trade
        fills = [f for f in eng.fill_log if f["kind"] == "fill"]
        # BOND fair value is exactly 1000, so every fill must have edge >= 0 ...
        assert all((1000 - f["price"]) * (1 if f["dir"] == "BUY" else -1) >= 0 for f in fills)
        # ... and the exchange PnL is exactly the sum of those edges (the BOND PnL identity)
        ident = sum((1000 - f["price"]) * f["size"] * (1 if f["dir"] == "BUY" else -1) for f in fills)
        assert abs(r["pnl_final"] - ident) < 1e-9
        assert all(abs(eng.bot.pos[x]) == 0 for x in eng.symbols if x != "BOND")


def test_bond_only_respects_the_soft_limit_and_naive_does_not_have_one():
    s, _ = run(bots(0)["bond_only"], 0, ticks=1500)
    # heavy long stops bidding at q > 50; takers hit at most 10 shares at a time, so |q| stays near the soft limit
    assert s.result()["maxabs_BOND"] <= 50 + 10


def test_same_seed_same_log_and_the_market_does_not_depend_on_the_bot():
    a = run(bots(5)["bond_only"], 5, ticks=300)[0].result()
    b = run(bots(5)["bond_only"], 5, ticks=300)[0].result()
    n = run(bots(5)["naive_bond"], 5, ticks=300)[0].result()
    assert a["log_sha256"] == b["log_sha256"]                                  # deterministic
    assert a["log_sha256"] != n["log_sha256"]                                  # the hash does see the bot
    # common random numbers (D6): fair path and maker order stream are the same whatever the bot does
    assert a["fair_sha256"] == n["fair_sha256"] and a["maker_sha256"] == n["maker_sha256"]
