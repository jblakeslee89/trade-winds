"""Tests for ABM Phase 2 (abm.py policy ensemble additions + abm_ensemble.py).

Coverage (per the Phase 2 build spec):
  (a) VarianceSeekerBot prefers a high-spread target over an equal-mean
      low-spread one when trailing, and the reverse when leading (toy
      league where the two candidates give rank-identical mean gains);
      plus monotonicity of the pure pressure/dead-category helpers
  (b) fitted opponent parameters are sane on the real history (adds/week
      within the observed range etc.) and the JSON override round-trips
      (the hand-edited file wins over refitting)
  (c) regret-table math on a synthetic sweep where the best policy per
      world is known by construction
  (d) the generated Ken Brief contains an action verb + a number and none
      of the plan §8.1 banned words, for every policy template
  (e) seed determinism of world sampling and of the full sweep

The toy-league fixture is pure numpy (no data files); the real-data
fixture is only needed by (b) partially and (e).
"""

import json
import re
import sys
import warnings
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import abm  # noqa: E402
import abm_ensemble as ae  # noqa: E402

warnings.filterwarnings("ignore")


# ---------------------------------------------------------------------------
# Toy league: 4 teams, rank-identical candidates with different spread
# ---------------------------------------------------------------------------

def _toy_inputs():
    """
    4-team league built so that two wire batters give EXACTLY the same
    mean marginal points (rank points are step functions, so different
    stat lines can produce identical rank crossings) while differing in
    relative outcome spread:

      cand_L (idx 16): hr=6 only                     -> lower spread
      cand_H (idx 17): hr=6 plus a rank-irrelevant sb=2 -> higher spread

    Team layout per team: 2 active batters + 1 zero-stat bench batter +
    1 pitcher. Projected-final hr: Alpha 10, Beta 13, Gamma 14, Delta 11;
    +6 hr moves either Alpha (leading overall) or Delta (trailing overall)
    past Beta and Gamma for exactly +2 points. Alpha leads overall through
    banked rbi/r/sb/w/k/sv; Delta trails.
    """
    teams = ["Alpha", "Beta", "Gamma", "Delta"]
    W = 10
    n = 19                      # 16 rostered + 3 wire
    stats = np.zeros((n, abm.N_COMP))
    side = np.zeros(n, dtype=np.int8)
    sgp = np.zeros(n)
    owner = np.full(n, -1, dtype=np.int16)
    names = []

    def bat_line(hr=0.0, sb=0.0, ab=0.0, h=0.0):
        x = np.zeros(abm.N_COMP)
        x[abm.CI["hr"]], x[abm.CI["sb"]] = hr, sb
        x[abm.CI["ab"]], x[abm.CI["h"]] = ab, h
        return x

    def pit_line():
        x = np.zeros(abm.N_COMP)
        x[abm.CI["w"]], x[abm.CI["k"]], x[abm.CI["sv"]] = 5.0, 100.0, 5.0
        x[abm.CI["ip"]], x[abm.CI["er"]], x[abm.CI["whipnum"]] = (
            100.0, 40.0, 120.0)
        return x

    i = 0
    for t in range(4):
        for b in range(2):              # active batters (identical league-wide)
            stats[i] = bat_line(ab=400.0, h=100.0)
            side[i], sgp[i], owner[i] = 0, 5.0, t
            names.append(f"T{t} bat{b}")
            i += 1
        stats[i] = bat_line()           # zero-stat bench batter (the drop)
        side[i], sgp[i], owner[i] = 0, 0.1, t
        names.append(f"T{t} bench")
        i += 1
        stats[i] = pit_line()
        side[i], sgp[i], owner[i] = 1, 4.0, t
        names.append(f"T{t} pit")
        i += 1

    # Wire: cand_L (sorted first by SGP so ties resolve to it), cand_H, and
    # a zero-ish pitcher so the pitcher candidate list is not empty.
    stats[16] = bat_line(hr=6.0)
    side[16], sgp[16] = 0, 2.0
    names.append("cand_L")
    stats[17] = bat_line(hr=6.0, sb=2.0)
    side[17], sgp[17] = 0, 1.9
    names.append("cand_H")
    stats[18] = pit_line() * 0.01
    side[18], sgp[18] = 1, 0.1
    names.append("wire pit")

    banked = np.zeros((4, abm.N_COMP))
    banked[:, abm.CI["hr"]] = [10.0, 13.0, 14.0, 11.0]
    banked[:, abm.CI["rbi"]] = [50.0, 0.0, 0.0, 0.0]
    banked[:, abm.CI["r"]] = [50.0, 0.0, 0.0, 0.0]
    banked[:, abm.CI["sb"]] = [50.0, 20.0, 20.0, 0.0]
    banked[:, abm.CI["w"]] = [30.0, 0.0, 0.0, 0.0]
    banked[:, abm.CI["k"]] = [300.0, 0.0, 0.0, 0.0]
    banked[:, abm.CI["sv"]] = [30.0, 0.0, 0.0, 0.0]
    banked[:, abm.CI["ab"]] = 1000.0
    banked[:, abm.CI["h"]] = 250.0

    today = date(2026, 7, 6)
    return abm.SimInputs(
        year=2026, today=today, teams=teams, my_team=0,
        week_dates=[today + timedelta(days=7 * (k + 1)) for k in range(W)],
        W=W, remaining_frac=0.5,
        n_real=n, names=names, side=side, sgp=sgp, stats=stats,
        k_anchor=np.ones((n, abm.N_COMP)),
        p_event=np.zeros(n), p_week=np.zeros(n),
        mf_mean=np.full(n, 0.35), mf_grid_id=np.zeros(n, dtype=np.int8),
        mf_grids=[np.linspace(0.05, 0.8, 21)], grp_of=["B"] * n,
        prices=np.tile(np.array([2.0, 3.0, 8.0]), (n, W, 1)),
        init_owner=owner, init_budgets=np.full(4, 50, dtype=int),
        base_size=np.tile(np.array([3, 1], dtype=np.int16), (4, 1)),
        banked0=banked,
        repl_rates={"bat": {}, "pit": {}},
        bat_spots=2, pit_spots=1,
        syn_capacity=0, syn_template_pool=np.array([16]),
        unmatched=[],
    )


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


