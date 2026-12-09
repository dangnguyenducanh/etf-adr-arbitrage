"""End-to-end sessions over real loopback TCP: exchange + bot in one process."""
import asyncio
import json
import os
import subprocess
import sys

import numpy as np
import pytest

from bot import baselines
from scripts.run_sessions import build_cfg, run_async

TICKS = 300


def run(bot, seed, ticks=TICKS, tap=None):
    cfg = build_cfg({}, ticks)

    async def go():
        from exchange.server import Session, start
        from bot.client import play
        session = Session(cfg, seed, tap=tap)
        server, port, done = await start(session)
        task = asyncio.create_task(play("127.0.0.1", port, bot, cfg["public"]))
        await done
        state = await task
        server.close()
        return session, state
    return asyncio.run(go())


def test_idle_pnl_is_exactly_zero_on_ten_seeds():
    for seed in range(10):
        s, st = run(baselines.Idle(), seed)
        assert s.eng.pnl() == 0 and s.eng.bot.cash == 0 and s.result()["n_orders"] == 0
        assert s.t == TICKS and st.t == TICKS - 1 and st.closed


def test_random_taker_loses_money_and_bot_books_match_the_exchange():
    pnls = []
    for seed in range(12):
        s, st = run(baselines.RandomTaker(seed), seed)
        r = s.result()
        pnls.append(r["pnl_final"])
        assert st.pos == s.eng.bot.pos and st.cash == s.eng.bot.cash       # bot view == exchange view
        assert r["n_reject_limit"] == 0 and r["n_reject_other"] == 0       # the bot is limit-aware
        assert r["max_inv_pct"] <= 100.0
        assert r["shares_filled"] == r["shares_sent"]                       # crossing orders always fill
    assert np.mean(pnls) < 0 and max(pnls) < 0


def test_limits_hold_at_every_tick_even_for_an_aggressive_bot():
    class Greedy:
        """Ignores its own room check, so the exchange's rule is what keeps |q| <= L."""
        def decide(self, state):
            out = []
            for s in state.symbols:
                bid, ask = state.touch(s)
                if ask:
                    out.append(state.add(s, "BUY", ask, 7, "greedy", "take"))
                if bid:
                    out.append(state.add(s, "SELL", bid, 3, "greedy", "take"))
            return out
    s, st = run(Greedy(), 2)
    lim = s.eng.limits
    assert all(s.maxabs[x] <= lim[x] for x in lim)
    assert s.result()["n_reject_limit"] > 0                                 # it did try to break them
    assert st.pos == s.eng.bot.pos


def test_determinism_same_log_hash_in_process_and_across_hash_seeds():
    h1 = run(baselines.RandomTaker(7), 7)[0].result()["log_sha256"]
    h2 = run(baselines.RandomTaker(7), 7)[0].result()["log_sha256"]
    assert h1 == h2
    code = ("import sys; sys.path.insert(0,'.'); from tests.test_session import run; from bot import baselines;"
            "print(run(baselines.RandomTaker(7), 7)[0].result()['log_sha256'])")
    for hs in ("0", "12345"):    # Python's string hashing must not matter
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                             env={**os.environ, "PYTHONHASHSEED": hs}).stdout.strip()
        assert out == h1
    assert run(baselines.RandomTaker(8), 7)[0].result()["log_sha256"] != h1   # the hash does see the bot


def test_crn_fair_path_and_maker_stream_do_not_depend_on_the_bot():
    a = run(baselines.Idle(), 11)[0].result()
    b = run(baselines.RandomTaker(11), 11)[0].result()
    assert a["fair_sha256"] == b["fair_sha256"] and a["maker_sha256"] == b["maker_sha256"]
    assert a["log_sha256"] != b["log_sha256"]
    c = run(baselines.Idle(), 12)[0].result()
    assert c["fair_sha256"] != a["fair_sha256"]


def test_no_message_to_the_bot_carries_fair_value_or_seed():
    tap = []
    run(baselines.RandomTaker(3), 3, tap=tap)
    allowed = {"hello", "open", "close", "error", "book", "trade", "ack", "reject", "fill", "out", "tick"}
    n = 0
    for chunk in tap:
        for line in chunk.splitlines():
            m = json.loads(line)
            n += 1
            assert m["type"] in allowed
            assert "fair" not in line.decode().lower() and "seed" not in line.decode().lower()
    assert n > 1000


def test_book_depth_is_capped_and_sorted():
    tap = []
    run(baselines.Idle(), 1, tap=tap)
    for chunk in tap:
        for line in chunk.splitlines():
            m = json.loads(line)
            if m["type"] == "book":
                assert len(m["buy"]) <= 15 and len(m["sell"]) <= 15
                bp, ap = [p for p, _ in m["buy"]], [p for p, _ in m["sell"]]
                assert bp == sorted(bp, reverse=True) and ap == sorted(ap)


def test_books_are_two_sided_on_at_least_95_percent_of_ticks():
    worst = {}
    for seed in range(10):
        r = run(baselines.Idle(), seed, ticks=2000)[0].result()
        for k, v in r.items():
            if k.startswith("onesided_pct_"):
                worst[k] = max(worst.get(k, 0), v)
    assert all(v < 5.0 for v in worst.values()), worst


def test_blowout_flattens_and_closes_the_session():
    class Bleeder:
        """Buys the ask in size every tick, then dumps at the bid: a steady loser."""
        def decide(self, state):
            out = []
            for s in ("AAA", "BBB", "CCC", "BOND"):
                bid, ask = state.touch(s)
                if ask and state.room(s, "BUY") >= 20:
                    out.append(state.add(s, "BUY", ask, 20, "x", "take"))
                if bid and state.room(s, "SELL") >= 20:
                    out.append(state.add(s, "SELL", bid, 20, "x", "take"))
            return out
    cfg = build_cfg({"public": {"blowout_pnl": -300}}, 2000)

    async def go():
        from exchange.server import Session, start
        from bot.client import play
        session = Session(cfg, 4)
        server, port, done = await start(session)
        task = asyncio.create_task(play("127.0.0.1", port, Bleeder(), cfg["public"]))
        await done
        await task
        server.close()
        return session
    s = asyncio.run(go())
    r = s.result()
    assert r["blown_out"] and r["ticks"] < 2000
    assert all(s.eng.bot.pos[x] == 0 for x in s.symbols) and not s.eng.is_open
    assert s.eng.bot.cash + s.eng.market.cash + s.eng.fees == pytest.approx(0, abs=1e-6)
