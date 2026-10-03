"""Season rollover and the 2027 draft changes from the 2026 audit.

Covers: league_config calendar and current_year(), the draft value shrink and
room-price forecast, saves realization, the draft tracker's atomic save,
progress, reconcile and CSV export, the playing-time rescale (AB scaled with
H, consistent volume when the clip binds), metadata coalescing across
projection systems, and the SD-based SGP denominators with a self-invalidating
cache.
"""

import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import draft_tracker
import draft_values
import league_config as L
import projections
import sgp_engine


# ---------------------------------------------------------------------------
# league_config
# ---------------------------------------------------------------------------

def test_current_year_rolls_on_january_first():
    assert L.current_year(date(2026, 10, 3)) == 2026
    assert L.current_year(date(2026, 12, 31)) == 2026
    assert L.current_year(date(2027, 1, 1)) == 2027


def test_unconfigured_future_year_falls_back_to_latest():
    latest = max(L.list_configured_years())
    assert L.current_year(date(latest + 3, 6, 1)) == latest


def test_2027_season_window_and_draft():
    start, end = L.season_dates(2027)
    assert start == date(2027, 3, 25)
    assert end == date(2027, 9, 26)
    cfg = L.get_league_config(2027)
    assert cfg.draft_date == date(2027, 3, 27)
    assert cfg.draft_budget == 260
    assert len(cfg.fantasy_teams) == cfg.n_teams == 12
    assert L.MY_TEAM in cfg.fantasy_teams


def test_season_fraction_clamps_and_moves():
    assert L.season_fraction_elapsed(2027, date(2027, 1, 15)) == 0.0
    assert L.season_fraction_elapsed(2027, date(2027, 10, 15)) == 1.0
    mid = L.season_fraction_elapsed(2027, date(2027, 6, 25))
    assert 0.45 < mid < 0.55
    assert L.season_fraction_remaining(2027, date(2027, 6, 25)) == pytest.approx(1 - mid)


def test_team_lists_by_year():
    assert "White Knights" in L.fantasy_teams(2025)
    assert "White Knights" not in L.fantasy_teams(2026)


# ---------------------------------------------------------------------------
# draft_values
# ---------------------------------------------------------------------------

def _pool(raw):
    return pd.DataFrame({"raw_dollar": raw, "dollar_value": raw,
                         "side": "batting", "player_name": [f"p{i}" for i in range(len(raw))]})


def test_shrink_preserves_pool_and_compresses():
    raw = [45.0, 30.0, 15.0, 5.0, 1.0, 0.0]
    out = draft_values._shrink_dollars(_pool(raw), pool_dollars=96.0, k=0.75)
    valued = out["raw_dollar"] > 0
    assert out.loc[valued, "dollar_value"].sum() == pytest.approx(sum(r for r in raw if r > 0))
    assert out["dollar_value"].iloc[0] < 45.0          # star comes down
    assert out["dollar_value"].iloc[3] > 5.0           # cheap player goes up
    assert out["dollar_value"].iloc[-1] == 0.0         # sub-replacement stays at 0
    assert list(out["dollar_value"]) == sorted(out["dollar_value"], reverse=True)


def test_shrink_k_one_is_noop():
    raw = [45.0, 30.0, 1.0]
    out = draft_values._shrink_dollars(_pool(raw), 76.0, k=1.0)
    assert list(out["dollar_value"]) == raw


def test_forecast_bands_sum_to_pools():
    n_hit, n_pit = 120, 60
    df = pd.DataFrame({
        "player_name": [f"h{i}" for i in range(n_hit)] + [f"p{i}" for i in range(n_pit)],
        "side": ["batting"] * n_hit + ["pitching"] * n_pit,
        "raw_dollar": list(np.linspace(40, 1, n_hit)) + list(np.linspace(30, 1, n_pit)),
    })
    out = draft_values._add_forecast_values(df.copy(), hit_pool=2000.0, pit_pool=1000.0)
    hit = out[out.side == "batting"]
    assert hit["forecast_value"].sum() == pytest.approx(2000.0, rel=0.01)
    assert out[out.side == "pitching"]["forecast_value"].sum() == pytest.approx(1000.0, rel=0.01)
    # Top-30 hitters priced above their raw value relative to ranks 61-100
    ratio = hit["forecast_value"] / hit["raw_dollar"]
    assert ratio.iloc[:30].mean() > ratio.iloc[60:100].mean()


def test_saves_count_at_realization_rate(monkeypatch):
    seen = []

    def fake_sgp(rec, denoms, side):
        seen.append(rec.get("sv"))
        return {"total_sgp": 0.0}

    monkeypatch.setattr(draft_values, "compute_player_sgp", fake_sgp)
    proj = pd.DataFrame({"player_name": ["Closer"], "sv": [30.0], "ip": [60.0],
                         "gs": [0], "g": [60], "position": ["RP"]})
    draft_values._compute_sgp_rows(proj, {}, "pitching")
    assert seen == [pytest.approx(30.0 * draft_values.SAVES_REALIZATION)]


# ---------------------------------------------------------------------------
# draft_tracker
# ---------------------------------------------------------------------------

def _values():
    return pd.DataFrame({
        "player_name": ["Aaron Judge", "Tarik Skubal", "Bobby Witt Jr."],
        "side": ["batting", "pitching", "batting"],
        "position": ["OF", "SP", "SS"],
        "dollar_value": [32.0, 33.0, 30.0],
    })


def test_tracker_uses_config_teams_and_temp_dir(tmp_path):
    t = draft_tracker.DraftTracker(year=2027, values_df=_values(), log_dir=tmp_path)
    assert set(t.teams) == set(L.fantasy_teams(2027))
    t.draft_player("Aaron Judge", "Trade Winds", 40)
    assert (tmp_path / "draft_2027.json").exists()
    assert t.progress() == "1 of 276 recorded"


