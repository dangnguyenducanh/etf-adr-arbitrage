"""Milestone-1 demo bot: connects, sends only `ready`, prints the best bid/ask of every symbol.

  python -m exchange.server --seed 1 --port 25000 --pace-ms 20
  python -m bot.dummy --port 25000
"""
import argparse
import asyncio

from bot.baselines import Idle
from bot.client import load_public, play


class Printer(Idle):
    def __init__(self, every):
        self.every = every

    def decide(self, state):
        if state.t >= 0 and state.t % self.every == 0:
            cells = []
            for s in state.symbols:
                bid, ask = state.touch(s)
                cells.append(f"{s} {bid if bid else '-'}/{ask if ask else '-'}")
            print(f"t={state.t:4d}  " + "  ".join(cells), flush=True)
        return []


def main():
    ap = argparse.ArgumentParser(description="Print the best bid/ask of every symbol each tick.")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=25000)
    ap.add_argument("--every", type=int, default=1, help="print every N ticks")
    ap.add_argument("--config", default="configs/default.yaml")
    a = ap.parse_args()
    state = asyncio.run(play(a.host, a.port, Printer(a.every), load_public(a.config)))
    print(f"session closed after tick {state.t}")


if __name__ == "__main__":
    main()
