"""Tests for the 2026-audit forecast fixes.

  1. Empirical 80% band around current standings (forecast_quality).
  2. Fail loudly on broken inputs (ForecastInputError).
  3. Input date checks (standings scrape vs Steamer ROS file).
  4. No silent fallback to the full-season blend in season.
  5. Rest-of-season bias corrections.
  6. Widened Monte Carlo band.
  7. Snapshot completeness and roster archive.

All inputs are synthetic; every path a test writes is under tmp_path.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import forecast_quality as fq  # noqa: E402
import forecast_snapshot as fs  # noqa: E402
import season_forecast as sf  # noqa: E402


# ---------------------------------------------------------------------------
# Synthetic league
# ---------------------------------------------------------------------------

_TEAMS = ["Trade Winds", "Bombers", "Gems", "Lancers"]


def _rosters(n=23, short=None):
    out = {t: [f"{t} Player {i}" for i in range(n)] for t in _TEAMS}
    if short:
        out[short] = out[short][:5]
    return out


def _ros_line(i, n_matched=23, ab=2400.0, ip=520.0):
    return {
        "hr": 80.0 + 5 * i, "rbi": 280.0 + 10 * i, "r": 300.0 + 10 * i,
        "sb": 40.0 + 4 * i, "avg": 0.260,
        "w": 30.0 + 2 * i, "k": 480.0 + 20 * i, "sv": 20.0 + 5 * i,
        "era": 3.9, "whip": 1.25,
        "_ab": ab, "_ip": ip, "_pa": ab * 1.1,
        "_h": ab * 0.26, "_er": ip * 3.9 / 9, "_whip_ip": ip * 1.25,
        "_n_hit": 14, "_n_pit": 9,
        "_n_rostered": 23, "_n_matched": n_matched,
    }


def _fake_build(empty_team=None, unmatched_team=None):
    def build(rosters, batting_df, pitching_df, **kw):
        out = {}
        for i, (team, players) in enumerate(rosters.items()):
            if team == empty_team:
                out[team] = _ros_line(i, n_matched=0, ab=0.0, ip=0.0)
            else:
                n = 5 if team == unmatched_team else len(players)
                out[team] = _ros_line(i, n_matched=n)
            out[team]["_n_rostered"] = len(players)
        return out
    return build


def _actual_cats(names=_TEAMS):
    return {t: {"hr": 120.0 + i, "rbi": 450.0, "r": 470.0, "sb": 60.0,
                "avg": 0.255, "w": 45.0, "k": 700.0, "sv": 30.0,
                "era": 3.8, "whip": 1.22}
            for i, t in enumerate(names)}


def _write_standings(dirpath: Path, year=2026, scraped_at=None):
    doc = {
        "year": year, "num_teams": len(_TEAMS),
        "standings": [{"rank": i + 1, "team": t, "total_pts": 40.0 - 5 * i}
                      for i, t in enumerate(_TEAMS)],
        "by_team": {t: {"rank": i + 1, "points": 40.0 - 5 * i}
                    for i, t in enumerate(_TEAMS)},
        "categories": {},
    }
    if scraped_at:
        doc["scraped_at"] = scraped_at
    p = dirpath / f"standings_{year}.json"
    p.write_text(json.dumps(doc))
    return p


def _touch(path: Path, when: datetime):
    path.write_text("x")
    ts = when.timestamp()
    os.utime(path, (ts, ts))


@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    """Wire run_season_forecast to synthetic inputs; returns a config helper."""
    import projections

    hist = tmp_path / "league_history"
    hist.mkdir()
    proj = tmp_path / "projections"
    proj.mkdir()
    monkeypatch.setattr(sf, "HISTORY_DIR", hist)
    monkeypatch.setattr(sf, "PROJECTION_DIR", proj)
    monkeypatch.setattr(sf, "DATA_DIR", tmp_path)
    monkeypatch.setattr(sf, "load_roster_hints", lambda year: {})
    monkeypatch.setattr(sf, "_quality_metadata", lambda year, st: {})
    monkeypatch.setattr(projections, "_true_ros_batting", lambda: pd.DataFrame())
    monkeypatch.setattr(projections, "_true_ros_pitching", lambda: pd.DataFrame())

    state = {}

    def configure(now, scraped=None, steamer=None, rosters=None,
                  actual=True, build=None):
        monkeypatch.setattr(sf, "_now", lambda: now)
        _write_standings(hist, scraped_at=scraped.isoformat() if scraped else None)
        if steamer is not None:
            for side in ("batting", "pitching"):
                _touch(proj / f"steamer_ros_{side}.csv", steamer)
        r = rosters or _rosters()
        monkeypatch.setattr(sf, "load_fantasy_rosters", lambda year: r)
        acts = _actual_cats() if actual is True else actual
        monkeypatch.setattr(sf, "load_actual_team_categories", lambda year: acts)
        monkeypatch.setattr(sf, "build_team_stat_lines", build or _fake_build())
        state["rosters"] = r
        return state

    return configure


MID_AUG = datetime(2026, 8, 15, 9, 0)


# ---------------------------------------------------------------------------
# 1. Empirical band
# ---------------------------------------------------------------------------

def test_band_halfwidth_matches_audit_figures():
    assert fq.empirical_band_halfwidth(0.5) == pytest.approx(14.7, abs=0.1)
    assert fq.empirical_band_halfwidth(0.3) == pytest.approx(10.6, abs=0.1)
    assert fq.empirical_band_halfwidth(0.1) == pytest.approx(5.2, abs=0.1)
    assert fq.empirical_band_halfwidth(0.0) == 0.0
    # Clamped outside [0, 1].
    assert fq.empirical_band_halfwidth(1.7) == fq.empirical_band_halfwidth(1.0)
    assert fq.empirical_band_halfwidth(-0.2) == 0.0


def test_band_formula_uses_named_constants():
    r = 0.42
    expected = (fq.EMPIRICAL_BAND_Z80 * fq.EMPIRICAL_RMSE_SCALE
                * r ** fq.EMPIRICAL_RMSE_EXPONENT)
    assert fq.empirical_band_halfwidth(r) == pytest.approx(expected)
    assert (fq.EMPIRICAL_BAND_Z80, fq.EMPIRICAL_RMSE_SCALE,
            fq.EMPIRICAL_RMSE_EXPONENT) == (1.28, 17.9, 0.64)


def test_band_is_centred_on_current_points():
    lo, hi = fq.empirical_band(70.0, 0.3)
    assert (lo + hi) / 2 == pytest.approx(70.0, abs=0.06)
    assert hi - lo == pytest.approx(2 * 10.6, abs=0.2)


def test_standings_band_metadata():
    meta = sf.standings_band_metadata(
        {"A": {"rank": 1, "points": 80.0}, "B": {"rank": 2, "points": None}}, 0.5)
    assert set(meta["teams"]) == {"A"}
    assert meta["teams"]["A"]["low"] == pytest.approx(80.0 - 14.7, abs=0.1)
    assert meta["half_width"] == pytest.approx(14.7, abs=0.1)
    assert meta["coverage"] == 0.80


def test_run_records_band_from_scrape_date(pipeline):
    scraped = datetime(2026, 8, 14, 22, 0)
    pipeline(MID_AUG, scraped=scraped, steamer=scraped)
    st, meta = sf.run_season_forecast(2026, injuries=False)
    band = meta["empirical_band"]
    rem = 1.0 - sf._season_elapsed_fraction(2026, scraped.date())
    assert band["remaining_fraction"] == pytest.approx(rem, abs=1e-4)
    tw = band["teams"]["Trade Winds"]
    assert tw["points"] == 40.0
    assert tw["high"] - tw["low"] == pytest.approx(
        2 * fq.empirical_band_halfwidth(rem), abs=0.2)
    assert meta["current_standings"]["Gems"]["rank"] == 3


# ---------------------------------------------------------------------------
# 2. Fail loudly on bad inputs
# ---------------------------------------------------------------------------

def test_validate_passes_full_rosters():
    rosters = _rosters()
    lines = _fake_build()(rosters, None, None)
    counts = sf.validate_team_lines(lines, rosters)
    assert counts == {t: 23 for t in _TEAMS}


def test_validate_rejects_short_roster():
    rosters = _rosters(short="Bombers")
    lines = _fake_build()(rosters, None, None)
    with pytest.raises(sf.ForecastInputError, match="Bombers: 5 of 5"):
        sf.validate_team_lines(lines, rosters)


def test_validate_rejects_empty_projected_line():
    rosters = _rosters()
    lines = _fake_build()(rosters, None, None)
    lines["Gems"]["_ip"] = 0.0
    with pytest.raises(sf.ForecastInputError, match="Gems: empty projected line"):
        sf.validate_team_lines(lines, rosters)
    # Off-season the empty-line check can be switched off.
    sf.validate_team_lines(lines, rosters, check_empty=False)


def test_validate_rejects_missing_team():
    rosters = _rosters()
    lines = _fake_build()(rosters, None, None)
    del lines["Lancers"]
    with pytest.raises(sf.ForecastInputError, match="Lancers: no stat line"):
        sf.validate_team_lines(lines, rosters)


def test_threshold_is_named_constant():
    assert sf.MIN_MATCHED_PLAYERS == 20
    rosters = _rosters()
    lines = _fake_build(unmatched_team="Gems")(rosters, None, None)
    sf.validate_team_lines(lines, rosters, min_matched=5)
    with pytest.raises(sf.ForecastInputError):
        sf.validate_team_lines(lines, rosters, min_matched=6)


def test_combine_raises_instead_of_sentinels():
    ros = {"A": _ros_line(0, ab=0.0, ip=0.0)}
    with pytest.raises(sf.ForecastInputError, match="empty rest-of-season line"):
        sf.combine_actual_and_ros(_actual_cats(["A"]), ros, 0.5)


def test_run_raises_on_empty_roster_scrape(pipeline):
    """The 3 Aug 2026 failure: one team's scrape came back empty."""
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG,
             rosters=_rosters(short="Bombers"))
    with pytest.raises(sf.ForecastInputError, match="Bombers"):
        sf.run_season_forecast(2026, injuries=False)