def test_tracker_save_is_atomic_with_backup(tmp_path):
    t = draft_tracker.DraftTracker(year=2027, values_df=_values(), log_dir=tmp_path)
    t.draft_player("Aaron Judge", "Trade Winds", 40)
    t.draft_player("Tarik Skubal", "Gems", 35)
    data = json.loads((tmp_path / "draft_2027.json").read_text())
    backup = json.loads((tmp_path / "draft_2027.json.bak").read_text())
    assert len(data["picks"]) == 2 and len(backup["picks"]) == 1
    assert not (tmp_path / "draft_2027.json.tmp").exists()


def test_reconcile_flags_incomplete_and_unknown(tmp_path):
    t = draft_tracker.DraftTracker(year=2027, values_df=_values(), log_dir=tmp_path)
    t.draft_player("Aaron Judge", "Trade Winds", 40)
    t.picks.append(draft_tracker.DraftPick(99, "Nobody", "", "White Knights", 5))
    problems = t.reconcile()
    assert any("Trade Winds: 1 of 23" in p for p in problems)
    assert any("White Knights" in p for p in problems)


def test_export_csv_matches_history_schema(tmp_path):
    t = draft_tracker.DraftTracker(year=2027, values_df=_values(), log_dir=tmp_path)
    t.draft_player("Aaron Judge", "Trade Winds", 40)
    t.draft_player("Tarik Skubal", "Gems", 35)
    out = pd.read_csv(t.export_csv())
    assert list(out.columns) == ["position", "team", "price", "player_name", "side"]
    assert out.loc[out.player_name == "Tarik Skubal", "position"].item() == "P"


def test_budget_guard_blocks_overspend(tmp_path):
    t = draft_tracker.DraftTracker(year=2027, values_df=_values(), log_dir=tmp_path)
    with pytest.raises(ValueError):
        t.draft_player("Aaron Judge", "Trade Winds", 260)   # must keep $1 x 22 slots


# ---------------------------------------------------------------------------
# projections: playing-time rescale and metadata
# ---------------------------------------------------------------------------

def test_pa_rescale_scales_ab_with_hits():
    blended = pd.DataFrame({"player_id": ["1"], "pa": [600], "ab": [540], "h": [162],
                            "hr": [30], "rbi": [90], "r": [90], "sb": [10],
                            "bb": [50], "so": [120], "avg": [0.300]})
    target = pd.DataFrame({"player_id": ["1"], "pa": [540]})
    out = projections.apply_pa_adjustment(blended, depth_charts=target)
    row = out.iloc[0]
    assert row["pa"] == 540
    assert row["h"] / row["ab"] == pytest.approx(0.300, abs=0.002)


def test_pa_rescale_keeps_volume_consistent_when_clipped():
    blended = pd.DataFrame({"player_id": ["1"], "pa": [100], "ab": [90], "h": [27],
                            "hr": [5], "rbi": [15], "r": [15], "sb": [2],
                            "bb": [8], "so": [25], "avg": [0.300]})
    target = pd.DataFrame({"player_id": ["1"], "pa": [600]})   # 6x, clipped to 2x
    row = projections.apply_pa_adjustment(blended, depth_charts=target).iloc[0]
    assert row["pa"] == 200
    assert row["hr"] == 10


def test_coalesce_meta_fills_from_lower_weight_system():
    loaded = {
        "atc": pd.DataFrame({"player_id": ["1"], "player_name": ["Star"], "team": ["NYY"]}),
        "steamer": pd.DataFrame({"player_id": ["1", "2"], "player_name": ["Star", "Callup"],
                                 "team": ["NYY", "PIT"]}),
    }
    meta = projections._coalesce_meta(loaded, {"atc": 0.45, "steamer": 0.35}, "player_id")
    names = dict(zip(meta.player_id, meta.player_name))
    assert names == {"1": "Star", "2": "Callup"}


# ---------------------------------------------------------------------------
# sgp_engine denominators
# ---------------------------------------------------------------------------

def test_sd_gap_denominators_and_cache_invalidation(tmp_path, monkeypatch):
    monkeypatch.setattr(sgp_engine, "HISTORY_DIR", tmp_path)
    rng = np.random.default_rng(0)
    teams = [f"T{i}" for i in range(12)]
    for yr in (2022, 2023, 2024):
        cats = {}
        for cbs, mu, sd in [("HR", 260, 25), ("SB", 140, 30), ("BA", .252, .006),
                            ("R", 950, 50), ("RBI", 920, 50), ("ERA", 3.9, .3),
                            ("WHIP", 1.24, .04), ("W", 78, 9), ("K", 1250, 120), ("S", 50, 20)]:
            vals = sorted(rng.normal(mu, sd, 12), reverse=True)
            cats[cbs] = [[t, float(v)] for t, v in zip(teams, vals)]
        (tmp_path / f"standings_{yr}.json").write_text(json.dumps({"year": yr, "categories": cats}))

    d = sgp_engine.load_or_compute_denominators()
    cache = json.loads((tmp_path / "sgp_denominators.json").read_text())
    assert cache["method"] == "sd_gap"
    assert cache["source_years"] == [2023, 2024]          # 2022 excluded
    assert 5 < d["hr"] < 12                              # ~25 SD x 0.296

    # A stale cache from another method or year set is rebuilt, not trusted.
    cache["source_years"] = [2021, 2022]
    cache["denominators"]["hr"] = 999.0
    (tmp_path / "sgp_denominators.json").write_text(json.dumps(cache))
    d2 = sgp_engine.load_or_compute_denominators()
    assert d2["hr"] == pytest.approx(d["hr"])