class TestVarianceSeeker:
    """(a) spread preference flips with the sign of the pressure."""

    def test_toy_league_wiring(self):
        inputs = _toy_inputs()
        st = abm.SimState(inputs, 0)
        ctx = _toy_ctx(inputs, st)
        # Alpha leads, Delta trails; candidates sorted L first.
        assert int(np.argmax(ctx["pts"])) == 0
        assert int(np.argmin(ctx["pts"])) == 3
        assert list(ctx["cand_bat"][:2]) == [16, 17]
        # The two candidates really are mean-equivalent for both teams.
        proj = ctx["proj_cats"]
        for team in (0, 3):
            others = np.delete(proj, team, axis=0)
            base = abm.points_vs_others_by_cat(
                proj[team][None, :], others)[0]
            d, _ = abm._candidate_deltas_by_cat(
                inputs, st, team, ctx, 0, np.array([16, 17]), base, others)
            deltas = d.sum(axis=1)
            assert deltas[0] == pytest.approx(deltas[1])
            assert deltas[0] >= 2.0
        # And cand_H really is higher-spread.
        assert ctx["spread"][17] > ctx["spread"][16] + 0.05

    def test_trailing_team_prefers_high_spread(self):
        inputs = _toy_inputs()
        st = abm.SimState(inputs, 0)
        ctx = _toy_ctx(inputs, st)
        bids = abm.VarianceSeekerBot().propose_bids(inputs, st, 3, ctx)
        assert bids and bids[0][0] == 17          # cand_H

    def test_leading_team_prefers_low_spread(self):
        inputs = _toy_inputs()
        st = abm.SimState(inputs, 0)
        ctx = _toy_ctx(inputs, st)
        bids = abm.VarianceSeekerBot().propose_bids(inputs, st, 0, ctx)
        assert bids and bids[0][0] == 16          # cand_L

    def test_greedy_baseline_takes_first_listed(self):
        # Sanity: without the spread term the tie resolves to the
        # first-listed candidate for the trailer too.
        inputs = _toy_inputs()
        st = abm.SimState(inputs, 0)
        ctx = _toy_ctx(inputs, st)
        bids = abm.GreedyPointsBot().propose_bids(inputs, st, 3, ctx)
        assert bids and bids[0][0] == 16

    def test_variance_min_prefers_low_spread_and_adds_depth(self):
        inputs = _toy_inputs()
        st = abm.SimState(inputs, 0)
        ctx = _toy_ctx(inputs, st)
        bids = abm.VarianceMinBot().propose_bids(inputs, st, 3, ctx)
        assert bids[0][0] == 16                   # low spread
        # $1 depth bid at the thinnest side (pitching: 1 owned vs 1 spot).
        assert (18, abm.BID_MIN) in bids[1:]

    def test_pressure_grows_with_deficit_and_shrinking_weeks(self):
        pts = np.array([80.0, 60.0, 50.0, 40.0])
        early = abm._pressure(pts, 3, week=0, W=10)
        late = abm._pressure(pts, 3, week=8, W=10)
        assert 0 < early < late                   # same gap, fewer weeks
        small_gap = abm._pressure(pts, 1, week=0, W=10)
        assert 0 < small_gap < early              # smaller deficit
        assert abm._pressure(pts, 0, week=0, W=10) < 0   # leader is negative

    def test_dead_categories(self):
        # 4 teams, cat 0 (hr): huge gap above team 3 -> dead; cat 1 (rbi):
        # small gap -> live; team 0 leads cat 0 -> never dead for the leader.
        cats = np.zeros((4, len(abm.CATS)))
        cats[:, 0] = [100.0, 90.0, 80.0, 10.0]
        cats[:, 1] = [30.0, 20.0, 10.0, 9.0]
        dead3 = abm._dead_categories(cats, 3, rem_frac=0.5)
        assert dead3[0] and not dead3[1]
        assert not abm._dead_categories(cats, 0, rem_frac=0.5)[0]


