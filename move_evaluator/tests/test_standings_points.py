"""Tests for standings_points.py, the marginal-standings-points scoring core.

Synthetic 4-team league (3 fixed opponents) with hand-computable totals:
  (a) an add that flips one category rank scores +1.0 marginal point
  (b) an add in a category where the team is locked (huge gaps both ways)
      scores 0.0 even with big SGP
  (c) a 2-for-1 trade scored WITH replacement fill beats the same trade
      scored without the fill
  (d) strategy.py's behaviour is unchanged after the refactor (its helpers
      are the extracted functions, and category_leverage still produces
      correct output from an injected standings frame)
  (e) tie splitting follows the CBS rule (tied teams split points evenly)
"""

import sys
from pathlib import Path

import pandas as pd
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import standings_points as sp             # noqa: E402
import strategy                            # noqa: E402


# ---------------------------------------------------------------------------
# Synthetic league helpers
# ---------------------------------------------------------------------------

def _hitter(name, sgp, hr=0, rbi=0, r=0, sb=0, h=0, ab=0):
    return {"_name": name, "_sgp": sgp, "hr": hr, "rbi": rbi, "r": r,
            "sb": sb, "h": h, "ab": ab}


def _pitcher(name, sgp, w=0, k=0, sv=0, ip=0, er=0, whip=0.0):
    return {"_name": name, "_sgp": sgp, "w": w, "k": k, "sv": sv,
            "ip": ip, "er": er, "whip": whip}


def _locked_others():
    """Opponent category values with huge gaps everywhere except HR.

    Team baseline (see _base_pools): HR 10, RBI 70, R 70, SB 10, AVG .225,
    W 8, K 100, SV 0, ERA 3.6, WHIP 1.2. Every category except HR is placed
    so no realistic single-player swing changes the team's rank.
    """
    return {
        "hr":   [12.0, 8.0, 6.0],           # team at 10 -> 3 pts; +3 HR flips to 4
        "rbi":  [1000.0, 10.0, 5.0],        # locked: 2nd by a mile both ways
        "r":    [1000.0, 10.0, 5.0],
        "sb":   [1000.0, 1.0, 0.0],
        "avg":  [0.900, 0.010, 0.005],
        "w":    [1000.0, 1.0, 0.0],
        "k":    [1000.0, 1.0, 0.0],
        "sv":   [1000.0, 0.0, 0.0],
        "era":  [0.10, 8.00, 9.00],         # inverse: team 3.6 locked at 2nd
        "whip": [0.10, 1.90, 1.95],
    }


def _base_pools():
    """2 hitter slots, 1 pitcher slot; pools exactly fill the slots."""
    pool_hit = [
        _hitter("Hitter A", sgp=5.0, hr=6, rbi=40, r=40, sb=5, h=50, ab=200),
        _hitter("Hitter B", sgp=4.0, hr=4, rbi=30, r=30, sb=5, h=40, ab=200),
    ]
    pool_pit = [
        _pitcher("Pitcher P", sgp=3.0, w=8, k=100, sv=0, ip=100, er=40, whip=1.2),
    ]
    return pool_hit, pool_pit


# ---------------------------------------------------------------------------
# (e) Tie splitting
# ---------------------------------------------------------------------------

class TestTieSplitting:
    def test_no_tie_matches_min_rank(self):
        assert sp.points_tie_split(10.0, [12.0, 8.0, 6.0], "hr") == 3.0
        assert sp.points_min_rank(10.0, [12.0, 8.0, 6.0], "hr") == 3

    def test_two_way_tie_splits_evenly(self):
        # Tied with 1 opponent for 1st of 4: ranks worth 4 and 3 -> 3.5 each
        assert sp.points_tie_split(10.0, [10.0, 8.0, 6.0], "hr") == 3.5
        # min-rank resolves the same tie in the holder's favour
        assert sp.points_min_rank(10.0, [10.0, 8.0, 6.0], "hr") == 4

    def test_three_way_tie(self):
        # Tied with 2 opponents for 1st of 4: (4+3+2)/3 = 3.0 each
        assert sp.points_tie_split(10.0, [10.0, 10.0, 6.0], "hr") == 3.0

    def test_inverse_category_tie(self):
        # ERA: lower is better. Tied for 1st of 4 -> 3.5
        assert sp.points_tie_split(3.60, [3.60, 4.00, 5.00], "era") == 3.5

    def test_tie_split_conserves_points(self):
        # Two tied teams' split points sum to what the two ranks are worth.
        vals = [10.0, 10.0, 8.0, 6.0]
        total = sum(
            sp.points_tie_split(v, vals[:i] + vals[i + 1:], "hr")
            for i, v in enumerate(vals)
        )
        assert total == pytest.approx(4 + 3 + 2 + 1)


# ---------------------------------------------------------------------------
# (a) Rank flip = +1.0 marginal point
# ---------------------------------------------------------------------------

