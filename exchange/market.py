"""Market simulator: hidden fair values plus the marketplace agents (SPEC 3.5).

Fair values: root symbols follow arithmetic random walks F_{t+1} = F_t + sigma * eps (the discrete
form of Avellaneda-Stoikov eq. 1, dS = sigma dW). Convertible symbols are derived exactly from the
conversion rule: F_ADR = F_CS, F_ETF = (3 F_BOND + 2 F_AAA + 3 F_BBB + 2 F_CCC) / 10.

Mispricing: makers in the illiquid symbols (ADR, ETF) quote around a perceived price P = F + d,
where d is AR(1) (a discrete Ornstein-Uhlenbeck process). That drift between the illiquid leg and
its fair value is what the arbitrage strategies trade.

Agents (all on the MARKET account; a Glosten-Milgrom style mix of uninformed and informed flow):
makers post around P, takers hit the touch at random, informed traders hit the touch only when it
is through the TRUE fair value by more than theta. Informed traders act in the same tick the fair
value moves, so they are faster than the bot by design.

Common random numbers (Decision D6): each component has its own RNG stream, spawned from
SeedSequence(seed), and every draw is made whether or not the action can happen. So the fair path
and the maker order stream of a seed are the same whatever the bot does, and ablations are paired.
"""
import hashlib
import math
from collections import deque

import numpy as np

from exchange.protocol import BUY, SELL

STREAMS = ("fair", "dislocation", "makers", "takers", "informed")   # SeedSequence spawn order


class Market:
    def __init__(self, mcfg, public, seed):
        self.rng = {name: np.random.Generator(np.random.PCG64(s))
                    for name, s in zip(STREAMS, np.random.SeedSequence(seed).spawn(len(STREAMS)))}
        self.symbols = list(public["symbols"])
        self.life = mcfg["maker_order_life"]

        self.roots = list(mcfg["fair"])
        self.F = np.array([mcfg["fair"][s]["f0"] for s in self.roots], dtype=float)
        self.sigma = np.array([mcfg["fair"][s]["sigma"] for s in self.roots], dtype=float)
        self.derived = public["conversions"]   # convertibles: fair value = basket value / unit

        self.dsyms = list(mcfg["dislocation"])
        phi = np.array([mcfg["dislocation"][s]["phi"] for s in self.dsyms], dtype=float)
        sd = np.array([mcfg["dislocation"][s]["sd"] for s in self.dsyms], dtype=float)
        self.keep = 1.0 - phi
        # Stationary AR(1) std is sd = sigma_d / sqrt(1 - (1-phi)^2); the config gives sd.
        self.sigma_d = sd * np.sqrt(1.0 - self.keep ** 2)
        # d_0 from the stationary law, so there is no burn-in period.
        self.d = sd * self.rng["dislocation"].standard_normal(len(self.dsyms))

        ag = mcfg["agents"]
        self.lam = np.array([ag[s]["lam"] for s in self.symbols], dtype=float)
        self.agents = [ag[s] for s in self.symbols]

        self.fair = {}        # symbol -> current fair value (the engine marks PnL with this dict)
        self.perceived = {}   # symbol -> P = F + d (= F for liquid symbols)
        self._set_fair()
        self.live = deque()   # (t_created, symbol, oid) of resting maker orders, oldest first
        self.maker_hash = hashlib.sha256()   # CRN test: the maker order stream must not depend on the bot

    def _set_fair(self):
        for s, f in zip(self.roots, self.F):
            self.fair[s] = float(f)
        for s, c in self.derived.items():
            # Summed in basket order; a test recomputes this formula and expects exact equality.
            self.fair[s] = sum(w * self.fair[leg] for leg, w in c["basket"].items()) / c["unit"]
        for s in self.symbols:
            self.perceived[s] = self.fair[s]
        for s, d in zip(self.dsyms, self.d):
            self.perceived[s] = self.fair[s] + float(d)

    def update_fair(self):
        self.F += self.sigma * self.rng["fair"].standard_normal(len(self.roots))
        self.d = self.keep * self.d + self.sigma_d * self.rng["dislocation"].standard_normal(len(self.dsyms))
        self._set_fair()

    def expire(self, t, eng):
        # A maker order placed at tick t0 is pulled at the start of tick t0 + life.
        while self.live and self.live[0][0] <= t - self.life:
            _, s, oid = self.live.popleft()
            eng.cancel_market(s, oid)   # no-op if it already traded

    def trade(self, t, eng):
        """One marketplace phase: symbols in config order; informed, then makers, then takers."""
        n_sym = len(self.symbols)
        # All draws for the tick up front and unconditional (CRN).
        n_make = self.rng["makers"].poisson(self.lam)
        u_make = self.rng["makers"].random((int(n_make.sum()), 3))   # side, half-spread, size
        u_take = self.rng["takers"].random((n_sym, 3))               # fire?, side, size
        u_inf = self.rng["informed"].random((n_sym, 2))              # fire?, size
        k = 0
        for i, s in enumerate(self.symbols):
            a, book, F = self.agents[i], eng.books[s], self.fair[s]
            if u_inf[i, 0] < a["iota"]:
                size = 1 + int(u_inf[i, 1] * a["take"])
                ask, bid = book.best(SELL), book.best(BUY)
                # Informed traders know the true F and pick off any quote stale by more than theta.
                if ask is not None and ask < F - a["theta"]:
                    eng.market_order(s, BUY, ask, size, ioc=True)
                elif bid is not None and bid > F + a["theta"]:
                    eng.market_order(s, SELL, bid, size, ioc=True)
            P = self.perceived[s]
            h_lo, h_hi = a["h"]
            for _ in range(n_make[i]):
                us, uh, uz = u_make[k]
                k += 1
                h = h_lo + int(uh * (h_hi - h_lo + 1))
                size = 1 + int(uz * a["size"])
                side = BUY if us < 0.5 else SELL
                # Round half up; max(1, .) only guards the theoretical case of a price near 0.
                px = max(1, math.floor((P - h if side == BUY else P + h) + 0.5))
                self.maker_hash.update(f"{t},{s},{side},{px},{size};".encode())
                o = eng.market_order(s, side, px, size, ioc=False)
                if o.remaining:
                    self.live.append((t, s, o.oid))
            if u_take[i, 0] < a["mu"]:
                side = BUY if u_take[i, 1] < 0.5 else SELL
                size = 1 + int(u_take[i, 2] * a["take"])
                # Uninformed demand: take only the best opposite level; the rest is cancelled (IOC).
                px = book.best(SELL if side == BUY else BUY)
                if px is not None:
                    eng.market_order(s, side, px, size, ioc=True)