class TestPacingSchedules:
    def test_max_spend_floors(self):
        inputs = _toy_inputs()
        st = abm.SimState(inputs, 0)           # b0 = 50, W = 10, week 0
        linear = abm.PacedGreedyBot("linear")
        front = abm.PacedGreedyBot("front")
        reserve = abm.PacedGreedyBot("reserve")
        assert linear._max_spend(inputs, st, 0) == 5     # 50 - 45
        assert front._max_spend(inputs, st, 0) == 9      # 50 - ceil(40.5)
        assert reserve._max_spend(inputs, st, 0) == 32   # 50 - ceil(17.5)
        st.week = inputs.W - 1                 # last week: every floor is 0
        for bot in (linear, front, reserve):
            assert bot._max_spend(inputs, st, 0) == 50


# ---------------------------------------------------------------------------
# (b) opponent fitting on real history + JSON override round-trip
# ---------------------------------------------------------------------------

class TestOpponentFitting:
    @pytest.fixture(scope="class")
    def fitted(self):
        try:
            return ae.fit_opponents()
        except Exception as exc:  # pragma: no cover - data guard
            pytest.skip(f"transaction history unavailable: {exc}")

    def test_fitted_params_are_sane(self, fitted):
        entries = fitted["teams"]
        assert len(entries) >= 12
        assert "Trade Winds" in entries
        for team, e in entries.items():
            # League-wide history runs ~15 adds/week across 12 teams; any
            # single team fitting far outside [0, 8] would be a parse bug.
            assert 0.0 <= e["adds_per_week"] <= 8.0, team
            assert 1.0 <= e["mean_bid"] <= 100.0, team
            assert 0 <= e["max_bid"] <= 100, team
            assert 0.0 <= e["callup_share"] <= 1.0, team
            assert 0.0 <= e["early_spend_share"] <= 1.0, team
            assert e["policy"] in ae.OPPONENT_BUILDERS, team
            assert e["alt_policy"] in ae.OPPONENT_BUILDERS, team
            lo, hi = ae.AGGRESSION_CLIP
            assert lo <= e["aggression"] <= hi, team

    def test_json_override_round_trips(self, fitted, tmp_path):
        path = tmp_path / "abm_opponents.json"
        doc = json.loads(json.dumps(fitted))          # deep copy
        team = sorted(doc["teams"])[0]
        doc["teams"][team]["policy"] = "passive"
        doc["teams"][team]["aggression"] = 1.77
        doc["teams"][team]["note"] = "Ken says he never bids"
        path.write_text(json.dumps(doc, indent=2))
        loaded = ae.load_or_fit_opponents(path=path, verbose=False)
        assert loaded["teams"][team]["policy"] == "passive"
        assert loaded["teams"][team]["aggression"] == 1.77
        assert loaded["teams"][team]["note"] == "Ken says he never bids"
        # refit=True ignores the edits and rewrites the file
        refit = ae.load_or_fit_opponents(path=path, refit=True, verbose=False)
        assert refit["teams"][team]["policy"] == fitted["teams"][team]["policy"]

    def test_missing_team_gets_default_entry(self, fitted):
        doc = ae.fit_opponents(teams=["Trade Winds", "No Such Team"])
        e = doc["teams"]["No Such Team"]
        assert e["policy"] == "greedy" and e["seasons_observed"] == 0
        assert "defaulted" in e["note"]


# ---------------------------------------------------------------------------
# (c) regret-table math on a synthetic sweep
# ---------------------------------------------------------------------------

