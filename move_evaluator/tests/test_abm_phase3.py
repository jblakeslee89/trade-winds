"""Tests for ABM Phase 3 (the trade round in abm.py + abm_ensemble.py
report extensions).

Coverage (per the Phase 3 build spec):
  (a) trades-off reproduces the Phase 2 rollouts bit-for-bit under the same
      seed (golden values captured from the pre-Phase-3 code), and the
      trade rng is a genuinely separate stream (trades=True with the round
      neutralized equals trades=False exactly)
  (b) the simulated league-wide trade rate is within ~2x of the observed
      historical rate (2021-2026 logs: ~1.26 distinct trades/week)
  (c) a forced obviously-mutual trade (synthetic toy: my surplus homers for
      your surplus steals, both sides +2 points) is proposed and accepted
  (d) an obviously one-sided trade is rejected by the losing side
  plus: seed determinism with trades on, roster legality after uneven
  (2-for-1) swaps, deadline enforcement (bylaws General Rule 12: no trades
  after midnight Aug 31), and Ken Brief trade-paragraph vocabulary
  compliance (reusing the Phase 2 assertion helpers).
"""

import re
import sys
import warnings
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

_TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_TESTS_DIR.parent))
sys.path.insert(0, str(_TESTS_DIR))

import abm  # noqa: E402
import abm_ensemble as ae  # noqa: E402
import test_abm_phase2 as p2  # noqa: E402  (Phase 2 helpers, reused)

warnings.filterwarnings("ignore")


# ---------------------------------------------------------------------------
# Trade toy: 4 teams, 1 batter + 1 pitcher each, complementary hr/sb needs
# ---------------------------------------------------------------------------

def _trade_toy():
    """
    4-team league engineered so ONE swap is obviously mutual:

      Alpha owns SLUGGER (hr=15) and a 20-hr banked cushion -> giving him
      keeps Alpha 1st in HR; Alpha projects LAST in SB.
      Beta owns SPEEDSTER (sb=15) with the mirror-image cushion in SB and
      projects LAST in HR.

    Swapping them is +2.0 standings points for BOTH sides (each climbs
    from 1 to 3 points in its dead category, loses nothing in the strong
    one). Gamma/Delta are scenery: mid-pack in hr/sb, no needs of their
    own (every other category is an engineered league-wide tie). Week
    dates straddle the Aug 31 trade deadline: ticks 0-3 are legal
    (Aug 10 .. Aug 31), ticks 4-6 (September) are not.
    """
    teams = ["Alpha", "Beta", "Gamma", "Delta"]
    W = 7
    n = 9                        # 8 rostered + 1 wire batter
    stats = np.zeros((n, abm.N_COMP))
    side = np.zeros(n, dtype=np.int8)
    sgp = np.zeros(n)
    owner = np.full(n, -1, dtype=np.int16)
    names = []

    def bat(hr=0.0, sb=0.0):
        x = np.zeros(abm.N_COMP)
        x[abm.CI["hr"]], x[abm.CI["sb"]] = hr, sb
        x[abm.CI["ab"]], x[abm.CI["h"]] = 400.0, 100.0
        return x

    def pit():
        x = np.zeros(abm.N_COMP)
        x[abm.CI["w"]], x[abm.CI["k"]], x[abm.CI["sv"]] = 5.0, 100.0, 5.0
        x[abm.CI["ip"]], x[abm.CI["er"]], x[abm.CI["whipnum"]] = (
            100.0, 40.0, 120.0)
        return x

    bat_hr_sb = [(15.0, 0.0), (0.0, 15.0), (6.0, 6.0), (6.0, 6.0)]
    for t in range(4):
        hr, sb = bat_hr_sb[t]
        stats[2 * t] = bat(hr=hr, sb=sb)
        side[2 * t], sgp[2 * t], owner[2 * t] = 0, 6.0 if t < 2 else 5.0, t
        names.append(("SLUGGER", "SPEEDSTER", "G-bat", "D-bat")[t])
        stats[2 * t + 1] = pit()
        side[2 * t + 1], sgp[2 * t + 1], owner[2 * t + 1] = 1, 4.0, t
        names.append(f"T{t} pit")
    stats[8] = bat(hr=1.0)
    side[8], sgp[8] = 0, 0.5
    names.append("wire bat")

    banked = np.zeros((4, abm.N_COMP))
    banked[0, abm.CI["hr"]] = 20.0        # Alpha's HR cushion
    banked[1, abm.CI["sb"]] = 20.0        # Beta's SB cushion
    banked[:, abm.CI["rbi"]] = 50.0
    banked[:, abm.CI["r"]] = 50.0
    banked[:, abm.CI["ab"]] = 1000.0
    banked[:, abm.CI["h"]] = 250.0
    banked[:, abm.CI["w"]] = 10.0
    banked[:, abm.CI["k"]] = 200.0
    banked[:, abm.CI["sv"]] = 10.0
    banked[:, abm.CI["ip"]] = 100.0
    banked[:, abm.CI["er"]] = 40.0
    banked[:, abm.CI["whipnum"]] = 120.0

    first_tick = date(2026, 8, 10)
    return abm.SimInputs(
        year=2026, today=date(2026, 8, 3), teams=teams, my_team=0,
        week_dates=[first_tick + timedelta(days=7 * k) for k in range(W)],
        W=W, remaining_frac=0.3,
        n_real=n, names=names, side=side, sgp=sgp, stats=stats,
        k_anchor=np.ones((n, abm.N_COMP)),
        p_event=np.zeros(n), p_week=np.zeros(n),
        mf_mean=np.full(n, 0.35), mf_grid_id=np.zeros(n, dtype=np.int8),
        mf_grids=[np.linspace(0.05, 0.8, 21)], grp_of=["B"] * n,
        prices=np.tile(np.array([2.0, 3.0, 8.0]), (n, W, 1)),
        init_owner=owner, init_budgets=np.full(4, 50, dtype=int),
        base_size=np.tile(np.array([1, 1], dtype=np.int16), (4, 1)),
        banked0=banked,
        repl_rates={"bat": {}, "pit": {}},
        bat_spots=1, pit_spots=1,
        syn_capacity=0, syn_template_pool=np.array([8]),
        unmatched=[],
    )


