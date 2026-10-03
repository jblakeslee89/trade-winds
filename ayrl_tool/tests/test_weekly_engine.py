"""Unit tests for the shared weekly engine (weekly.py).

Covers: window math, QA-gate branches, reclass application, pending-queue
read/write round-trips, and the run_weekly status contract with injected
transactions (no CBS access needed).
"""

from datetime import date, datetime

import pytest

import weekly


# ── Fixtures ────────────────────────────────────────────────────────────────

def _tx(team, players, dt=datetime(2026, 5, 18, 2, 25)):
    return {"team": team, "date_str": dt.strftime("%m/%d/%y %I:%M %p ET"),
            "date_dt": dt, "players": players}


def _add(name, bid=0):
    return {"player_name": name, "action_type": "Add", "units_bid": bid}


def _drop(name):
    return {"player_name": name, "action_type": "Drop", "units_bid": None}


def _il(name):
    return {"player_name": name, "action_type": "IL", "units_bid": None}


BALANCES = {
    "Bombers": {"units": 50, "deposit": 200.0, "has_paid_25": True},
    "Gems":    {"units": 80, "deposit": 150.0, "has_paid_25": True},
}


def _batch():
    return [
        _tx("Bombers", [_il("Cal Raleigh"), _add("Adrian Del Castillo", 3)]),
        _tx("Gems",    [_drop("Brady Singer"), _add("Trevor McDonald", 5)]),
    ]


def _run(**kw):
    defaults = dict(
        week_ending="05/17/2026",
        dry_run=True,
        config={"balances": BALANCES},
        transactions=_batch(),
        pending_deposits=[],
        pending_trade_units=[],
    )
    defaults.update(kw)
    return weekly.run_weekly(**defaults)


# ── Window math ─────────────────────────────────────────────────────────────

class TestComputeWeekWindow:
    def test_explicit_sunday_string(self):
        ww = weekly.compute_week_window("05/17/2026")
        assert ww.sunday == datetime(2026, 5, 17)
        assert ww.start == datetime(2026, 5, 18, 0, 0)
        assert ww.end == datetime(2026, 5, 18, 6, 0)
        assert ww.week_label == "May 17"

    def test_default_uses_most_recent_sunday(self):
        # Thursday July 2, 2026 -> most recent Sunday is June 28
        ww = weekly.compute_week_window(today=datetime(2026, 7, 2, 15, 30))
        assert ww.sunday == datetime(2026, 6, 28)
        assert ww.start == datetime(2026, 6, 29, 0, 0)
        assert ww.end == datetime(2026, 6, 29, 6, 0)
        assert ww.week_label == "June 28"

    def test_today_is_sunday(self):
        # A Sunday counts as its own week-ending day
        ww = weekly.compute_week_window(today=datetime(2026, 6, 28, 9, 0))
        assert ww.sunday == datetime(2026, 6, 28)

    def test_date_and_datetime_inputs(self):
        for we in (date(2026, 5, 17), datetime(2026, 5, 17, 22, 10)):
            ww = weekly.compute_week_window(we)
            assert ww.start == datetime(2026, 5, 18, 0, 0)
            assert ww.week_label == "May 17"


# ── QA gate branches ────────────────────────────────────────────────────────

class TestQaGate:
    def _row(self, **kw):
        base = {"team": "Gems", "move_type": "Drop", "deposit_cost": 25.0,
                "is_deposit": False}
        base.update(kw)
        return base

    def test_clean_pass(self):
        rows = [self._row()]
        final = {"Gems": {"units": 80, "deposit": 125.0}}
        start = {"Gems": {"units": 80, "deposit": 150.0}}
        assert weekly.qa_gate(rows, final, start, pool=125.0) == []

    def test_no_rows(self):
        assert "no move rows produced" in weekly.qa_gate(
            [], {}, {}, pool=None)

    def test_units_out_of_range(self):
        rows = [self._row()]
        final = {"Gems": {"units": 105, "deposit": 125.0}}
        start = {"Gems": {"units": 80, "deposit": 150.0}}
        problems = weekly.qa_gate(rows, final, start, pool=None)
        assert any("units out of range" in p for p in problems)

    def test_deposit_swing(self):
        rows = [self._row()]
        final = {"Gems": {"units": 80, "deposit": -300.0}}
        start = {"Gems": {"units": 80, "deposit": 150.0}}
        problems = weekly.qa_gate(rows, final, start, pool=None)
        assert any("deposit swing" in p for p in problems)

    def test_pool_identity_violation(self):
        rows = [self._row()]
        final = {"Gems": {"units": 80, "deposit": 500.0}}
        start = {"Gems": {"units": 80, "deposit": 500.0}}
        problems = weekly.qa_gate(rows, final, start, pool=400.0)
        assert any("exceeds pool" in p for p in problems)

    def test_negative_cost_row(self):
        rows = [self._row(deposit_cost=-5.0)]
        final = {"Gems": {"units": 80, "deposit": 150.0}}
        start = {"Gems": {"units": 80, "deposit": 150.0}}
        problems = weekly.qa_gate(rows, final, start, pool=None)
        assert any("negative cost row" in p for p in problems)

    def test_deposit_rows_exempt_from_cost_check(self):
        rows = [self._row(move_type="Deposit", is_deposit=True,
                          deposit_cost=-1.0)]
        final = {"Gems": {"units": 80, "deposit": 150.0}}
        start = {"Gems": {"units": 80, "deposit": 150.0}}
        assert weekly.qa_gate(rows, final, start, pool=None) == []


