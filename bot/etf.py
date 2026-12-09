"""ETF creation / redemption arbitrage (SPEC 3.6, handout "Step 3").

10 ETF = 3 BOND + 2 AAA + 3 BBB + 2 CCC (a conversion needs a multiple of 10 and costs a flat fee of
100). So the ETF has a fair value set by its basket, N = (3*1000 + 2 AAA + 3 BBB + 2 CCC) / 10, and
the illiquid ETF book drifts away from it. As in bot/adr.py we trade both sides at once and lock the gap:
  cheap ETF: buy 10u ETF at the ask, sell 2u AAA, 3u BBB, 2u CCC at the bid. Value of the basket we
             sold minus what we paid for the ETF is the edge. (Later: redeem the ETF into the basket,
             which closes the short stock positions. The ETF is worth the basket, so redeeming is only
             needed to free limits.)
  rich ETF:  the mirror: sell 10u ETF at the bid, buy the basket stocks at the ask; create the ETF
             from the basket later.
The BOND leg of the basket is never traded here: its fair value is a known 1000, so it carries no
price risk. We value it at 1000 in the edge, the conversion leaves us with +-3u BOND, and the BOND
market maker (bot/bond.py) unwinds it at edge >= 0 (Decision D7).

Edge per 10-ETF unit, with c = fee / Q the fee per ETF share when one conversion recycles Q shares:
  E_cheap(u) = 3000 u + proceeds(2u AAA + 3u BBB + 2u CCC at the bids) - cost(10u ETF at the asks) - 10 u c
  E_rich(u)  = proceeds(10u ETF at the bids) - 3000 u - cost(2u AAA + 3u BBB + 2u CCC at the asks) - 10 u c
Each leg walks the book, so the price of the second unit is worse than the first. We take the
largest u for which every unit still earns more than 10 m (m = margin per ETF share).
"""
from bot import legs, risk
from bot.bond import FAIR as BOND_FAIR
from exchange.protocol import BUY, SELL

NAME = "etf"


class Etf:
    name = NAME

    def __init__(self, Q=50, m=1.0, max_units=10, convert=True):
        # convert=False is the `full_no_convert` ablation: hedged inventory is never turned back into the basket
        self.Q, self.m, self.max_units, self.do_convert = Q, m, max_units, convert
        self.group = 0

    def c(self, state):
        """Conversion fee per ETF share, fee / Q: the cost the arbitrage must beat."""
        return state.conv["ETF"]["fee"] / self.Q

    def take(self, state):
        conv = state.conv["ETF"]
        unit, basket = conv["unit"], conv["basket"]
        stocks = {s: w for s, w in basket.items() if s != "BOND"}
        bond_value = basket.get("BOND", 0) * BOND_FAIR           # per unit, known exactly
        bids_e, asks_e = state.book_ex_self("ETF")
        books = {s: state.book_ex_self(s) for s in stocks}
        best = None
        for cheap in (True, False):
            etf_side = BUY if cheap else SELL
            stock_side = SELL if cheap else BUY
            etf_lv = asks_e if cheap else bids_e
            lv = {s: (books[s][0] if cheap else books[s][1]) for s in stocks}
            umax = min([state.room("ETF", etf_side) // unit, self.max_units]
                       + [state.room(s, stock_side) // w for s, w in stocks.items()])
            total, units, firsts = 0.0, 0, None
            for u in range(1, umax + 1):
                ce = legs.cost(etf_lv, unit * u)
                cs = [legs.cost(lv[s], w * u) for s, w in stocks.items()]
                if ce is None or None in cs:
                    break                                         # book too thin for another unit
                basket_value = bond_value * u + sum(cs)
                e = (basket_value - ce if cheap else ce - basket_value) - u * unit * self.c(state)
                if e - total <= unit * self.m:
                    break                                         # this unit does not pay
                if firsts is None:
                    firsts = e
                total, units = e, u
            if units and (best is None or total > best[0]):
                best = (total, units, cheap, firsts, etf_lv, lv, etf_side, stock_side, stocks)
        if best is None:
            return []
        total, u, cheap, first, etf_lv, lv, etf_side, stock_side, stocks = best
        unit = conv["unit"]
        self.group += 1
        note = dict(group=self.group, pred_best=first / unit, pred_avg=total / (u * unit))   # per ETF share
        out = [state.add("ETF", etf_side, legs.worst_price(etf_lv, unit * u), unit * u, NAME, "take", note)]
        for s, w in stocks.items():
            out.append(state.add(s, stock_side, legs.worst_price(lv[s], w * u), w * u, NAME, "take", note))
        return out

    def convert(self, state):
        """Hedged inventory (long ETF and short the basket stocks, or the mirror) of at least Q ETF
        -> convert it all. That closes the stock positions and frees the ETF limit."""
        conv = state.conv["ETF"]
        unit = conv["unit"]
        stocks = {s: w for s, w in conv["basket"].items() if s != "BOND"}
        q = state.pos
        for side, sgn in ((SELL, 1), (BUY, -1)):         # SELL: hold ETF, short stocks. BUY: the mirror
            units = min([max(0, sgn * q["ETF"]) // unit] + [max(0, -sgn * q[s]) // w for s, w in stocks.items()])
            for u in range(units, 0, -1):
                if unit * u < self.Q:
                    break
                if risk.can_convert(state, "ETF", side, unit * u):
                    return [state.convert("ETF", side, unit * u, NAME)]
        return []

    def decide(self, state):
        return self.take(state) or (self.do_convert and self.convert(state)) or []