SLUGGER, SPEEDSTER = 0, 2      # player indices in the trade toy


def _toy_ctx(inputs, st):
    proj_comp = abm.project_finals(inputs, st)
    proj_cats = abm.comps_to_cats(proj_comp)
    return {
        "proj_comp": proj_comp,
        "proj_cats": proj_cats,
        "pts": abm.roto_points_matrix(proj_cats).sum(axis=1),
        "cand_bat": abm._wire_candidates(inputs, st, 0, abm.N_CAND_BAT),
        "cand_pit": abm._wire_candidates(inputs, st, 1, abm.N_CAND_PIT),
        "spread": abm._rel_spread(inputs.stats),
    }


# ---------------------------------------------------------------------------
# (a) trades-off reproduces Phase 2 bit-for-bit + rng stream discipline
# ---------------------------------------------------------------------------

class TestPhase2Reproduction:
    def test_toy_golden_bit_for_bit(self):
        """Golden values captured from the pre-Phase-3 code (2026-07-06) on
        the data-independent Phase 2 toy league: run_rollout with trades off
        must reproduce them exactly."""
        toy = p2._toy_inputs()
        pols = [abm.GreedyPointsBot() for _ in toy.teams]
        r = abm.run_rollout(toy, pols, 777)
        assert r["points"].tolist() == [28.0, 17.5, 19.5, 15.0]
        assert r["budgets"].tolist() == [48, 47, 50, 47]
        assert r["adds"] == 3
        assert r["trades"] == 0

    def test_trade_rng_is_a_separate_stream(self, monkeypatch):
        """trades=True with the round neutralized (propose prob 0) must be
        IDENTICAL to trades=False: the trade round consumes no main-stream
        randomness, so CRN pairing survives switching trades on."""
        toy = p2._toy_inputs()
        pols = [abm.GreedyPointsBot() for _ in toy.teams]
        off = abm.run_rollout(toy, pols, 31)
        monkeypatch.setattr(abm, "TRADE_PROPOSE_PROB", 0.0)
        on = abm.run_rollout(toy, pols, 31, trades=True)
        assert np.array_equal(off["points"], on["points"])
        assert np.array_equal(off["budgets"], on["budgets"])
        assert off["adds"] == on["adds"] and on["trades"] == 0

    def test_no_trades_league_equals_trades_off(self):
        """A league of trades=False policies under trades=True equals
        trades=False bit-for-bit (nobody answers the phone)."""
        toy = p2._toy_inputs()
        pols = [abm.NoTradesGreedyBot() for _ in toy.teams]
        off = abm.run_rollout(toy, pols, 55)
        on = abm.run_rollout(toy, pols, 55, trades=True)
        assert np.array_equal(off["points"], on["points"])
        assert on["trades"] == 0