def test_run_raises_on_empty_line(pipeline):
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG,
             build=_fake_build(empty_team="Lancers"))
    with pytest.raises(sf.ForecastInputError, match="Lancers"):
        sf.run_season_forecast(2026, injuries=False)


# ---------------------------------------------------------------------------
# 3. Input date checks
# ---------------------------------------------------------------------------

def test_dates_ok_when_fresh_and_aligned():
    now = MID_AUG
    rep = sf.check_input_dates(2026, datetime(2026, 8, 15, 6), datetime(2026, 8, 15, 5), now)
    assert rep["ok"] and rep["warnings"] == []
    assert rep["standings_age_hours"] == 3.0
    assert rep["steamer_ros_age_hours"] == 4.0
    assert rep["skew_hours"] == 1.0
    assert rep["in_season"] is True


def test_dates_flag_skew_over_24h():
    rep = sf.check_input_dates(2026, datetime(2026, 8, 15, 6),
                               datetime(2026, 8, 14, 1), MID_AUG)
    assert not rep["ok"]
    assert any("apart" in w for w in rep["warnings"])


def test_dates_flag_age_over_48h():
    old = datetime(2026, 8, 12, 6)
    rep = sf.check_input_dates(2026, old, old, MID_AUG)
    assert not rep["ok"]
    assert sum("old" in w for w in rep["warnings"]) == 2


