"""Compose strategies into one bot, and a CLI to play one session against a running exchange.

  python -m bot.main --port 25000 --strategies bond
  python -m bot.main --port 25000 --config full        # the tuned parameters of configs/experiments.yaml

The strategies run once per tick in a fixed order (bond, adr, etf). The risk layer sits around them:
stale orders are cancelled first, the message count is capped last. Strategies check limit room
themselves before building an order (bot/risk.py has the same rule the exchange uses).
"""
import argparse
import asyncio

from bot import adr, baselines, bond, etf, risk
from bot.client import load_public, play

STRATEGIES = {"bond": bond.Bond, "adr": adr.Adr, "etf": etf.Etf}
ORDER = ["bond", "adr", "etf"]


class Composite:
    def __init__(self, names, params=None, max_age=None, max_msgs=50, legging_after=2, legging_tol=None, delay=0):
        params = params or {}
        self.name = "+".join(names)
        self.parts = [STRATEGIES[n](**params.get(n, {})) for n in ORDER if n in names]
        self.max_age, self.max_msgs = max_age, max_msgs
        self.legging = risk.Legging(legging_after, legging_tol)
        # delay = ticks of book latency (robustness runs only): strategies read the books as they were
        # `delay` ticks ago, while positions and our own orders stay current. 0 = the default lock-step bot.
        self.delay, self.history = delay, []

    def decide(self, state):
        now = state.books
        if self.delay:
            self.history.append(dict(now))     # shallow copy: `apply` replaces books, never mutates them
            state.books = self.history[max(0, len(self.history) - 1 - self.delay)]
        msgs = risk.stale_cancels(state, self.max_age)
        for part in self.parts:
            msgs += part.decide(state)
        # stray exposure backstop; skips legs a strategy already traded this tick
        msgs += self.legging.decide(state, {m["symbol"] for m in msgs if m["type"] == "add"})
        state.books = now
        # Cancels first. The exchange handles messages in order, so a re-quoted bid that moved above our old
        # ask would otherwise be added while that ask still rests, and trade with it (D36). Stable sort: the
        # order of everything else is unchanged, and an add never matched anything that a cancel removes.
        msgs.sort(key=lambda m: m["type"] != "cancel")
        return risk.cap_messages(state, msgs, self.max_msgs)


def make(exp, seed):
    """Build the bot named by an entry of configs/experiments.yaml."""
    if exp["bot"] == "strategies":
        return Composite(exp["strategies"], exp.get("params"), **exp.get("risk", {}))
    return baselines.make(exp["bot"], seed, exp.get("params"))


def main():
    ap = argparse.ArgumentParser(description="Play one session as the trading bot.")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=25000)
    ap.add_argument("--strategies", default="bond", help="comma list from: bond, adr, etf (default parameters)")
    ap.add_argument("--config", help="name in configs/experiments.yaml (tuned parameters); overrides --strategies")
    ap.add_argument("--seed", type=int, default=0, help="the bot's own seed (only the random baselines use it)")
    a = ap.parse_args()
    if a.config:
        import yaml
        with open("configs/experiments.yaml") as f:
            bot = make(yaml.safe_load(f)[a.config], a.seed)
    else:
        bot = Composite(a.strategies.split(","))
    state = asyncio.run(play(a.host, a.port, bot, load_public()))
    print(f"session over at tick {state.t}; positions {state.pos}; cash {state.cash}")


if __name__ == "__main__":
    main()