# ---------------------------------------------------------------------------
# (c) an obviously mutual trade is proposed and accepted (trade toy)
# ---------------------------------------------------------------------------

class TestMutualTrade:
    def test_toy_wiring(self):
        inputs = _trade_toy()
        st = abm.SimState(inputs, 0)
        ctx = _toy_ctx(inputs, st)
        pts_by_cat = abm.roto_points_matrix(ctx["proj_cats"])
        hr, sb = abm.CATS.index("hr"), abm.CATS.index("sb")
        # Alpha 1st in HR / last in SB; Beta the mirror image.
        assert pts_by_cat[0, hr] == 4.0 and pts_by_cat[0, sb] == 1.0
        assert pts_by_cat[1, sb] == 4.0 and pts_by_cat[1, hr] == 1.0
        s0, n0 = abm._surplus_need(pts_by_cat, 0)
        s1, n1 = abm._surplus_need(pts_by_cat, 1)
        assert s0[hr] and n0[sb] and s1[sb] and n1[hr]

    def test_swap_is_mutual_plus_two(self):
        inputs = _trade_toy()
        st = abm.SimState(inputs, 0)
        ctx = _toy_ctx(inputs, st)
        d_a, d_b, _, _ = abm._eval_swap(inputs, st, ctx, 0, 1,
                                        [SLUGGER], [SPEEDSTER])
        assert d_a == pytest.approx(2.0)
        assert d_b == pytest.approx(2.0)
        assert abm.GreedyPointsBot().trade_accept(d_a, 0.0, 0.0)
        assert abm.GreedyPointsBot().trade_accept(d_b, 0.0, 0.0)

    def test_round_proposes_and_executes_it(self, monkeypatch):
        monkeypatch.setattr(abm, "TRADE_PROPOSE_PROB", 1.0)
        inputs = _trade_toy()
        st = abm.SimState(inputs, 3)
        pols = [abm.GreedyPointsBot() for _ in inputs.teams]
        ctx = _toy_ctx(inputs, st)
        abm._trade_round(inputs, st, pols, ctx)
        assert st.n_trades == 1
        assert st.owner[SLUGGER] == 1 and st.owner[SPEEDSTER] == 0
        # ctx was patched: both sides now project better than before
        assert st.trades_by_week[0] == 1

    def test_full_rollout_first_trade_lands_pre_deadline(self, monkeypatch):
        monkeypatch.setattr(abm, "TRADE_PROPOSE_PROB", 1.0)
        inputs = _trade_toy()
        pols = [abm.GreedyPointsBot() for _ in inputs.teams]
        r = abm.run_rollout(inputs, pols, 3, trades=True)
        assert r["trades"] >= 1
        assert r["trades_by_week"][0] == 1


# ---------------------------------------------------------------------------
# (d) an obviously one-sided trade is rejected
# ---------------------------------------------------------------------------