def test_dates_flag_missing_inputs_in_season():
    rep = sf.check_input_dates(2026, None, None, MID_AUG)
    assert not rep["ok"]
    assert len(rep["warnings"]) == 2


def test_dates_never_block_off_season():
    old = datetime(2026, 9, 20)
    rep = sf.check_input_dates(2026, old, datetime(2026, 9, 1), datetime(2026, 10, 3))
    assert rep["ok"] and rep["in_season"] is False
    assert rep["standings_age_hours"] > 48


def test_standings_time_prefers_json_key_then_mtime(monkeypatch, tmp_path):
    monkeypatch.setattr(sf, "HISTORY_DIR", tmp_path)
    assert sf.standings_scraped_at(2026) == (None, "missing")
    p = _write_standings(tmp_path, scraped_at="2026-08-14T21:30:00")
    ts, src = sf.standings_scraped_at(2026)
    assert (ts, src) == (datetime(2026, 8, 14, 21, 30), "scraped_at")
    p.write_text(json.dumps({"year": 2026}))
    when = datetime(2026, 8, 10, 12, 0)
    os.utime(p, (when.timestamp(), when.timestamp()))
    ts, src = sf.standings_scraped_at(2026)
    assert src == "mtime" and ts == when


def test_steamer_time_is_oldest_file(monkeypatch, tmp_path):
    monkeypatch.setattr(sf, "PROJECTION_DIR", tmp_path)
    assert sf.steamer_ros_time() is None
    _touch(tmp_path / "steamer_ros_batting.csv", datetime(2026, 8, 14, 10))
    _touch(tmp_path / "steamer_ros_pitching.csv", datetime(2026, 8, 13, 10))
    _touch(tmp_path / "zipsdc_ros_batting.csv", datetime(2026, 8, 1, 10))
    assert sf.steamer_ros_time() == datetime(2026, 8, 13, 10)


