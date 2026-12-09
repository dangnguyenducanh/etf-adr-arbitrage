"""ADR pairing (SPEC 3.6, handout "Step 2"): the liquid common stock CS prices its illiquid ADR.

1 ADR converts into 1 CS (fee 10 per conversion, any size), so the two have one fair value. The ADR
book drifts away from CS because its quotes are stale or noisy. We do not guess which of the two is
right. We trade both at once and lock in the gap:
  cheap ADR  (ask_ADR << bid_CS): buy ADR at the ask, sell CS at the bid in the same tick.
  rich ADR   (bid_ADR >> ask_CS): sell ADR at the bid, buy CS at the ask.
Edge per share = (price we get) - (price we pay) - c, with c = fee / Q the conversion fee spread over
the Q shares one conversion recycles. A pair is hedged: +n ADR and -n CS are worth 0 at any fair
value, so the gap is earned at once and there is no price risk (Decision D8: we convert only to free
the +-10 position limit for the next trade, never to cash anything in).

Why both legs fill: the exchange handles our messages before the marketplace moves in a tick, so
the book we read is exactly the book our orders meet. A take of at most the displayed size fills in
full. If a leg ever does not fill, bot/risk.py (`Legging`) flattens the stray exposure.

Optional passive quoting (`make`, off by default; D14): quote the ADR around the CS-implied fair
value, skewed by inventory (A-S eq. 29), and hedge each fill in CS next tick.
"""
import math

from bot import legs, risk
from exchange.protocol import BUY, SELL

NAME = "adr"


class Adr:
    name = NAME

    def __init__(self, Q=10, m=0.0, make=False, gamma=0.0, k=5, hedge_above=0, h_extra=1.0, convert=True):
        # convert=False is the `full_no_convert` ablation: a hedged pair then sits at the limit and blocks new trades
        self.Q, self.m, self.do_convert = Q, m, convert
        self.make, self.gamma, self.k, self.hedge_above, self.h_extra = make, gamma, k, hedge_above, h_extra
        self.var = risk.EwmaVar(100.0)     # EWMA of squared CS mid changes (sigma^2 for the skew)
        self.group = 0

    # ---- helpers ---------------------------------------------------------------------------
    def c(self, state):
        """Conversion fee per share: fee / Q. This is the cost the arbitrage must beat."""
        return state.conv["ADR"]["fee"] / self.Q

    def take(self, state):
        bids_a, asks_a = state.book_ex_self("ADR")
        bids_c, asks_c = state.book_ex_self("CS")
        c = self.c(state)
        # (ADR side, CS side, levels we buy from, levels we sell into)
        for a_side, buys, sells in ((BUY, asks_a, bids_c), (SELL, asks_c, bids_a)):
            c_side = SELL if a_side == BUY else BUY
            cap = min(state.room("ADR", a_side), state.room("CS", c_side))
            n, edges = legs.pair_walk(buys, sells, c, self.m, cap)
            if n == 0:
                continue
            adr_levels, cs_levels = (buys, sells) if a_side == BUY else (sells, buys)
            px_a, px_c = legs.worst_price(adr_levels, n), legs.worst_price(cs_levels, n)
            self.group += 1
            note = dict(group=self.group, pred_best=edges[0], pred_avg=sum(edges) / n)
            # cancels first, so our own quotes are not in the way of the takes (see legs.cancel_crossed)
            out = legs.cancel_crossed(state, NAME, "ADR", a_side, px_a)
            out.append(state.add("ADR", a_side, px_a, n, NAME, "take", note))
            out.append(state.add("CS", c_side, px_c, n, NAME, "take", note))
            return out
        return []

    def convert(self, state):
        """Recycle limits: ADR long and CS short (or the mirror) by at least Q each -> convert it all."""
        qa, qc = state.pos["ADR"], state.pos["CS"]
        for side, k in ((SELL, min(qa, -qc)), (BUY, min(-qa, qc))):
            if k >= self.Q and risk.can_convert(state, "ADR", side, k):
                return [state.convert("ADR", side, k, NAME)]
        return []

    # ---- passive quoting (optional) ----------------------------------------------------------
    def hedge(self, state):
        """Net exposure e = q_ADR + q_CS to the CS price. Past `hedge_above`, trade -e in CS at the touch."""
        e = state.pos["ADR"] + state.pos["CS"]
        if abs(e) <= self.hedge_above:
            return []
        side = SELL if e > 0 else BUY
        bids, asks = state.book_ex_self("CS")
        levels = bids if side == SELL else asks
        n = min(abs(e), state.room("CS", side), sum(s for _, s in levels))
        if n <= 0:
            return []
        return [state.add("CS", side, legs.worst_price(levels, n), n, NAME, "hedge")]

    def quotes(self, state):
        bids_c, asks_c = state.book_ex_self("CS")
        fair = legs.mid(state, "CS")
        sigma2 = self.var.var
        if fair is None or not (bids_c and asks_c):
            return []
        e = state.pos["ADR"] + state.pos["CS"]
        left = (state.T or 0) - state.t - 1
        r = risk.reservation_price(fair, e, self.gamma, sigma2, left)
        # Half-width: the fee spread, half the CS spread we pay to hedge, and a margin. A fill is
        # then hedged in CS for about `h_extra` per share after the conversion fee.
        h = self.c(state) + (asks_c[0][0] - bids_c[0][0]) / 2 + self.h_extra
        bids_a, asks_a = state.book_ex_self("ADR")
        bid, ask = math.floor(r - h), math.ceil(r + h)
        if asks_a:
            bid = min(bid, asks_a[0][0] - 1)      # never cross the book: a quote must rest
        if bids_a:
            ask = max(ask, bids_a[0][0] + 1)
        return legs.requote(state, NAME, "ADR", BUY, bid, self.k) + legs.requote(state, NAME, "ADR", SELL, ask, self.k)

    def decide(self, state):
        self.var.update(legs.mid(state, "CS"))
        if self.make:
            hedge = self.hedge(state)
            if hedge:
                return hedge
        return self.take(state) or (self.do_convert and self.convert(state)) or (self.quotes(state) if self.make else [])