class TestRankFlip:
    def test_add_that_flips_one_category_rank(self):
        pool_hit, pool_pit = _base_pools()
        # C displaces B (higher SGP); identical to B except +3 HR.
        # Team HR: 10 -> 13, passing the opponent at 12: exactly +1 point.
        add = _hitter("Hitter C", sgp=4.5, hr=7, rbi=30, r=30, sb=5, h=40, ab=200)
        res = sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=_locked_others(), add_lines=[add],
        )
        assert res.cat_deltas["hr"] == pytest.approx(1.0)
        assert res.delta_pts == pytest.approx(1.0)
        # Every other category unchanged
        for c, d in res.cat_deltas.items():
            if c != "hr":
                assert d == pytest.approx(0.0), c

    def test_drop_that_loses_one_category_rank(self):
        pool_hit, pool_pit = _base_pools()
        # Drop A (6 HR) with no replacement available: HR 10 -> 4, falling
        # below the opponents at 8 and 6: -2 points in HR.
        res = sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=_locked_others(), drop_names=["Hitter A"],
            replacement_fill=False,
        )
        assert res.cat_deltas["hr"] == pytest.approx(-2.0)
        assert res.dropped == ["Hitter A"]


# ---------------------------------------------------------------------------
# (b) Locked category: big SGP, zero marginal points
# ---------------------------------------------------------------------------

class TestLockedCategory:
    def test_big_sgp_in_locked_category_scores_zero(self):
        pool_hit, pool_pit = _base_pools()
        others = _locked_others()
        # Lock HR too: gaps too large to flip in either direction.
        others["hr"] = [100.0, 60.0, 5.0]   # team 10 -> 2 pts, immovable
        # D carries a huge SGP and +30 HR over the hitter he displaces,
        # yet the team stays 3rd in HR (40 < 60) and locked everywhere else.
        add = _hitter("Hitter D", sgp=9.0, hr=34, rbi=30, r=30, sb=5, h=40, ab=200)
        res = sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=others, add_lines=[add],
        )
        assert res.delta_pts == pytest.approx(0.0)
        assert all(d == pytest.approx(0.0) for d in res.cat_deltas.values())


# ---------------------------------------------------------------------------
# (c) 2-for-1 replacement fill
# ---------------------------------------------------------------------------

class TestReplacementFill:
    def _two_for_one(self, replacement_fill):
        pool_hit, pool_pit = _base_pools()
        # Send A and B, receive only E: a net hitter slot opens.
        add = _hitter("Hitter E", sgp=6.0, hr=10, rbi=45, r=45, sb=6, h=55, ab=210)
        fa = [_hitter("Wire F", sgp=2.0, hr=3, rbi=20, r=20, sb=2, h=30, ab=150)]
        return sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=_locked_others(),
            add_lines=[add], drop_names=["Hitter A", "Hitter B"],
            fa_hit=fa, replacement_fill=replacement_fill,
        )

    def test_fill_beats_no_fill(self):
        with_fill = self._two_for_one(replacement_fill=True)
        without   = self._two_for_one(replacement_fill=False)
        assert with_fill.delta_pts > without.delta_pts

    def test_fill_uses_the_wire_player(self):
        res = self._two_for_one(replacement_fill=True)
        assert res.fill_players == ["Wire F"]
        # E alone gives HR 10 (no flip); E + Wire F gives 13 (+1 over the 12)
        assert res.cat_deltas["hr"] == pytest.approx(1.0)

    def test_no_fill_when_slot_is_consumed(self):
        # Add 2, drop 1: the lineup rebuild absorbs it; no wire fill needed.
        pool_hit, pool_pit = _base_pools()
        adds = [
            _hitter("Hitter G", sgp=6.0, hr=8, rbi=40, r=40, sb=5, h=50, ab=200),
            _hitter("Hitter H", sgp=5.5, hr=7, rbi=35, r=35, sb=5, h=45, ab=200),
        ]
        fa = [_hitter("Wire F", sgp=2.0, hr=3, rbi=20, r=20, sb=2, h=30, ab=150)]
        res = sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=_locked_others(),
            add_lines=adds, drop_names=["Hitter B"],
            fa_hit=fa, replacement_fill=True,
        )
        assert res.fill_players == []
        # Best lineup is now G + H (or G + A); pool depth exceeds slots.
        assert len(res.added) == 2

    def test_cross_side_fill(self):
        # Drop the only pitcher, add a hitter: a PITCHER slot opens and the
        # fill must come from the pitcher wire, not the hitter wire.
        pool_hit, pool_pit = _base_pools()
        add = _hitter("Hitter E", sgp=6.0, hr=6, rbi=40, r=40, sb=5, h=50, ab=200)
        fa_pit = [_pitcher("Wire RP", sgp=1.5, w=4, k=60, sv=5, ip=60, er=24, whip=1.2)]
        res = sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=_locked_others(),
            add_lines=[add], drop_names=["Pitcher P"],
            fa_hit=[], fa_pit=fa_pit, replacement_fill=True,
        )
        assert res.fill_players == ["Wire RP"]


