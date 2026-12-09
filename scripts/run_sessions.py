"""Run a named config over a range of seeds: exchange and bot in one process over loopback TCP.

  python scripts/run_sessions.py --config random_taker --seeds 0:50 --workers 2

Writes results/sessions/<run>.csv (one row per session, committed) and
data/runs/<run>/{ticks,fills}.parquet (gitignored). <run> = <config>_<dev|test>: seeds below 1000
are dev seeds (tuning), 1000 and up are test seeds (reported tables), SPEC D5. Seeds are never mixed.
"""
import os
import sys

# Reproducibility (SPEC 3.4): hash randomisation must not change anything, and numpy must not spawn
# threads on a shared host. PYTHONHASHSEED only works if set before the interpreter starts, so the
# script re-executes itself once. Only when run as a script: importing it (tests) changes nothing.
if __name__ == "__main__":
    if os.environ.get("PYTHONHASHSEED") != "0":
        os.environ["PYTHONHASHSEED"] = "0"
        os.execv(sys.executable, [sys.executable] + sys.argv)
    for _v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ.setdefault(_v, "2")
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import argparse
import asyncio
import copy
import time
from multiprocessing import Pool

import pandas as pd
import yaml

from bot.client import play
from bot.main import make
from exchange.protocol import BUY, convert_delta
from exchange.server import Session, load_config, start

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def deep_update(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_update(base[k], v)
        else:
            base[k] = v
    return base


def build_cfg(exp, ticks=None):
    cfg = load_config(os.path.join(ROOT, "configs", "default.yaml"))
    deep_update(cfg["public"], exp.get("public", {}))
    deep_update(cfg["market"], exp.get("market", {}))
    if ticks:
        cfg["public"]["ticks"] = ticks
    return cfg


async def run_async(cfg, seed, strategy, pace_ms=0):
    session = Session(cfg, seed)
    server, port, done = await start(session, "127.0.0.1", 0, pace_ms)
    bot = asyncio.create_task(play("127.0.0.1", port, strategy, cfg["public"]))
    await done            # raises if the exchange hit a bug
    state = await bot
    server.close()
    await server.wait_closed()
    return session, state


STRATS = ("bond", "adr", "etf")      # strategies that get their own column; anything else is "other"


def attribution(fills, conversions, fair):
    """Per-strategy sub-ledgers (SPEC 3.7): PnL_k = cash_k + sum_s q_{k,s,T} * F_{s,T}.

    `fills` are the runner's rows (kind fill or convert, tagged with the strategy that sent the order).
    A fill moves one symbol's position and cash; a convert moves every leg of the basket (credited to
    the strategy that asked for it, which is how the ETF strategy ends up holding the BOND leg until
    the BOND market maker sells it) and pays the fee. Summed over strategies this is exactly the
    exchange's PnL, so the runner asserts it.
    """
    cash, pos = {}, {}
    for f in fills:
        k = f["strategy"] if f["strategy"] in STRATS else "other"
        p = pos.setdefault(k, {})
        cash.setdefault(k, 0)
        if f["kind"] == "fill":
            sign = 1 if f["dir"] == BUY else -1
            p[f["symbol"]] = p.get(f["symbol"], 0) + sign * f["size"]
            cash[k] -= sign * f["price"] * f["size"]
        else:
            for s, dq in convert_delta(conversions[f["symbol"]], f["symbol"], f["dir"], f["size"]).items():
                p[s] = p.get(s, 0) + dq
            cash[k] -= f["fee"]
    return {k: cash[k] + sum(q * fair[s] for s, q in pos[k].items()) for k in cash}


def run_one(args):
    """One session. Returns (summary row, tick rows, fill rows); picklable for Pool."""
    name, exp, seed, ticks = args
    cfg = build_cfg(exp, ticks)
    strategy = make(exp, seed)
    t0 = time.perf_counter()
    session, state = asyncio.run(run_async(cfg, seed, strategy))
    runtime = time.perf_counter() - t0
    eng = session.eng
    if not session.blown_out:
        # The bot's own books must agree with the exchange's: a cheap end-to-end accounting check.
        assert state.pos == eng.bot.pos and state.cash == eng.bot.cash, (name, seed, state.pos, eng.bot.pos)
    row = dict(seed=seed, config=name)
    row.update(session.result())
    row.update(runtime_s=round(runtime, 3), load1=os.getloadavg()[0])
    ticks_rows = [dict(seed=seed, **r) for r in session.tick_rows]
    fills = []
    for f in eng.fill_log:
        strat, purpose = state.tags.get(f["order_id"], ("", ""))
        fills.append(dict(seed=seed, strategy=strat, purpose=purpose, **state.notes.get(f["order_id"], {}), **f))
    # strategy attribution; undefined after a blow-out (the exchange flattened the book at fair value)
    pnl_k = {} if session.blown_out else attribution(fills, eng.conversions, session.mkt.fair)
    for k in (*STRATS, "other"):
        row[f"pnl_{k}"] = pnl_k.get(k, 0.0) if not session.blown_out else float("nan")
        got = sum(f["size"] for f in fills if f["kind"] == "fill" and (f["strategy"] if f["strategy"] in STRATS else "other") == k)
        sent = sum(v for n, v in state.sent.items() if (n if n in STRATS else "other") == k)
        row[f"shares_sent_{k}"], row[f"shares_filled_{k}"] = sent, got
        row[f"fill_rate_{k}"] = got / sent if sent else float("nan")
    if not session.blown_out:
        assert abs(sum(pnl_k.values()) - row["pnl_final"]) < 1e-6, (name, seed, pnl_k, row["pnl_final"])
    return row, ticks_rows, fills


def parse_seeds(text):
    a, _, b = text.partition(":")
    return list(range(int(a), int(b))) if b else [int(a)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, help="name in configs/experiments.yaml")
    ap.add_argument("--seeds", required=True, help="a:b (b excluded), e.g. 0:50 or 1000:1100")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--ticks", type=int, help="override session length (tests, timing)")
    ap.add_argument("--name", help="run name; default <config>_<dev|test>")
    a = ap.parse_args()

    with open(os.path.join(ROOT, "configs", "experiments.yaml")) as f:
        exp = yaml.safe_load(f)[a.config]
    seeds = parse_seeds(a.seeds)
    kinds = {"dev" if s < 1000 else "test" for s in seeds}
    if len(kinds) != 1:
        sys.exit("seeds mix dev (<1000) and test (>=1000); run them separately")
    run = a.name or f"{a.config}_{kinds.pop()}"

    jobs = [(a.config, exp, s, a.ticks) for s in seeds]
    t0 = time.perf_counter()
    with Pool(a.workers) as pool:
        out = pool.map(run_one, jobs, chunksize=1)
    rows = [o[0] for o in out]
    os.makedirs(os.path.join(ROOT, "results", "sessions"), exist_ok=True)
    pd.DataFrame(rows).to_csv(os.path.join(ROOT, "results", "sessions", f"{run}.csv"), index=False)
    d = os.path.join(ROOT, "data", "runs", run)
    os.makedirs(d, exist_ok=True)
    pd.DataFrame([r for o in out for r in o[1]]).to_parquet(os.path.join(d, "ticks.parquet"), index=False)
    pd.DataFrame([r for o in out for r in o[2]]).to_parquet(os.path.join(d, "fills.parquet"), index=False)
    pnl = pd.Series([r["pnl_final"] for r in rows])
    print(f"{run}: {len(rows)} sessions in {time.perf_counter() - t0:.1f}s, "
          f"mean PnL {pnl.mean():.2f}, min {pnl.min():.2f}, max {pnl.max():.2f}, "
          f"limit rejects {sum(r['n_reject_limit'] for r in rows)}, blow-outs {sum(r['blown_out'] for r in rows)}")


if __name__ == "__main__":
    main()