def test_run_uses_scrape_date_for_elapsed_and_records_dates(pipeline):
    scraped = datetime(2026, 8, 10, 22, 0)
    pipeline(MID_AUG, scraped=scraped, steamer=datetime(2026, 8, 14, 9))
    st, meta = sf.run_season_forecast(2026, injuries=False)
    assert meta["mode"] == "ytd+ros"
    assert meta["as_of"] == "2026-08-10"
    assert meta["season_elapsed_fraction"] == pytest.approx(
        sf._season_elapsed_fraction(2026, scraped.date()), abs=1e-3)
    dates = meta["input_dates"]
    assert dates["standings_time_source"] == "scraped_at"
    assert not dates["ok"]          # 4.5 days old and 3.5 days apart
    assert meta["roster_counts"]["Gems"] == {"rostered": 23, "matched": 23}


# ---------------------------------------------------------------------------
# 4. No silent fallback in season
# ---------------------------------------------------------------------------

def test_in_season_missing_actuals_raises(pipeline):
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG, actual=None)
    with pytest.raises(sf.ForecastInputError, match="category actuals"):
        sf.run_season_forecast(2026, injuries=False)


def test_in_season_team_name_mismatch_raises(pipeline):
    acts = _actual_cats(["Trade Winds", "Bombers", "Gems", "Lancers FC"])
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG, actual=acts)
    with pytest.raises(sf.ForecastInputError, match="did not match"):
        sf.run_season_forecast(2026, injuries=False)


def test_in_season_ros_load_failure_raises(pipeline, monkeypatch):
    import projections

    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG)

    def boom():
        raise OSError("ros file unreadable")
    monkeypatch.setattr(projections, "_true_ros_batting", boom)
    with pytest.raises(sf.ForecastInputError, match="ros file unreadable"):
        sf.run_season_forecast(2026, injuries=False)


def test_preseason_falls_back_to_blend(pipeline, monkeypatch):
    import projections

    pre = datetime(2026, 3, 20, 9)
    pipeline(pre, scraped=pre, steamer=pre, actual=None)
    monkeypatch.setattr(projections, "get_season_blended_batting",
                        lambda **kw: pd.DataFrame())
    monkeypatch.setattr(projections, "get_season_blended_pitching",
                        lambda **kw: pd.DataFrame())
    st, meta = sf.run_season_forecast(2026, injuries=False)
    assert meta["mode"] == "full_season_blend"
    assert meta["ros_bias_correction"]["enabled"] is False


def test_opening_week_still_allows_fallback(pipeline, monkeypatch):
    import projections

    day3 = datetime(2026, 3, 29, 9)
    pipeline(day3, scraped=day3, steamer=day3, actual=None)
    monkeypatch.setattr(projections, "get_season_blended_batting",
                        lambda **kw: pd.DataFrame())
    monkeypatch.setattr(projections, "get_season_blended_pitching",
                        lambda **kw: pd.DataFrame())
    _, meta = sf.run_season_forecast(2026, injuries=False)
    assert meta["mode"] == "full_season_blend"


# ---------------------------------------------------------------------------
# 5. Rest-of-season bias corrections
# ---------------------------------------------------------------------------

