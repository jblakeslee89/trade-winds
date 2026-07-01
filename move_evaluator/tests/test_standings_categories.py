"""Tests for the live per-category standings scrape and the YTD+ROS forecast rebase.

Covers the structural fixes:
  1. parse_live_standings now captures the per-category breakdown tables
     ("categories" key) in the same schema as the historical
     standings_{year}.json files, so standings_context works for the
     current season.
  2. save_live_standings writes the historical schema and PRESERVES an
     existing `categories` key instead of clobbering it when the live
     category parse comes back empty.
  3. season_forecast.combine_actual_and_ros rebases team totals on actual
     category values: counting stats add, rate stats recombine via
     components (AVG/ERA/WHIP identities).
  4. compute_forecast_standings splits roto points on ties (CBS rule),
     conserving total points per category.
"""

import json
import sys
from pathlib import Path

import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scrape_standings as ss             # noqa: E402
import season_forecast as sf              # noqa: E402


# ---------------------------------------------------------------------------
# 1. Live category-breakdown parser
# ---------------------------------------------------------------------------

_LIVE_HTML = """
<html><body>
<table>
  <tr><th>Rank</th><th>Team</th><th>Batting</th><th>Pitching</th><th>Total</th><th>Dif</th><th>Behind</th></tr>
  <tr><td>1</td><td>Trade Winds</td><td>41.0</td><td>44.0</td><td>85.0</td><td>0.0</td><td>-</td></tr>
  <tr><td>2</td><td>Stompers</td><td>40.0</td><td>42.5</td><td>82.5</td><td>2.5</td><td>2.5</td></tr>
</table>
<table>
  <tr><td>
    <table>
      <tr><td colspan="4">Batting Breakdown</td></tr>
      <tr><td>Team</td><td>BA</td><td>Pts</td><td>Dif</td></tr>
      <tr><td>Trade Winds</td><td>.2651</td><td>2.0</td><td>0.0</td></tr>
      <tr><td>Stompers</td><td>.2590</td><td>1.0</td><td>0.0</td></tr>
      <tr><td>Team</td><td>HR</td><td>Pts</td><td>Dif</td></tr>
      <tr><td>Stompers</td><td>147</td><td>2.0</td><td>0.0</td></tr>
      <tr><td>Trade Winds</td><td>132</td><td>1.0</td><td>0.0</td></tr>
    </table>
  </td></tr>
  <tr><td>
    <table>
      <tr><td colspan="4">Pitching Breakdown</td></tr>
      <tr><td>Team</td><td>ERA</td><td>Pts</td><td>Dif</td></tr>
      <tr><td>Trade Winds</td><td>3.352</td><td>2.0</td><td>0.0</td></tr>
      <tr><td>Stompers</td><td>3.370</td><td>1.0</td><td>0.0</td></tr>
      <tr><td>Team</td><td>S</td><td>Pts</td><td>Dif</td></tr>
      <tr><td>Stompers</td><td>52</td><td>2.0</td><td>0.0</td></tr>
      <tr><td>Trade Winds</td><td>36</td><td>1.0</td><td>0.0</td></tr>
    </table>
  </td></tr>
</table>
</body></html>
"""


class TestParseLiveCategories:
    def test_overall_and_categories_parsed(self):
        parsed = ss.parse_live_standings(_LIVE_HTML)
        assert parsed["num_teams"] == 2
        assert parsed["standings"][0]["team"] == "Trade Winds"
        assert parsed["standings"][0]["total_pts"] == 85.0
        cats = parsed["categories"]
        assert set(cats.keys()) == {"BA", "HR", "ERA", "S"}

    def test_category_rows_best_first_pairs(self):
        cats = ss.parse_live_standings(_LIVE_HTML)["categories"]
        # Schema: list of [team, value] pairs, page (best-first) order
        assert cats["BA"] == [["Trade Winds", 0.2651], ["Stompers", 0.2590]]
        assert cats["HR"] == [["Stompers", 147.0], ["Trade Winds", 132.0]]
        assert cats["ERA"][0] == ["Trade Winds", 3.352]
        assert cats["S"] == [["Stompers", 52.0], ["Trade Winds", 36.0]]

    def test_no_breakdown_yields_empty_categories(self):
        html = "<table><tr><th>Rank</th><th>Team</th><th>Batting</th><th>Pitching</th><th>Total</th></tr>" \
               "<tr><td>1</td><td>Trade Winds</td><td>41.0</td><td>44.0</td><td>85.0</td></tr></table>"
        parsed = ss.parse_live_standings(html)
        assert parsed["num_teams"] == 1
        assert parsed["categories"] == {}

    def test_standings_context_consumes_parsed_categories(self):
        """The parsed schema must satisfy standings_context._get_category_rows."""
        from standings_context import get_category_position
        parsed = ss.parse_live_standings(_LIVE_HTML)
        doc = {"year": 2026, "categories": parsed["categories"]}
        pos = get_category_position("Trade Winds", "hr", doc)
        assert pos is not None
        assert pos.current_rank == 2
        assert pos.current_value == 132.0
        pos = get_category_position("Trade Winds", "sv", doc)  # CBS "S" -> internal "sv"
        assert pos is not None and pos.current_rank == 2