class TestOneSidedTrade:
    def test_losing_side_rejects(self):
        """Beta trading its ONLY pitcher for Alpha's slugger gains 2 HR
        points but forfeits the pitching counting categories: clearly
        one-sided, and Beta's policy says no."""
        inputs = _trade_toy()
        st = abm.SimState(inputs, 0)
        ctx = _toy_ctx(inputs, st)
        beta_pitcher = 3
        d_a, d_b, _, _ = abm._eval_swap(inputs, st, ctx, 0, 1,
                                        [SLUGGER], [beta_pitcher])
        assert d_b < 0                       # Beta clearly loses
        assert not abm.GreedyPointsBot().trade_accept(d_b, 0.0, 0.0)
        # ...and the conservative accepters reject it too
        assert not abm.VarianceMinBot().trade_accept(d_b, 0.0, 0.0)
        assert not abm.DefendBot().trade_accept(d_b, -0.5, 0.0)

    def test_below_threshold_rejected_even_when_positive(self):
        assert not abm.GreedyPointsBot().trade_accept(
            abm.TRADE_ACCEPT_PTS - 0.01, 0.0, 0.0)
        assert abm.GreedyPointsBot().trade_accept(
            abm.TRADE_ACCEPT_PTS, 0.0, 0.0)

    def test_variance_seeker_bounds_its_gambles(self):
        vs = abm.VarianceSeekerBot()
        # desperate trailer: a small mean loss with a big spread gain is
        # acceptable, but only inside the tolerance bound
        assert vs.trade_accept(-0.5, 1.0, 1.0)
        assert not vs.trade_accept(-abm.VS_TRADE_TOLERANCE - 0.1, 2.0, 1.0)
        # a leader gets the plain threshold rule
        assert not vs.trade_accept(-0.5, 1.0, -0.5)

    def test_conservative_accepters_take_clearly_positive_spread(self):
        # spread-increasing but clearly positive -> yes; marginal -> no
        assert abm.VarianceMinBot().trade_accept(abm.TRADE_CLEAR_PTS, 0.8, 0.0)
        assert not abm.VarianceMinBot().trade_accept(1.0, 0.8, 0.0)
        assert abm.VarianceMinBot().trade_accept(1.0, -0.2, 0.0)


# ---------------------------------------------------------------------------
# Deadline enforcement (bylaws General Rule 12: midnight Aug 31)
# ---------------------------------------------------------------------------

class TestDeadline:
    def test_deadline_date(self):
        assert abm.trade_deadline_date(2026) == date(2026, 8, 31)

    def test_no_trades_after_deadline(self, monkeypatch):
        monkeypatch.setattr(abm, "TRADE_PROPOSE_PROB", 1.0)
        inputs = _trade_toy()
        pols = [abm.GreedyPointsBot() for _ in inputs.teams]
        st = abm.SimState(inputs, 3)
        st.week = 4                          # Sep 7 tick: past the deadline
        owners_before = st.owner.copy()
        abm._trade_round(inputs, st, pols, _toy_ctx(inputs, st))
        assert st.n_trades == 0
        assert np.array_equal(st.owner, owners_before)

    def test_aug_31_tick_is_still_legal(self, monkeypatch):
        """'Until midnight on August 31st': the Aug 31 Monday tick trades."""
        monkeypatch.setattr(abm, "TRADE_PROPOSE_PROB", 1.0)
        inputs = _trade_toy()
        pols = [abm.GreedyPointsBot() for _ in inputs.teams]
        st = abm.SimState(inputs, 3)
        st.week = 3                          # Aug 31 tick
        abm._trade_round(inputs, st, pols, _toy_ctx(inputs, st))
        assert st.n_trades == 1

    def test_full_rollout_september_is_quiet(self, monkeypatch):
        monkeypatch.setattr(abm, "TRADE_PROPOSE_PROB", 1.0)
        inputs = _trade_toy()
        deadline = abm.trade_deadline_date(inputs.year)
        post = [i for i, d in enumerate(inputs.week_dates) if d > deadline]
        assert post                          # the toy really straddles it
        for seed in (1, 2, 3):
            r = abm.run_rollout(inputs, [abm.GreedyPointsBot()
                                         for _ in inputs.teams],
                                seed, trades=True)
            assert r["trades_by_week"][post].sum() == 0


# ---------------------------------------------------------------------------
# Roster legality after uneven (2-for-1) swaps
# ---------------------------------------------------------------------------

