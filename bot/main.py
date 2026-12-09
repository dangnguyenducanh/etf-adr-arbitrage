"""Compose strategies into one bot, and a CLI to play one session against a running exchange.

  python -m bot.main --port 25000 --strategies bond

The strategies run once per tick in a fixed order (bond, adr, etf). The risk layer sits around them:
stale orders are cancelled first, the message count is capped last. Strategies check limit room
themselves before building an order (bot/risk.py has the same rule the exchange uses).
"""
import argparse
import asyncio

from bot import baselines, bond, risk
from bot.client import load_public, play

STRATEGIES = {"bond": bond.Bond}      # step 3 adds adr and etf
ORDER = ["bond", "adr", "etf"]


class Composite:
    def __init__(self, names, params=None, max_age=None, max_msgs=50):
        params = params or {}
        self.name = "+".join(names)
        self.parts = [STRATEGIES[n](**params.get(n, {})) for n in ORDER if n in names]
        self.max_age, self.max_msgs = max_age, max_msgs

    def decide(self, state):
        msgs = risk.stale_cancels(state, self.max_age)
        for part in self.parts:
            msgs += part.decide(state)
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
    ap.add_argument("--strategies", default="bond", help="comma list from: bond")
    a = ap.parse_args()
    state = asyncio.run(play(a.host, a.port, Composite(a.strategies.split(",")), load_public()))
    print(f"session over at tick {state.t}; positions {state.pos}; cash {state.cash}")


if __name__ == "__main__":
    main()
