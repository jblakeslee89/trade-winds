"""Tests for roster-to-projection player matching (season_forecast).

Covers:
  1. Duplicate-name disambiguation: exact ties resolve to the CBS-team-hint
     row when a hint is given (silent), otherwise to the highest projected
     PA/IP row with a warning; never a silent .iloc[0] coin flip.
  2. Substring fallback: a UNIQUE partial match is accepted; multiple
     candidates mean unmatched (with a warning), not first-row.
  3. Alias map (data/player_aliases.json) short-circuits matching.
  4. Unmatched players propagate through build_team_stat_lines'
     unmatched_out into run_season_forecast-style diagnostics.
  5. The precomputed cleaned-key column (_frame_match_index) matches the old
     per-call df["player_name"].apply(_clean_name) cleaning exactly.
"""

import sys
import warnings
from pathlib import Path

import pandas as pd
import pytest

# Make move_evaluator/ importable regardless of pytest invocation directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import season_forecast as sf              # noqa: E402


# ── Fixture frames ────────────────────────────────────────────────────────────

def _bat_df():
    return pd.DataFrame([
        # Two Max Muncys: the LAD veteran and the ATH infielder.
        {"player_name": "Max Muncy",        "team": "LAD", "pa": 550.0, "ab": 470.0,
         "h": 110.0, "hr": 25.0, "rbi": 70.0, "r": 65.0, "sb": 1.0, "avg": 0.234},
        {"player_name": "Max Muncy",        "team": "ATH", "pa": 480.0, "ab": 430.0,
         "h": 105.0, "hr": 12.0, "rbi": 50.0, "r": 55.0, "sb": 8.0, "avg": 0.244},
        {"player_name": "Bobby Witt Jr.",   "team": "KCR", "pa": 660.0, "ab": 600.0,
         "h": 180.0, "hr": 30.0, "rbi": 95.0, "r": 100.0, "sb": 35.0, "avg": 0.300},
        {"player_name": "José Ramírez", "team": "CLE", "pa": 640.0, "ab": 580.0,
         "h": 160.0, "hr": 32.0, "rbi": 100.0, "r": 90.0, "sb": 30.0, "avg": 0.276},
        # Two same-named prospects for the ambiguous-substring case.
        {"player_name": "Luis Smithers",    "team": "MIA", "pa": 40.0, "ab": 36.0,
         "h": 8.0, "hr": 1.0, "rbi": 4.0, "r": 5.0, "sb": 1.0, "avg": 0.222},
        {"player_name": "Luis Smitherson",  "team": "NYM", "pa": 30.0, "ab": 27.0,
         "h": 6.0, "hr": 0.0, "rbi": 3.0, "r": 3.0, "sb": 0.0, "avg": 0.222},
    ])


def _pit_df():
    return pd.DataFrame([
        # Two Mason Millers: the SDP closer and a KCR farmhand.
        {"player_name": "Mason Miller", "team": "SDP", "ip": 32.0, "er": 8.0,
         "w": 2.0, "k": 55.0, "sv": 20.0, "era": 2.25, "whip": 0.90},
        {"player_name": "Mason Miller", "team": "KCR", "ip": 1.0, "er": 1.0,
         "w": 0.0, "k": 1.0, "sv": 0.0, "era": 9.00, "whip": 2.00},
        {"player_name": "Michael Soroka", "team": "ARI", "ip": 62.0, "er": 28.0,
         "w": 4.0, "k": 60.0, "sv": 0.0, "era": 4.06, "whip": 1.30},
    ])


# ── 1. Duplicate-name disambiguation ─────────────────────────────────────────

class TestDuplicateDisambiguation:
    def test_team_hint_isolates_row_silently(self):
        bat, pit = _bat_df(), _pit_df()
        with warnings.catch_warnings():
            warnings.simplefilter("error")   # any warning fails the test
            row, side = sf._match_player("Max Muncy", bat, pit,
                                         position="2B,3B", mlb_team="ATH")
        assert side == "batting"
        assert row["team"] == "ATH"

    def test_cbs_team_abbreviation_normalized(self):
        # CBS says "SD"; the projection frame says "SDP".
        bat, pit = _bat_df(), _pit_df()
        row, side = sf._match_player("Mason Miller", bat, pit,
                                     position="P", mlb_team="SD")
        assert side == "pitching"
        assert row["team"] == "SDP"

    def test_no_hint_falls_back_to_highest_volume_with_warning(self):
        bat, pit = _bat_df(), _pit_df()
        with pytest.warns(UserWarning, match="Ambiguous player name 'Mason Miller'"):
            row, side = sf._match_player("Mason Miller", bat, pit, position="P")
        assert side == "pitching"
        assert row["team"] == "SDP"          # 32 IP beats 1 IP
        with pytest.warns(UserWarning, match="Ambiguous player name 'Max Muncy'"):
            row, side = sf._match_player("Max Muncy", bat, pit)
        assert side == "batting"
        assert row["team"] == "LAD"          # 550 PA beats 480 PA

    def test_position_hint_selects_pitching_frame_first(self):
        bat, pit = _bat_df(), _pit_df()
        row, side = sf._match_player("Michael Soroka", bat, pit, position="P")
        assert side == "pitching"


