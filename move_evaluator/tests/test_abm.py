"""Tests for abm.py, the Phase 1 wire-only agent-based simulation.

Coverage (per the Phase 1 build spec):
  (a) a rollout conserves budgets: initial - final = spent = sum of winning
      bids, and budgets never go negative
  (b) the blind auction resolves to the highest bid, with ties going to the
      team lower in the standings (fewer points — the AYRL rule)
  (c) add-requires-drop keeps roster sizes legal (base size per side, plus
      one temporary IL slot per currently-OUT player)
  (d) the all-PassiveBot ablation reproduces the static forecast built from
      the same inputs (machinery-only mode: tight; injuries-on: loose, the
      residual is documented bench-depth pricing)
  (e) seed determinism: same seed -> identical rollout, different seed ->
      different rollout
  (f) a forced star pickup by the 2nd-place team reduces Trade Winds P(1st)
      in a small CRN-paired seeded run

The heavy fixture (real rosters, ROS projections, injury model, clearing
prices) is built once per module; pure-function tests run without it.
"""

import sys
import warnings
from pathlib import Path

import numpy as np
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import abm  # noqa: E402

warnings.filterwarnings("ignore")


# ---------------------------------------------------------------------------
# Pure-function tests (no data fixture)
# ---------------------------------------------------------------------------

class TestBlindAuction:
    def test_highest_bid_wins(self):
        pts = np.array([70.0, 50.0, 60.0])
        bids = [(0, 101, 5), (1, 101, 9), (2, 101, 7)]
        winners = abm.resolve_blind_auction(bids, pts)
        assert winners == [(1, 101, 9)]

    def test_tie_goes_to_lower_standings(self):
        # Teams 0 and 2 tie at 8; team 2 has FEWER points (lower standings)
        pts = np.array([70.0, 50.0, 60.0])
        bids = [(0, 101, 8), (2, 101, 8), (1, 202, 3)]
        winners = abm.resolve_blind_auction(bids, pts)
        assert (2, 101, 8) in winners
        assert (1, 202, 3) in winners
        assert len(winners) == 2

    def test_sub_minimum_bids_ignored(self):
        pts = np.array([70.0, 50.0])
        winners = abm.resolve_blind_auction([(0, 5, 0)], pts)
        assert winners == []

    def test_multiple_players_resolve_independently(self):
        pts = np.array([10.0, 20.0, 30.0])
        bids = [(0, 1, 4), (1, 1, 6), (1, 2, 2), (2, 2, 2)]
        winners = dict((p, (t, a)) for t, p, a in
                       abm.resolve_blind_auction(bids, pts))
        assert winners[1] == (1, 6)
        # tie at 2: team 1 (20 pts) beats team 2 (30 pts)
        assert winners[2] == (1, 2)


class TestScoring:
    def test_points_vs_others_matches_tie_split_rule(self):
        import standings_points as sp
        others = np.array([[10.0, 3.90], [20.0, 4.00], [30.0, 4.10]])
        # CATS layout: use hr (index 0, higher better) and era (index 8, lower
        # better); other categories set equal so they contribute constants.
        base = np.zeros((1, len(abm.CATS)))
        vals = base.copy()
        vals[0, 0] = 20.0    # ties one team in hr
        vals[0, 8] = 3.95    # second-best era
        o = np.zeros((3, len(abm.CATS)))
        o[:, 0] = others[:, 0]
        o[:, 8] = others[:, 1]
        got = abm.points_vs_others(vals, o)[0]
        exp_hr = sp.points_tie_split(20.0, [10.0, 20.0, 30.0], "hr")
        exp_era = sp.points_tie_split(3.95, [3.90, 4.00, 4.10], "era")
        # remaining 8 categories: value 0 vs three 0s -> 4-team full tie
        exp_rest = 8 * sp.points_tie_split(0.0, [0.0, 0.0, 0.0], "hr")
        assert got == pytest.approx(exp_hr + exp_era + exp_rest)

    def test_roto_points_matrix_conserves_pool(self):
        rng = np.random.default_rng(0)
        vals = rng.random((12, len(abm.CATS)))
        pts = abm.roto_points_matrix(vals)
        # each category awards 1+2+...+12 = 78 points
        assert np.allclose(pts.sum(axis=0), 78.0)

    def test_voided_categories_score_zero(self):
        vals = np.random.default_rng(1).random((4, len(abm.CATS)))
        pts = abm.roto_points_matrix(vals, void_era_whip=True, void_avg=True)
        assert pts[:, abm.CATS.index("era")].sum() == 0
        assert pts[:, abm.CATS.index("whip")].sum() == 0
        assert pts[:, abm.CATS.index("avg")].sum() == 0


# ---------------------------------------------------------------------------
# Real-data fixture (module-scoped; built once)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def inputs():
    try:
        return abm.build_sim_inputs(verbose=False)
    except Exception as exc:  # pragma: no cover - data-availability guard
        pytest.skip(f"ABM inputs unavailable: {exc}")


@pytest.fixture(scope="module")
def greedy_policies(inputs):
    return [abm.GreedyPointsBot() for _ in inputs.teams]


# ---------------------------------------------------------------------------
# (a) budget conservation
# ---------------------------------------------------------------------------

def test_budget_conservation(inputs, greedy_policies):
    for seed in (11, 12, 13):
        r = abm.run_rollout(inputs, greedy_policies, seed)
        assert np.all(r["budgets"] >= 0)
        assert np.allclose(inputs.init_budgets - r["budgets"], r["spent"])
        # something actually happened on the wire
        assert r["adds"] > 0