# ---------------------------------------------------------------------------
# 2. save_live_standings: schema + categories preservation
# ---------------------------------------------------------------------------

class TestSaveLiveStandings:
    def _base_parsed(self, categories):
        return {
            "standings": [{"rank": 1, "team": "Trade Winds", "batting_pts": 41.0,
                           "pitching_pts": 44.0, "total_pts": 85.0}],
            "by_team": {"Trade Winds": {"rank": 1, "points": 85.0,
                                        "batting_pts": 41.0, "pitching_pts": 44.0}},
            "num_teams": 1,
            "categories": categories,
        }

    def test_writes_historical_schema(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ss, "LEAGUE_HISTORY_DIR", tmp_path)
        cats = {"HR": [["Trade Winds", 132.0]]}
        out = ss.save_live_standings(self._base_parsed(cats), 2026)
        doc = json.loads(out.read_text())
        assert doc["year"] == 2026
        assert doc["num_teams"] == 1
        assert doc["categories"] == cats
        assert "standings" in doc and "by_team" in doc

    def test_preserves_existing_categories_on_empty_parse(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ss, "LEAGUE_HISTORY_DIR", tmp_path)
        old_cats = {"HR": [["Trade Winds", 130.0]], "SB": [["Trade Winds", 90.0]]}
        (tmp_path / "standings_2026.json").write_text(json.dumps(
            {"year": 2026, "num_teams": 1, "standings": [], "categories": old_cats}))
        out = ss.save_live_standings(self._base_parsed({}), 2026)
        doc = json.loads(out.read_text())
        # Overall data refreshed, categories preserved from the old file
        assert doc["standings"][0]["total_pts"] == 85.0
        assert doc["categories"] == old_cats

    def test_fresh_categories_overwrite_old(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ss, "LEAGUE_HISTORY_DIR", tmp_path)
        (tmp_path / "standings_2026.json").write_text(json.dumps(
            {"year": 2026, "categories": {"HR": [["Trade Winds", 100.0]]}}))
        new_cats = {"HR": [["Trade Winds", 132.0]]}
        out = ss.save_live_standings(self._base_parsed(new_cats), 2026)
        assert json.loads(out.read_text())["categories"] == new_cats


# ---------------------------------------------------------------------------
# 3. YTD+ROS recombination math (component identities)
# ---------------------------------------------------------------------------

def _ros_line(**over):
    base = {
        "hr": 20.0, "rbi": 60.0, "r": 70.0, "sb": 10.0,
        "w": 8.0, "k": 120.0, "sv": 5.0,
        "_ab": 1000.0, "_h": 260.0,          # ROS AVG .260
        "_ip": 300.0, "_er": 100.0,          # ROS ERA 3.00
        "_whip_ip": 360.0,                   # ROS WHIP 1.20
        "_n_hit": 14, "_n_pit": 9,
    }
    base.update(over)
    return base


def _actual_line(**over):
    base = {
        "hr": 30.0, "rbi": 80.0, "r": 90.0, "sb": 15.0,
        "w": 10.0, "k": 150.0, "sv": 12.0,
        "avg": 0.280, "era": 4.00, "whip": 1.30,
    }
    base.update(over)
    return base


class TestCombineActualAndRos:
    def test_counting_stats_add(self):
        combined = sf.combine_actual_and_ros(
            {"Trade Winds": _actual_line()}, {"Trade Winds": _ros_line()}, 0.5)
        tw = combined["Trade Winds"]
        assert tw["hr"] == 50.0
        assert tw["rbi"] == 140.0
        assert tw["r"] == 160.0
        assert tw["sb"] == 25.0
        assert tw["w"] == 18.0
        assert tw["k"] == 270.0
        assert tw["sv"] == 17.0

    def test_rate_component_identities_at_half_season(self):
        """At f = 0.5, act_AB == ros_AB and act_IP == ros_IP exactly, so the
        combined rates must equal the exact component-weighted values."""
        f = 0.5
        combined = sf.combine_actual_and_ros(
            {"Trade Winds": _actual_line()}, {"Trade Winds": _ros_line()}, f)
        tw = combined["Trade Winds"]
        # act_AB = 1000, act_H = .280 * 1000 = 280; total AVG = 540/2000 = .270
        assert tw["avg"] == pytest.approx((0.280 * 1000 + 260) / 2000, abs=1e-4)
        # act_IP = 300, act_ER = 4.00*300/9; ERA = 9*(133.33+100)/600 = 3.50
        assert tw["era"] == pytest.approx(
            9 * (4.00 * 300 / 9 + 100) / 600, abs=1e-3)
        # WHIP = (1.30*300 + 360)/600 = 1.25
        assert tw["whip"] == pytest.approx((1.30 * 300 + 360) / 600, abs=1e-3)

    def test_rate_invariance_when_actual_equals_ros(self):
        """If the actual rate equals the ROS rate, the blend must return that
        rate regardless of the elapsed fraction (weights cancel)."""
        actual = _actual_line(avg=0.260, era=3.00, whip=1.20)
        for f in (0.2, 0.5, 0.8):
            tw = sf.combine_actual_and_ros(
                {"Trade Winds": actual}, {"Trade Winds": _ros_line()}, f)["Trade Winds"]
            assert tw["avg"] == pytest.approx(0.260, abs=1e-4)
            assert tw["era"] == pytest.approx(3.00, abs=1e-3)
            assert tw["whip"] == pytest.approx(1.20, abs=1e-3)

    def test_elapsed_fraction_shifts_rate_weight(self):
        """Later in the season, the actual rate should dominate the blend."""
        early = sf.combine_actual_and_ros(
            {"T": _actual_line()}, {"T": _ros_line()}, 0.2)["T"]
        late = sf.combine_actual_and_ros(
            {"T": _actual_line()}, {"T": _ros_line()}, 0.8)["T"]
        # actual ERA (4.00) is worse than ROS ERA (3.00): late blend sits closer to 4.00
        assert late["era"] > early["era"]
        assert late["avg"] > early["avg"]      # actual AVG .280 > ROS .260

    def test_team_name_matching_is_case_insensitive(self):
        combined = sf.combine_actual_and_ros(
            {"TRADE WINDS  ": _actual_line()}, {"Trade Winds": _ros_line()}, 0.5)
        assert combined is not None and "Trade Winds" in combined

    def test_unmatched_team_returns_none(self):
        with pytest.warns(UserWarning):
            combined = sf.combine_actual_and_ros(
                {"Someone Else": _actual_line()}, {"Trade Winds": _ros_line()}, 0.5)
        assert combined is None