def _indicator(p, r):
    """Deterministic (R,) win-indicator vector with mean ~p."""
    out = np.zeros(r)
    out[: int(round(p * r))] = 1.0
    return out


class TestRegretMath:
    def test_known_best_per_world(self):
        R = 200
        # world 0: A .50, B .20, C .48 ; world 1: A .10, B .60, C .55
        first = np.stack([
            np.stack([_indicator(.50, R), _indicator(.10, R)]),
            np.stack([_indicator(.20, R), _indicator(.60, R)]),
            np.stack([_indicator(.48, R), _indicator(.55, R)]),
        ])
        table, rec, extras = ae.regret_summary(first, ["A", "B", "C"])
        t = table.set_index("policy")
        assert list(extras["best_ix"]) == [0, 1]
        assert t.loc["A", "max_regret"] == pytest.approx(0.50)
        assert t.loc["B", "max_regret"] == pytest.approx(0.30)
        assert t.loc["C", "max_regret"] == pytest.approx(0.05)
        assert t.loc["C", "mean_regret"] == pytest.approx(0.035)
        assert t.loc["A", "worst_p1"] == pytest.approx(0.10)
        assert t.loc["C", "worst_p1"] == pytest.approx(0.48)
        assert t.loc["A", "mean_p1"] == pytest.approx(0.30)
        # C is never the per-world best yet has the smallest worst-case
        # shortfall: the robust pick.
        assert rec == "C"
        # the per-world best is always within noise of itself
        assert t.loc["A", "frac_within_noise"] >= 0.5
        assert t.loc["B", "frac_within_noise"] >= 0.5

    def test_within_noise_detects_near_ties(self):
        R = 400
        first = np.stack([
            np.stack([_indicator(.500, R)]),
            np.stack([_indicator(.495, R)]),    # inside 1.96 paired SEs
            np.stack([_indicator(.100, R)]),    # far outside
        ])
        table, _, _ = ae.regret_summary(first, ["A", "B", "C"])
        t = table.set_index("policy")
        assert t.loc["B", "frac_within_noise"] == 1.0
        assert t.loc["C", "frac_within_noise"] == 0.0


class TestTornado:
    def test_recovers_planted_effect(self):
        rng = np.random.default_rng(0)
        worlds = []
        y = []
        for i in range(40):
            m = {"mean_log_aggr": float(rng.normal(0, 0.3)),
                 "callup_rate": float(rng.uniform(1.5, 5.4)),
                 "n_flips": int(rng.integers(0, 5))}
            worlds.append(ae.World(idx=i, policy_by_team={},
                                   aggression_by_team={},
                                   callup_rate=m["callup_rate"], meta=m))
            y.append(0.3 - 0.2 * m["mean_log_aggr"]
                     + 0.001 * m["callup_rate"])
        rows = ae.sensitivity_tornado(worlds, np.array(y))
        assert rows[0]["param"].startswith("opponent aggression")
        assert rows[0]["swing_p1"] < 0            # aggression hurts us
        # planted coefficient recovered
        assert rows[0]["coef"] == pytest.approx(-0.2, abs=1e-6)


# ---------------------------------------------------------------------------
# (d) Ken Brief compliance (plan §8.1)
# ---------------------------------------------------------------------------

_BANNED = [r"\bSGP\b", r"\bEV\b", r"\bquantile\b", r"\bp50\b", r"\bp90\b",
           r"\bmarginal\b", r"\bvariance\b", r"\bregret\b",
           r"\bmonte\s+carlo\b", r"\bmodel\b", r"\bsimulation\b",
           r"\bsimulations\b", r"\bz-scores?\b", r"\bleverage\b",
           r"\bpolicy\b"]

_ACTION_VERBS = {"Bid", "Add", "Hold", "Sit", "Spend", "Outbid", "Put",
                 "Drop", "Skip"}


def _demo_table():
    names = list(ae.TW_POLICY_BUILDERS)
    return pd.DataFrame({
        "policy": names,
        "mean_p1": np.linspace(0.30, 0.20, len(names)),
        "worst_p1": np.linspace(0.20, 0.10, len(names)),
        "mean_regret": np.linspace(0.01, 0.08, len(names)),
        "max_regret": np.linspace(0.02, 0.15, len(names)),
        "frac_within_noise": np.linspace(0.9, 0.3, len(names)),
    })