def test_bias_factors_are_named_and_documented():
    assert sf.ROS_BIAS_CORRECTION == {"hr": 0.96, "r": 0.96, "rbi": 0.96,
                                      "sb": 0.93, "sv": 1.15}
    assert sf.ROS_BIAS_CORRECTION_ENABLED is True


def test_bias_scales_ros_counting_stats_only():
    line = _ros_line(0)
    line["_var_hr"] = 100.0
    line["_inj_players"] = [{"p": 0.1, "hr": 10.0, "sv": 4.0, "grp": "x"}]
    out = sf.apply_ros_bias_correction({"A": line})["A"]
    assert out["hr"] == pytest.approx(80.0 * 0.96, abs=0.05)
    assert out["sb"] == pytest.approx(40.0 * 0.93, abs=0.05)
    assert out["sv"] == pytest.approx(20.0 * 1.15, abs=0.05)
    for untouched in ("w", "k", "avg", "era", "whip", "_ab", "_ip", "_h"):
        assert out[untouched] == line[untouched]
    assert out["_var_hr"] == pytest.approx(100.0 * 0.96 ** 2)
    assert out["_inj_players"][0]["hr"] == pytest.approx(9.6)
    assert out["_inj_players"][0]["p"] == 0.1
    assert line["hr"] == 80.0       # input not mutated


def test_bias_never_touches_banked_actuals():
    ros = {"A": _ros_line(0)}
    actual = _actual_cats(["A"])
    corrected = sf.apply_ros_bias_correction(ros)
    plain = sf.combine_actual_and_ros(actual, ros, 0.6)["A"]
    fixed = sf.combine_actual_and_ros(actual, corrected, 0.6)["A"]
    # Total moves only by the ROS share's correction.
    assert fixed["hr"] - plain["hr"] == pytest.approx(80.0 * (0.96 - 1), abs=0.1)
    assert fixed["sv"] - plain["sv"] == pytest.approx(20.0 * 0.15, abs=0.1)
    assert fixed["w"] == plain["w"]


def test_run_applies_and_can_disable_bias(pipeline):
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG)
    on, meta_on = sf.run_season_forecast(2026, injuries=False)
    off, meta_off = sf.run_season_forecast(2026, injuries=False,
                                           ros_bias_correction=False)
    assert meta_on["ros_bias_correction"]["enabled"] is True
    assert meta_off["ros_bias_correction"]["enabled"] is False
    hr_on = on.set_index("team")["hr"]
    hr_off = off.set_index("team")["hr"]
    assert (hr_on < hr_off).all()
    sv_on = on.set_index("team")["sv"]
    sv_off = off.set_index("team")["sv"]
    assert (sv_on > sv_off).all()


def test_module_switch_disables_bias(pipeline, monkeypatch):
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG)
    monkeypatch.setattr(sf, "ROS_BIAS_CORRECTION_ENABLED", False)
    _, meta = sf.run_season_forecast(2026, injuries=False)
    assert meta["ros_bias_correction"] == {"enabled": False, "factors": {}}


# ---------------------------------------------------------------------------
# 6. Widened Monte Carlo band
# ---------------------------------------------------------------------------

def test_sim_band_widened_around_mean():
    teams = {f"T{i}": dict(_ros_line(i), **{f"_var_{c}": 400.0 for c in
                                           ("hr", "rbi", "r", "sb", "w", "k", "sv")})
             for i in range(4)}
    sim, meta = sf.simulate_forecast_standings(teams, n_draws=400, seed=1,
                                               injuries=False)
    assert meta["band_inflation"] == sf.SIM_BAND_INFLATION == 2.2
    for _, r in sim.iterrows():
        assert r["exp_pts"] - r["p10_pts"] == pytest.approx(
            2.2 * (r["exp_pts"] - r["p10_pts_raw"]), abs=0.15)
        assert r["p90_pts"] - r["exp_pts"] == pytest.approx(
            2.2 * (r["p90_pts_raw"] - r["exp_pts"]), abs=0.15)


# ---------------------------------------------------------------------------
# 7. Snapshot completeness
# ---------------------------------------------------------------------------