class TestLoadActualTeamCategories:
    def test_loads_complete_teams_only(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sf, "HISTORY_DIR", tmp_path)
        cats = {cbs: [["Trade Winds", 10.0]] for cbs in
                ("BA", "HR", "R", "RBI", "SB", "ERA", "WHIP", "W", "K", "S")}
        cats["HR"].append(["Partial Team", 5.0])  # only 1 of 10 cats
        (tmp_path / "standings_2026.json").write_text(json.dumps(
            {"year": 2026, "categories": cats}))
        out = sf.load_actual_team_categories(2026)
        assert set(out.keys()) == {"Trade Winds"}
        assert out["Trade Winds"]["sv"] == 10.0   # CBS "S" mapped to internal "sv"
        assert out["Trade Winds"]["avg"] == 10.0  # CBS "BA" mapped to internal "avg"

    def test_missing_categories_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sf, "HISTORY_DIR", tmp_path)
        (tmp_path / "standings_2026.json").write_text(json.dumps(
            {"year": 2026, "standings": [], "by_team": {}, "num_teams": 12}))
        assert sf.load_actual_team_categories(2026) is None

    def test_missing_file_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sf, "HISTORY_DIR", tmp_path)
        assert sf.load_actual_team_categories(2026) is None


# ---------------------------------------------------------------------------
# 4. Roto tie handling: points split on ties
# ---------------------------------------------------------------------------

class TestTieHandling:
    def _stats(self, hr_values):
        """Three teams identical everywhere except HR."""
        teams = {}
        for i, hr in enumerate(hr_values):
            teams[f"Team{i}"] = {
                "hr": hr, "rbi": 100.0 + i, "r": 100.0 + i, "sb": 10.0 + i,
                "avg": 0.250 + i / 1000, "era": 4.00 - i / 100,
                "whip": 1.30 - i / 100, "w": 50.0 + i, "k": 800.0 + i,
                "sv": 30.0 + i,
            }
        return teams

    def test_tied_teams_split_points(self):
        df = sf.compute_forecast_standings(self._stats([100.0, 100.0, 120.0]), {})
        hr_pts = dict(zip(df["team"], df["hr_rank"]))
        # Two teams tied for last: (1 + 2) / 2 = 1.5 points each; best gets 3
        assert hr_pts["Team0"] == 1.5
        assert hr_pts["Team1"] == 1.5
        assert hr_pts["Team2"] == 3.0

    def test_points_conserved_per_category(self):
        n = 3
        df = sf.compute_forecast_standings(self._stats([100.0, 100.0, 120.0]), {})
        expected_per_cat = n * (n + 1) / 2
        for cat in ("hr", "rbi", "era", "whip", "sv"):
            assert df[f"{cat}_rank"].sum() == pytest.approx(expected_per_cat)
        # Total across the board: 10 categories x n(n+1)/2
        assert df["total_points"].sum() == pytest.approx(10 * expected_per_cat)

    def test_inverse_cats_tie_split(self):
        stats = self._stats([100.0, 110.0, 120.0])
        for t in ("Team0", "Team1"):
            stats[t]["era"] = 3.50   # tie in ERA (lower is better)
        df = sf.compute_forecast_standings(stats, {})
        era_pts = dict(zip(df["team"], df["era_rank"]))
        # Team2 has era 3.98 (worst) -> 1 pt; Team0/Team1 tie for best -> 2.5 each
        assert era_pts["Team0"] == 2.5
        assert era_pts["Team1"] == 2.5
        assert era_pts["Team2"] == 1.0