class TestKenBrief:
    @pytest.mark.parametrize("policy", list(ae.TW_POLICY_BUILDERS))
    def test_brief_compliant_for_every_policy(self, policy):
        brief = ae.ken_brief(
            recommended=policy, table=_demo_table(), budget=10,
            standings_line="2nd by our numbers, 4 points behind Legacy.",
            week_of="July 13", worst_policy="pace_front",
            threat={"rival": "Legacy", "player": "Jhoan Duran", "bid": 9},
            tw_target={"player": "Luisangel Acuna", "bid": 4},
        )
        # rule 1: the Monday line starts with an action verb and has a number
        do_line = next(l for l in brief.splitlines() if l.startswith("1."))
        first_word = do_line.split()[1]
        assert first_word in _ACTION_VERBS, do_line
        assert re.search(r"\d", do_line), do_line
        assert "Monday" in do_line or "September" in do_line \
            or "August" in do_line or "week" in do_line
        # rule 6: exactly one Do NOT line
        assert sum(1 for l in brief.splitlines()
                   if l.startswith("Do NOT")) == 1
        # rule 3: a phrase from the fixed confidence ladder appears
        assert any(p in brief for _, p in ae._CONFIDENCE_LADDER)
        # rule 4: natural frequency, never a percent sign
        assert "ways the rest of the season plays out" in brief
        assert "%" not in brief
        # rule 8: banned vocabulary
        for pat in _BANNED:
            assert not re.search(pat, brief, re.IGNORECASE), (pat, brief)
        # em dashes are banned house-wide
        assert "—" not in brief and "--" not in brief

    def test_fragile_recommendation_names_its_condition(self):
        brief = ae.ken_brief(
            recommended="accumulate", table=_demo_table(), budget=10,
            standings_line="1st by our numbers, 6 points clear of Legacy.",
            week_of="July 13", worst_policy="hold",
            fragile_condition="the call-up wave keeps coming",
        )
        assert "Only worth it if the call-up wave keeps coming" in brief
        assert "skip otherwise" in brief

    def test_natural_frequency_edges(self):
        assert "fewer than 1 of 20" in ae._natural_frequency(0.01)
        assert "in 8 of 10" in ae._natural_frequency(0.80)
        assert "in 9 of 10" in ae._natural_frequency(0.99)


# ---------------------------------------------------------------------------
# (e) determinism of world sampling and the sweep (real fixture)
# ---------------------------------------------------------------------------

class TestWorldSampling:
    def test_world_sampling_deterministic_and_anchored(self):
        doc = {"teams": {f"T{i}": {"policy": "greedy",
                                   "alt_policy": "pacer",
                                   "aggression": 1.0 + 0.05 * i}
                         for i in range(12)}}
        teams = list(doc["teams"])
        w1 = ae.sample_worlds(doc, teams, 8, seed=5)
        w2 = ae.sample_worlds(doc, teams, 8, seed=5)
        for a, b in zip(w1, w2):
            assert a.policy_by_team == b.policy_by_team
            assert a.aggression_by_team == b.aggression_by_team
            assert a.callup_rate == b.callup_rate
        # world 0 is the unjittered fitted anchor
        assert w1[0].callup_rate == abm.SYN_CALLUP_RATE
        assert all(w1[0].policy_by_team[t] == "greedy" for t in teams)
        assert w1[0].aggression_by_team[teams[3]] == pytest.approx(1.15)
        # later worlds actually vary
        assert any(w.policy_by_team != w1[0].policy_by_team for w in w1[1:])
        assert any(abs(w.callup_rate - abm.SYN_CALLUP_RATE) > 1e-9
                   for w in w1[1:])
        # a different seed gives different worlds
        w3 = ae.sample_worlds(doc, teams, 8, seed=6)
        assert any(a.aggression_by_team != b.aggression_by_team
                   for a, b in zip(w1[1:], w3[1:]))


@pytest.fixture(scope="module")
def real_inputs():
    try:
        return abm.build_sim_inputs(verbose=False)
    except Exception as exc:  # pragma: no cover - data guard
        pytest.skip(f"ABM inputs unavailable: {exc}")


def test_sweep_seed_determinism(real_inputs):
    doc = ae.load_or_fit_opponents(teams=real_inputs.teams, verbose=False)
    worlds = ae.sample_worlds(doc, real_inputs.teams, 2, seed=17)
    kw = dict(policy_names=["hold", "accumulate"], n_rollouts=5, seed=31,
              verbose=False)
    r1 = ae.run_sweep(real_inputs, worlds, **kw)
    r2 = ae.run_sweep(real_inputs, worlds, **kw)
    assert np.array_equal(r1.first, r2.first)
    assert np.array_equal(r1.pts, r2.pts)
    # the two policies genuinely differ somewhere (the sweep is not inert)
    assert not np.array_equal(r1.pts[0], r1.pts[1])