@pytest.fixture
def snap_dirs(monkeypatch, tmp_path):
    snaps = tmp_path / "snaps"
    rosters = tmp_path / "rosters"
    rosters.mkdir()
    monkeypatch.setattr(fs, "SNAPSHOT_DIR", snaps)
    monkeypatch.setattr(fs, "ROSTER_DIR", rosters)
    monkeypatch.setattr(fs, "ROSTER_ARCHIVE_DIR", rosters / "archive")
    return snaps, rosters


def test_snapshot_records_everything(pipeline, snap_dirs):
    snaps, rosters = snap_dirs
    (rosters / "rosters_2026.json").write_text(json.dumps({"Gems": [{"player_name": "X"}]}))
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG)
    st, meta = sf.run_season_forecast(2026, injuries=False)
    path = fs.snapshot_from_run(2026, st, meta, note="t", actual_standings={},
                                timestamp="2026-08-15T09:00:00")
    assert path.parent == snaps
    doc = json.loads(path.read_text())

    run = doc["run"]
    assert run["mode"] == "ytd+ros"
    assert run["standings_age_hours"] == 0.0
    assert run["steamer_ros_age_hours"] == 0.0
    assert run["roster_counts"]["Bombers"] == {"rostered": 23, "matched": 23}
    assert run["simulation_ran"] is True
    assert run["sim_band_inflation"] == 2.2
    assert run["empirical_band"]["coverage"] == 0.80
    assert run["ros_bias_correction"]["enabled"] is True

    for team in doc["projected_standings"]:
        assert "proj_points" in team
        for k in ("exp_pts", "p10_pts", "p90_pts", "p10_pts_raw",
                  "p90_pts_raw", "p_first"):
            assert k in team["sim"]
        lo, hi = team["band_80"]
        assert lo <= team["current_points"] <= hi
        assert team["roster_count"]["matched"] == 23

    arch = rosters / "archive" / "rosters_2026_2026-08-15.json"
    assert arch.exists()
    assert json.loads(arch.read_text()) == {"Gems": [{"player_name": "X"}]}
    assert doc["roster_archive"] == str(arch)


def test_roster_archive_falls_back_to_name_map(snap_dirs):
    _, rosters = snap_dirs
    out = fs.archive_roster_scrape(2026, "2026-08-15", {"Gems": ["X", "Y"]})
    assert json.loads(out.read_text())["rosters"] == {"Gems": ["X", "Y"]}
    assert fs.archive_roster_scrape(2027, "2027-05-01", None) is None


def test_take_snapshot_skips_stale_inputs(pipeline, snap_dirs):
    snaps, _ = snap_dirs
    old = datetime(2026, 8, 10, 9)
    pipeline(MID_AUG, scraped=old, steamer=old)
    with pytest.raises(fs.SnapshotSkipped, match="input dates"):
        fs.take_snapshot(2026, actual_standings={})
    assert not snaps.exists() or not list(snaps.glob("*.json"))


def test_take_snapshot_propagates_input_error(pipeline, snap_dirs):
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG,
             rosters=_rosters(short="Bombers"))
    with pytest.raises(sf.ForecastInputError):
        fs.take_snapshot(2026, actual_standings={})


def test_take_snapshot_writes_when_inputs_fresh(pipeline, snap_dirs):
    snaps, rosters = snap_dirs
    pipeline(MID_AUG, scraped=MID_AUG, steamer=MID_AUG)
    path = fs.take_snapshot(2026, actual_standings={}, note="weekly",
                            timestamp="2026-08-15T09:00:00")
    doc = json.loads(path.read_text())
    assert doc["run"]["input_dates"]["ok"] is True
    # No scrape file: the forecast's own name map is archived instead.
    arch = rosters / "archive" / "rosters_2026_2026-08-15.json"
    assert set(json.loads(arch.read_text())["rosters"]) == set(_TEAMS)


# ---------------------------------------------------------------------------
# 8. ABM stays off the weekly path and out of the forecast tab
# ---------------------------------------------------------------------------

def test_abm_not_on_weekly_or_forecast_path():
    root = Path(__file__).resolve().parent.parent.parent
    for rel in ("move_evaluator/season_forecast.py",
                "move_evaluator/forecast_snapshot.py",
                "ayrl_tool/weekly.py",
                "dashboard/tabs/forecast_tab.py"):
        src = (root / rel).read_text()
        assert "import abm" not in src and "from abm" not in src, rel