# ── 2. Substring fallback ─────────────────────────────────────────────────────

class TestSubstringFallback:
    def test_unique_partial_match_accepted(self):
        # Suffix stripped by CBS: "Bobby Witt" -> "Bobby Witt Jr." (unique).
        bat, pit = _bat_df(), _pit_df()
        row, side = sf._match_player("Bobby Witt", bat, pit)
        assert side == "batting"
        assert row["player_name"] == "Bobby Witt Jr."

    def test_multi_candidate_partial_is_unmatched(self):
        # "Luis Smither" is a prefix of two different projection names; the
        # old code silently returned the first row.
        bat, pit = _bat_df(), _pit_df()
        with pytest.warns(UserWarning, match="treating as UNMATCHED"):
            row, side = sf._match_player("Luis Smither", bat, pit)
        assert row is None
        assert side == ""

    def test_accent_insensitive_exact_match(self):
        bat, pit = _bat_df(), _pit_df()
        row, side = sf._match_player("Jose Ramirez", bat, pit)
        assert side == "batting"
        assert row["team"] == "CLE"


# ── 3. Alias map ──────────────────────────────────────────────────────────────

class TestAliasMap:
    def test_alias_short_circuits_matching(self, tmp_path, monkeypatch):
        alias_file = tmp_path / "player_aliases.json"
        alias_file.write_text(
            '{"_comment": "test", "Mikey Soroka": "Michael Soroka"}')
        monkeypatch.setattr(sf, "ALIAS_PATH", alias_file)
        monkeypatch.setattr(sf, "_ALIAS_CACHE", None)

        bat, pit = _bat_df(), _pit_df()
        # Without the alias this name has no exact or substring match.
        row, side = sf._match_player("Mikey Soroka", bat, pit, position="P")
        assert side == "pitching"
        assert row["player_name"] == "Michael Soroka"

    def test_missing_alias_file_is_empty_map(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sf, "ALIAS_PATH", tmp_path / "nope.json")
        monkeypatch.setattr(sf, "_ALIAS_CACHE", None)
        assert sf.load_player_aliases() == {}

    def test_comment_keys_ignored_and_lookup_cleaned(self, tmp_path, monkeypatch):
        alias_file = tmp_path / "player_aliases.json"
        alias_file.write_text('{"_comment": "x", "J.J. Testman": "JJ Testman"}')
        monkeypatch.setattr(sf, "ALIAS_PATH", alias_file)
        monkeypatch.setattr(sf, "_ALIAS_CACHE", None)
        aliases = sf.load_player_aliases()
        assert "_comment" not in aliases
        assert aliases[sf._clean_name("J.J. Testman")] == "JJ Testman"


# ── 4. Unmatched propagation ─────────────────────────────────────────────────

class TestUnmatchedPropagation:
    def test_build_team_stat_lines_reports_unmatched(self):
        bat, pit = _bat_df(), _pit_df()
        rosters = {
            "Testers": ["Bobby Witt", "Nonexistent Player", "Mason Miller"],
        }
        hints = {
            ("Testers", sf._clean_name("Mason Miller")):
                {"position": "P", "mlb_team": "SD"},
            ("Testers", sf._clean_name("Nonexistent Player")):
                {"position": "OF", "mlb_team": "NYY"},
        }
        unmatched: list = []
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            stats = sf.build_team_stat_lines(
                rosters, bat, pit,
                denominators={c: 1.0 for c in sf.BATTING_CATS + sf.PITCHING_CATS},
                include_injuries=False,
                roster_hints=hints,
                unmatched_out=unmatched,
            )
        assert unmatched == [("Testers", "Nonexistent Player", "batting")]
        # Matched players still aggregate.
        assert stats["Testers"]["_n_hit"] == 1
        assert stats["Testers"]["_n_pit"] == 1

    def test_side_hint(self):
        assert sf._side_hint("Shohei Ohtani (Pitcher)") == "pitching"
        assert sf._side_hint("Shohei Ohtani (Batter)") == "batting"
        assert sf._side_hint("Somebody", "SP") == "pitching"
        assert sf._side_hint("Somebody", "2B,OF") == "batting"
        assert sf._side_hint("Somebody") == "unknown"


# ── 5. Precomputed key column equivalence ────────────────────────────────────

class TestKeyColumnEquivalence:
    def test_cached_keys_match_per_call_cleaning(self):
        for df in (_bat_df(), _pit_df()):
            old = df["player_name"].apply(sf._clean_name)
            keys, exact_index = sf._frame_match_index(df)
            assert list(keys) == list(old)
            # The exact index covers every row exactly once.
            covered = sorted(lbl for lbls in exact_index.values() for lbl in lbls)
            assert covered == sorted(df.index)

    def test_cache_reused_for_same_frame(self):
        df = _bat_df()
        keys1, idx1 = sf._frame_match_index(df)
        keys2, idx2 = sf._frame_match_index(df)
        assert keys1 is keys2
        assert idx1 is idx2

    def test_clean_name_collapses_whitespace_and_accents(self):
        assert sf._clean_name("Hao-Yu  Lee") == "hao-yu lee"
        assert sf._clean_name("José Ramírez") == "jose ramirez"
