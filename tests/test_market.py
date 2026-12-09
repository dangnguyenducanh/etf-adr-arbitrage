import numpy as np
import pytest

from exchange.market import Market
from exchange.server import load_config

CFG = load_config("configs/default.yaml")
PUB, MKT = CFG["public"], CFG["market"]
ROOTS = ("CS", "AAA", "BBB", "CCC")


@pytest.fixture(scope="module")
def paths():
    """Fair values and dislocations of 50 seeds x 2000 ticks, no exchange needed."""
    dF = {s: [] for s in ROOTS}
    d = {"ADR": [], "ETF": []}
    exact = True
    for seed in range(50):
        m = Market(MKT, PUB, seed)
        prev = {s: m.fair[s] for s in ROOTS}
        for d0 in ("ADR", "ETF"):
            d[d0].append(m.perceived[d0] - m.fair[d0])      # t = 0 draw is stationary too
        for _ in range(2000):
            m.update_fair()
            f = m.fair
            for s in ROOTS:
                dF[s].append(f[s] - prev[s])
                prev[s] = f[s]
            for d0 in ("ADR", "ETF"):
                d[d0].append(m.perceived[d0] - f[d0])
            # Exact identities of the conversion rule, at every tick.
            exact &= f["ADR"] == f["CS"] and f["BOND"] == 1000.0
            exact &= f["ETF"] == (3 * 1000.0 + 2 * f["AAA"] + 3 * f["BBB"] + 2 * f["CCC"]) / 10
    return dF, d, exact


def test_fair_identities_hold_exactly_at_every_tick(paths):
    assert paths[2]


@pytest.mark.parametrize("sym", ROOTS)
def test_random_walk_step_std_within_2_percent(paths, sym):
    sample = np.std(paths[0][sym], ddof=1)
    assert abs(sample / MKT["fair"][sym]["sigma"] - 1) < 0.02


def test_etf_nav_volatility_matches_the_formula():
    # sigma_ETF = sqrt((2 s_AAA)^2 + (3 s_BBB)^2 + (2 s_CCC)^2) / 10 (SPEC 3.5), about 0.261.
    s = {k: v["sigma"] for k, v in MKT["fair"].items()}
    assert abs(np.sqrt((2 * s["AAA"]) ** 2 + (3 * s["BBB"]) ** 2 + (2 * s["CCC"]) ** 2) / 10 - 0.261) < 0.001
    m = Market(MKT, PUB, 5)
    nav = [m.fair["ETF"]]
    for _ in range(100_000):
        m.update_fair()
        nav.append(m.fair["ETF"])
    assert abs(np.std(np.diff(nav), ddof=1) / 0.261 - 1) < 0.02


@pytest.mark.parametrize("sym", ["ADR", "ETF"])
def test_dislocation_std_within_10_percent(paths, sym):
    assert abs(np.std(paths[1][sym]) / MKT["dislocation"][sym]["sd"] - 1) < 0.10


def test_dislocation_is_mean_reverting_with_the_configured_phi(paths):
    # AR(1): corr(d_t, d_{t+1}) = 1 - phi. Estimated over all seeds, pairs inside each seed.
    d = np.array(paths[1]["ADR"]).reshape(50, 2001)
    c = np.corrcoef(d[:, :-1].ravel(), d[:, 1:].ravel())[0, 1]
    assert abs(c - (1 - MKT["dislocation"]["ADR"]["phi"])) < 0.01


def test_same_seed_same_path_and_different_seed_different():
    def path(seed):
        m = Market(MKT, PUB, seed)
        out = []
        for _ in range(50):
            m.update_fair()
            out.append(m.fair["AAA"])
        return out
    assert path(3) == path(3) and path(3) != path(4)