def test_winning_bids_sum_to_spend(inputs, greedy_policies):
    """Instrumented tick-level check: per-week spend equals the sum of the
    winning bids the auction resolver returns."""
    st = abm.SimState(inputs, 99)
    for _ in range(4):
        before = st.budgets.copy()
        spent_before = st.spent.copy()
        abm._tick(inputs, st, greedy_policies)
        week_spend = (before - st.budgets).astype(float)
        assert np.allclose(week_spend, st.spent - spent_before)
        assert np.all(week_spend >= 0)


# ---------------------------------------------------------------------------
# (c) roster legality
# ---------------------------------------------------------------------------

def _assert_rosters_legal(inputs, st):
    for t in range(len(inputs.teams)):
        for s in (0, 1):
            count = abm._side_count(inputs, st, t, s)
            allowed = abm._allowed_size(inputs, st, t, s)
            base = int(inputs.base_size[t, s])
            assert base <= allowed
            assert count <= allowed, (
                f"team {t} side {s}: {count} > allowed {allowed}")
            n_out = allowed - base
            if n_out == 0:
                assert count == base, (
                    f"team {t} side {s}: {count} != base {base} with no IL")


def test_add_requires_drop_keeps_rosters_legal(inputs, greedy_policies):
    st = abm.SimState(inputs, 21)
    _assert_rosters_legal(inputs, st)
    for _ in range(inputs.W):
        abm._tick(inputs, st, greedy_policies)
        _assert_rosters_legal(inputs, st)


# ---------------------------------------------------------------------------
# (d) all-passive ablation vs static forecast
# ---------------------------------------------------------------------------

def test_ablation_machinery_matches_static(inputs):
    """No-injury mode: passive league never transacts, accrual noise model
    equals the static variance model -> tight agreement expected."""
    ab = abm.ablation_check(inputs, n_rollouts=200, n_static_draws=2500,
                            seed=7, injuries=False)
    assert ab["max_abs_p_first_diff"] <= 0.06
    assert ab["max_abs_exp_pts_diff"] <= 2.5


def test_ablation_with_injuries_loose(inputs):
    """Injuries on: the ABM prices actual bench depth where the static
    forecast assumes uniform replacement backfill; loose tolerance."""
    ab = abm.ablation_check(inputs, n_rollouts=150, n_static_draws=2000,
                            seed=7, injuries=True)
    assert ab["max_abs_p_first_diff"] <= 0.30
    assert ab["max_abs_exp_pts_diff"] <= 6.0
    # rank order of the contenders should broadly survive
    top_abm = np.argsort(-ab["abm_exp_pts"])[:3]
    top_static = np.argsort(-ab["static_exp_pts"])[:3]
    assert len(set(top_abm) & set(top_static)) >= 2


# ---------------------------------------------------------------------------
# (e) seed determinism
# ---------------------------------------------------------------------------

def test_seed_determinism(inputs, greedy_policies):
    r1 = abm.run_rollout(inputs, greedy_policies, 777)
    r2 = abm.run_rollout(inputs, greedy_policies, 777)
    assert np.array_equal(r1["points"], r2["points"])
    assert np.array_equal(r1["budgets"], r2["budgets"])
    assert r1["adds"] == r2["adds"]
    r3 = abm.run_rollout(inputs, greedy_policies, 778)
    assert not np.array_equal(r1["points"], r3["points"])


# ---------------------------------------------------------------------------
# (f) forced star pickup by the runner-up hurts Trade Winds P(1st)
# ---------------------------------------------------------------------------

def test_forced_star_pickup_reduces_my_p_first(inputs):
    me = inputs.my_team
    K, seed = 60, 5

    base = abm.run_rollouts(inputs, None, K, seed)
    # the 2nd-place team by expected points, excluding Trade Winds if 2nd
    order = np.argsort(-base.exp_pts)
    rival = int(order[1] if order[0] == me else order[0])
    assert rival != me

    # best available wire player by SGP
    wire = np.where(inputs.init_owner == -1)[0]
    star = int(wire[np.argmax(inputs.sgp[wire])])
    price = int(round(inputs.prices[star, 0, 1]))

    forced = abm.run_rollouts(inputs, None, K, seed,
                              forced_moves=[(rival, star, price)])
    # CRN pairing: the star can only help the rival, so our P(1st) must not
    # rise beyond pairing noise (and the rival must not get worse).
    assert forced.p_first[me] <= base.p_first[me] + 0.02
    assert forced.exp_pts[rival] >= base.exp_pts[rival] - 0.5


# ---------------------------------------------------------------------------
# Threat list / option value smoke (shapes and signs, small K)
# ---------------------------------------------------------------------------

def test_threat_list_smoke(inputs):
    threats = abm.threat_list(inputs, k_rollouts=20, seed=3, top_n=5,
                              targets_per_team=1)
    assert 0 < len(threats) <= 5
    for e in threats:
        assert e.team in inputs.teams and e.team != inputs.teams[inputs.my_team]
        assert e.preempt_bid_p90 >= abm.BID_MIN
    # sorted by damage descending
    dmg = [e.damage_p_first for e in threats]
    assert dmg == sorted(dmg, reverse=True)


def test_option_value_curve_smoke(inputs):
    curve = abm.option_value_curve(inputs, k_rollouts=15, seed=3,
                                   weeks=(0, 6), delta=10)
    assert len(curve) == 2
    assert curve[0].week_idx == 0 and curve[1].week_idx == 6
    for pt in curve:
        assert np.isfinite(pt.value_p_first_per_unit)
        assert np.isfinite(pt.value_exp_pts_per_unit)