class TestSwapLegality:
    def test_two_for_one_trims_back_to_legal(self):
        inputs = _trade_toy()
        st = abm.SimState(inputs, 0)
        # Alpha gives slugger + its pitcher for the speedster (2-for-1).
        abm._apply_swap(inputs, st, 0, 1, (SLUGGER, 1), (SPEEDSTER,))
        for t in (0, 1):
            for s in (0, 1):
                assert (abm._side_count(inputs, st, t, s)
                        <= abm._allowed_size(inputs, st, t, s))
        # Beta ended with two pitchers on one slot: one was trimmed to
        # the wire, so exactly one pitcher remains
        assert abm._side_count(inputs, st, 1, 1) == 1
        # Alpha runs a legal (short) side: 0 pitchers is allowed, the
        # bidding round backfills
        assert abm._side_count(inputs, st, 0, 1) == 0
        assert (st.owner == -1).sum() >= 2   # wire bat + the trimmed arm


@pytest.fixture(scope="module")
def real_inputs():
    try:
        return abm.build_sim_inputs(verbose=False)
    except Exception as exc:  # pragma: no cover - data guard
        pytest.skip(f"ABM inputs unavailable: {exc}")


@pytest.fixture(scope="module")
def fitted_policies(real_inputs):
    doc = ae.load_or_fit_opponents(teams=real_inputs.teams, verbose=False)
    return ae._world0_policies(real_inputs, doc)


def test_rosters_stay_legal_with_trades_on(real_inputs, monkeypatch):
    """Full-churn setting (propose prob 1: many trades, incl. uneven ones)
    keeps every roster side within its legal size at every tick."""
    monkeypatch.setattr(abm, "TRADE_PROPOSE_PROB", 1.0)
    st = abm.SimState(real_inputs, 21)
    pols = [abm.GreedyPointsBot() for _ in real_inputs.teams]
    for _ in range(real_inputs.W):
        abm._tick(real_inputs, st, pols, trades=True)
        for t in range(len(real_inputs.teams)):
            for s in (0, 1):
                count = abm._side_count(real_inputs, st, t, s)
                allowed = abm._allowed_size(real_inputs, st, t, s)
                assert count <= allowed, (t, s, count, allowed)
    assert st.n_trades > 0                   # the setting actually traded


# ---------------------------------------------------------------------------
# Seed determinism with trades on
# ---------------------------------------------------------------------------

def test_seed_determinism_with_trades(real_inputs, fitted_policies):
    r1 = abm.run_rollout(real_inputs, fitted_policies, 909, trades=True)
    r2 = abm.run_rollout(real_inputs, fitted_policies, 909, trades=True)
    assert np.array_equal(r1["points"], r2["points"])
    assert np.array_equal(r1["trades_by_week"], r2["trades_by_week"])
    assert r1["trades"] == r2["trades"]
    r3 = abm.run_rollout(real_inputs, fitted_policies, 910, trades=True)
    assert not np.array_equal(r1["points"], r3["points"])


# ---------------------------------------------------------------------------
# (b) simulated trade rate within ~2x of the observed historical rate
# ---------------------------------------------------------------------------

def test_simulated_trade_rate_matches_history(real_inputs, fitted_policies):
    try:
        obs = ae.observed_trade_stats()
    except Exception as exc:  # pragma: no cover - data guard
        pytest.skip(f"transaction history unavailable: {exc}")
    assert obs["n_trades"] >= 100            # the logs really carry trades
    assert 0.5 <= obs["trades_per_week"] <= 3.0
    N = 12
    total = 0
    deadline = abm.trade_deadline_date(real_inputs.year)
    eligible = sum(1 for d in real_inputs.week_dates if d <= deadline)
    if eligible == 0:
        pytest.skip("past the trade deadline; no eligible sim weeks")
    for s in range(N):
        total += abm.run_rollout(real_inputs, fitted_policies, 400 + s,
                                 trades=True)["trades"]
    sim_rate = total / (N * eligible)
    assert obs["trades_per_week"] / 2 <= sim_rate <= obs["trades_per_week"] * 2, (
        f"simulated {sim_rate:.2f}/wk vs observed "
        f"{obs['trades_per_week']:.2f}/wk")


# ---------------------------------------------------------------------------
# Trade market map smoke (real rosters)
# ---------------------------------------------------------------------------