# ── Reclassification ────────────────────────────────────────────────────────

class TestReclass:
    def test_normalize_from_list(self):
        labels = weekly.normalize_reclass(
            [{"team": "Gems", "player": "Brady Singer", "label": "BL"},
             {"team": "Bombers", "player": "X Y"}])
        assert labels[("gems", "brady singer")] == "BL"
        assert labels[("bombers", "x y")] == "IL"

    def test_apply_reclass_flips_drop_to_il(self):
        txns = _batch()
        labels = weekly.normalize_reclass(
            [{"team": "Gems", "player": "Brady Singer", "label": "BL"}])
        out, n = weekly.apply_reclass(txns, labels)
        assert n == 1
        gems = [t for t in out if t["team"] == "Gems"][0]
        assert gems["players"][0]["action_type"] == "IL"
        # Original untouched (deep copy)
        assert txns[1]["players"][0]["action_type"] == "Drop"

    def test_apply_reclass_no_match(self):
        out, n = weekly.apply_reclass(
            _batch(), weekly.normalize_reclass(
                [{"team": "Gems", "player": "Nobody", "label": "BL"}]))
        assert n == 0

    def test_run_weekly_reclass_changes_fee_and_label(self):
        base = _run()
        gems_row = [r for r in base.rows if r["team"] == "Gems"][0]
        assert gems_row["move_type"] == "Drop"
        assert gems_row["deposit_cost"] == 25.0

        res = _run(reclass=[{"team": "Gems", "player": "Brady Singer",
                             "label": "BL"}])
        gems_row = [r for r in res.rows if r["team"] == "Gems"][0]
        assert gems_row["move_type"] == "BL"
        assert gems_row["deposit_cost"] == 5.0
        # $20 cheaper than the Drop
        assert (res.final_balances["Gems"]["deposit"]
                == base.final_balances["Gems"]["deposit"] + 20.0)

    def test_reclass_default_label_stays_il(self):
        res = _run(reclass=[{"team": "Gems", "player": "Brady Singer"}])
        gems_row = [r for r in res.rows if r["team"] == "Gems"][0]
        assert gems_row["move_type"] == "IL"
        assert gems_row["deposit_cost"] == 5.0

    def test_unmatched_reclass_warns(self):
        res = _run(reclass=[{"team": "Gems", "player": "Nobody"}])
        assert any("no matching Drops" in w for w in res.warnings)


# ── Pending-queue round-trips ───────────────────────────────────────────────

class TestQueues:
    def test_deposits_roundtrip(self, tmp_path):
        p = tmp_path / "dep.json"
        items = [{"team": "Gems", "amount": 200.0, "note": "Deposit payment"}]
        weekly.save_pending_deposits(items, path=p)
        assert weekly.load_pending_deposits(path=p) == items

    def test_trade_units_roundtrip(self, tmp_path):
        p = tmp_path / "tu.json"
        items = [{"from": "Gems", "to": "Bombers", "units": 3,
                  "player": "Grant Holmes"}]
        weekly.save_pending_trade_units(items, path=p)
        assert weekly.load_pending_trade_units(path=p) == items

    def test_missing_file_returns_empty(self, tmp_path):
        assert weekly.load_pending_deposits(path=tmp_path / "nope.json") == []
        assert weekly.load_pending_trade_units(path=tmp_path / "nope.json") == []

    def test_corrupt_file_returns_empty(self, tmp_path):
        p = tmp_path / "bad.json"
        p.write_text("{not json")
        assert weekly.load_pending_deposits(path=p) == []


# ── run_weekly status contract + behavior ───────────────────────────────────