# ---------------------------------------------------------------------------
# (d) strategy.py unchanged after the refactor
# ---------------------------------------------------------------------------

class TestStrategyRefactor:
    def test_helpers_are_the_extracted_functions(self):
        assert strategy._points is sp.points_min_rank
        assert strategy._cat_totals is sp.cat_totals
        assert strategy._active_lineup is sp.active_lineup
        assert strategy._rostered_names is sp.rostered_names

    def test_constants_shared(self):
        assert strategy.ALL_CATS == sp.ALL_CATS
        assert strategy.INVERSE_CATS == sp.INVERSE_CATS
        assert strategy.N_TEAMS_POINTS == sp.N_TEAMS_POINTS

    def test_points_semantics_preserved(self):
        # Holder-favour min-rank behaviour, exactly as before the refactor.
        assert strategy._points(10.0, [12.0, 8.0, 6.0], "hr") == 3
        assert strategy._points(10.0, [10.0, 8.0, 6.0], "hr") == 4
        assert strategy._points(3.50, [3.00, 4.00, 5.00], "era") == 3

    def test_cat_totals_identities(self):
        pool_hit, pool_pit = _base_pools()
        tot = strategy._cat_totals(pool_hit, pool_pit)
        assert tot["hr"] == 10
        assert tot["avg"] == pytest.approx(90 / 400)
        assert tot["era"] == pytest.approx(40 / 100 * 9)
        assert tot["whip"] == pytest.approx(1.2)

    def test_category_leverage_from_injected_standings(self):
        # Public API smoke: category_leverage with an injected standings frame
        # (no data files touched) still classifies gaps correctly.
        standings = pd.DataFrame([
            {"team": "T1", **{c: 100.0 for c in sp.ALL_CATS}},
            {"team": "T2", **{c: 90.0 for c in sp.ALL_CATS}},
            {"team": "T3", **{c: 10.0 for c in sp.ALL_CATS}},
        ])
        # Inverse cats: lower is better, so T1 leads with 10 and T2 stays 2nd
        for c in sp.INVERSE_CATS:
            standings[c] = [10.0, 90.0, 100.0]
        rows = strategy.category_leverage(2026, "T2", standings=standings)
        by = {r["cat"]: r for r in rows}
        # Direct cat: T2 at 90 sits 2nd of 3 -> 2 points, 10 behind T1.
        assert by["hr"]["points"] == 2
        assert by["hr"]["gap_up"] == pytest.approx(10.0)
        assert by["hr"]["cushion"] == pytest.approx(80.0)
        # gap_up_norm = 10/90 ~ 0.11 <= 0.12 -> a cheap point: GAINABLE
        assert by["hr"]["klass"] == "GAINABLE"
        # Inverse cat: T2 at 90 with lower-better values 10/90/100 -> 2nd.
        assert by["era"]["points"] == 2


# ---------------------------------------------------------------------------
# Base-point bookkeeping
# ---------------------------------------------------------------------------

class TestBookkeeping:
    def test_base_and_new_points_reported(self):
        pool_hit, pool_pit = _base_pools()
        add = _hitter("Hitter C", sgp=4.5, hr=7, rbi=30, r=30, sb=5, h=40, ab=200)
        res = sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=_locked_others(), add_lines=[add],
        )
        assert res.base_points["hr"] == pytest.approx(3.0)
        assert res.new_points["hr"] == pytest.approx(4.0)
        assert res.added == ["Hitter C"]

    def test_anchor_rebases_the_baseline(self):
        # Anchoring at the forecast row scores the BASE at the anchor value
        # and applies the lineup delta on top. Here the raw lineup HR total
        # (10) would sit 3rd, but the anchored total (11.5) sits within +3 of
        # the leader, so the same +3 HR add flips the rank from the anchored
        # baseline: 11.5 -> 14.5 passes the opponent at 12.
        pool_hit, pool_pit = _base_pools()
        add = _hitter("Hitter C", sgp=4.5, hr=7, rbi=30, r=30, sb=5, h=40, ab=200)
        anchor = {c: v for c, v in sp.cat_totals(pool_hit, pool_pit).items()}
        anchor["hr"] = 11.5
        res = sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=_locked_others(), add_lines=[add],
            anchor_totals=anchor,
        )
        assert res.base_points["hr"] == pytest.approx(3.0)   # 11.5 vs [12, 8, 6]
        assert res.new_points["hr"] == pytest.approx(4.0)    # 14.5 beats 12
        assert res.cat_deltas["hr"] == pytest.approx(1.0)

    def test_drop_name_matching_is_accent_insensitive(self):
        pool_hit, pool_pit = _base_pools()
        pool_hit[0]["_name"] = "José Ramírez"
        res = sp.compute_marginal_points(
            pool_hit, pool_pit, bat_n=2, pit_n=1,
            others_by_cat=_locked_others(),
            drop_names=["jose ramirez"], replacement_fill=False,
        )
        assert res.dropped == ["José Ramírez"]