def test_trade_market_map_smoke(real_inputs, fitted_policies):
    ours, rivals = abm.trade_market_map(real_inputs, fitted_policies,
                                        top_our=10, top_rival=5)
    me = real_inputs.teams[real_inputs.my_team]
    for o in ours:
        assert o.partner in real_inputs.teams and o.partner != me
        assert o.my_gain > 0                 # ranked by OUR gain, all positive
        assert len(o.we_give) in (1, 2) and len(o.we_get) in (1, 2)
        # partner said yes: at worst a bounded variance-seeker concession
        assert o.partner_gain >= -abm.VS_TRADE_TOLERANCE
    gains = [o.my_gain for o in ours]
    assert gains == sorted(gains, reverse=True)
    for r in rivals:
        assert me not in (r.team_a, r.team_b)
        assert r.a_gain >= -abm.VS_TRADE_TOLERANCE
        assert r.b_gain >= -abm.VS_TRADE_TOLERANCE
    dmg = [r.my_damage for r in rivals]
    assert dmg == sorted(dmg)                # most harmful first


# ---------------------------------------------------------------------------
# Ken Brief trade paragraph (§8.1 compliance, Phase 2 helpers reused)
# ---------------------------------------------------------------------------

class TestKenBriefTradeParagraph:
    def _brief(self, **kw):
        return ae.ken_brief(
            recommended="accumulate", table=p2._demo_table(), budget=10,
            standings_line="2nd by our numbers, 4 points behind Legacy.",
            week_of="July 13", worst_policy="pace_front",
            threat={"rival": "Legacy", "player": "Jhoan Duran", "bid": 9},
            tw_target={"player": "Luisangel Acuna", "bid": 4}, **kw)

    def test_paragraph_follows_the_template_and_vocabulary(self):
        brief = self._brief(trade_offer={
            "partner": "Hanover Shoes",
            "give": ["Emmanuel Clase"], "get": ["Esteury Ruiz"],
            "their_need": "saves", "our_need": "steals",
            "p_win": 0.7,
        })
        line = next(l for l in brief.splitlines()
                    if l.startswith("Trade desk:"))
        # rule 8.1.1: action verb + concrete objects
        assert line.startswith("Trade desk: Offer Emmanuel Clase to "
                               "Hanover Shoes for Esteury Ruiz;")
        # the §8.1 template's reason clause, in league terms
        assert "they need saves, we need steals" in line
        # rule 8.1.4: worth-it share as a natural frequency, no percents
        assert "in 7 of 10 ways the rest of the season plays out" in line
        assert "%" not in line
        # rule 8.1.8: banned vocabulary (Phase 2 helper reused)
        for pat in p2._BANNED:
            assert not re.search(pat, brief, re.IGNORECASE), pat
        assert "\u2014" not in brief and "-" * 2 not in brief

    def test_no_paragraph_without_a_robust_offer(self):
        brief = self._brief(trade_offer=None)
        assert "Trade desk" not in brief

    def test_two_for_one_names_both_players(self):
        brief = self._brief(trade_offer={
            "partner": "OGs",
            "give": ["Player A", "Player B"], "get": ["Player C"],
            "their_need": "wins and strikeouts", "our_need": "homers",
            "p_win": 0.61,
        })
        assert "Offer Player A and Player B to OGs for Player C" in brief

    def test_plain_cats_speaks_league(self):
        assert ae._plain_cats(("sv", "sb")) == "saves and steals"
        assert ae._plain_cats(("hr",)) == "homers"
        assert ae._plain_cats(("w", "k", "sv")) == "wins and strikeouts"


# ---------------------------------------------------------------------------
# no_trades policy variant is wired into the sweep menu
# ---------------------------------------------------------------------------

def test_no_trades_policy_in_menu():
    assert "no_trades" in ae.TW_POLICY_BUILDERS
    bot = ae.TW_POLICY_BUILDERS["no_trades"]()
    assert isinstance(bot, abm.GreedyPointsBot)
    assert bot.trades is False
    assert abm.PassiveBot().trades is False          # hold never trades
    assert abm.GreedyPointsBot().trades is True