class TestRunWeekly:
    def test_ok_status_and_rows(self):
        res = _run()
        assert res.status == weekly.STATUS_OK
        assert res.qa_passed
        assert len(res.rows) == 2
        assert res.week_label == "May 17"
        assert res.dry_run
        assert res.xlsx_path is None

    def test_no_data_status(self):
        res = _run(transactions=[])
        assert res.status == weekly.STATUS_NO_DATA
        assert not res.rows

    def test_pending_items_prevent_no_data(self):
        res = _run(transactions=[],
                   pending_deposits=[{"team": "Gems", "amount": 50.0}])
        assert res.status == weekly.STATUS_OK
        assert any(r.get("is_deposit") for r in res.rows)

    def test_exclusions_remove_transactions(self):
        base = _run()
        gems_src = [r["_src_indices"] for r in base.rows
                    if r["team"] == "Gems"][0]
        res = _run(exclusions=set(gems_src))
        assert all(r["team"] != "Gems" for r in res.rows)
        assert res.excluded == sorted(gems_src)
        # Excluded rows are still available for greyed-out display, with
        # src indices remapped into result.transactions space.
        assert res.excluded_rows
        assert res.excluded_rows[0]["_src_indices"] == sorted(gems_src)

    def test_deposit_bumps_pool(self):
        res = _run(config={"balances": BALANCES, "season_deposit_pool": 350.0},
                   pending_deposits=[{"team": "Gems", "amount": 100.0}])
        assert res.pool_before == 350.0
        assert res.pool_after == 450.0
        assert res.deposit_total_added == 100.0

    def test_trade_units_use_fee_calculator_path(self):
        # No CBS trade row exists, so the giver gets a synthetic row with its
        # $5 fee, and the receiver gets a "+n units" row with its own $5 fee.
        res = _run(pending_trade_units=[
            {"from": "Gems", "to": "Bombers", "units": 4,
             "player": "Grant Holmes"}])
        trade_rows = [r for r in res.rows if r["move_type"] == "Trade"]
        assert len(trade_rows) == 2
        giver = [r for r in trade_rows if r["team"] == "Gems"][0]
        recv  = [r for r in trade_rows if r["team"] == "Bombers"][0]
        assert giver["units_bid"] == 4
        assert giver["deposit_cost"] == 5.0
        assert recv["units_bid"] == "+4"
        assert recv["deposit_cost"] == 5.0
        # Units net to zero across the two teams
        assert res.final_balances["Gems"]["units"] == 80 - 5 - 4
        assert res.final_balances["Bombers"]["units"] == 50 - 3 + 4

    def test_qa_fail_status(self):
        # Pool far below the deposits left triggers the identity check
        res = _run(config={"balances": BALANCES, "season_deposit_pool": 100.0})
        assert res.status == weekly.STATUS_QA_FAIL
        assert not res.qa_passed
        assert res.qa_problems

    def test_dry_run_writes_nothing(self, tmp_path):
        out = tmp_path / "never.xlsx"
        res = _run(output_path=out)
        assert res.xlsx_path is None
        assert not out.exists()

    def test_real_run_writes_xlsx(self, tmp_path):
        out = tmp_path / "sheet.xlsx"
        res = _run(dry_run=False, output_path=out)
        assert res.status == weekly.STATUS_OK
        assert res.xlsx_path == out
        assert out.exists() and out.stat().st_size > 0

    def test_explicit_window(self):
        res = _run(week_ending=None,
                   window=(datetime(2026, 5, 18), datetime(2026, 5, 19)),
                   week_label="May 17")
        assert res.status == weekly.STATUS_OK
        assert res.week_label == "May 17"
        assert len(res.rows) == 2


# ── Golden master (Ken's audited May 17 numbers) via the engine ─────────────

class TestGoldenMay17:
    def test_engine_matches_commissioner_audit(self):
        import verify_may17 as g
        res = weekly.run_weekly(
            week_ending="05/17/2026",
            dry_run=True,
            config={"balances": g.STARTING},
            transactions=g.BATCH,
            pending_deposits=[],
            pending_trade_units=[],
        )
        assert res.status == weekly.STATUS_OK
        for team, expected in g.KEN_ENDING.items():
            got = res.final_balances[team]["deposit"]
            assert abs(got - expected) < 0.01, (team, got, expected)

    def test_verify_may17_script_passes(self, capsys):
        import verify_may17 as g
        assert g.main() == 0


# ── Forecast snapshot (unattended path) ─────────────────────────────────────

class _FakeResult:
    window_start = datetime(2026, 8, 17)
    week_label = "Aug 16"
    extra_trade_players = []


def test_weekly_snapshot_skips_on_bad_inputs(monkeypatch):
    import forecast_snapshot
    import season_forecast

    def bad(*a, **k):
        raise season_forecast.ForecastInputError("Bombers: 0 of 0 matched")
    monkeypatch.setattr(forecast_snapshot, "take_snapshot", bad)
    lines = []
    assert weekly.take_weekly_snapshot(_FakeResult(), log=lines.append) is None
    assert any("SKIPPED" in ln and "Bombers" in ln for ln in lines)

    def stale(*a, **k):
        raise forecast_snapshot.SnapshotSkipped("input dates failed: standings 90h old")
    monkeypatch.setattr(forecast_snapshot, "take_snapshot", stale)
    lines.clear()
    assert weekly.take_weekly_snapshot(_FakeResult(), log=lines.append) is None
    assert any("SKIPPED" in ln and "90h" in ln for ln in lines)


def test_weekly_snapshot_logs_success(monkeypatch, tmp_path):
    import forecast_snapshot

    seen = {}

    def ok(year, note="", trades=None, **k):
        seen.update(year=year, note=note)
        return tmp_path / "snap.json"
    monkeypatch.setattr(forecast_snapshot, "take_snapshot", ok)
    lines = []
    assert weekly.take_weekly_snapshot(_FakeResult(), log=lines.append) == tmp_path / "snap.json"
    assert seen == {"year": 2026, "note": "weekly auto-run Aug 16"}
    assert "Forecast snapshot logged." in lines
