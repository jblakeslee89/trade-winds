"""weekly_capture.py: archive, move pairing, one-time scoring, season window.

Everything here runs on temporary folders and a stand-in scorer, so no test
touches CBS, Fangraphs or the real logs.
"""

import gzip
import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import evaluator
import weekly_capture as wc


def _tx(dt, team, *players, cost=25.0):
    return {"date_dt": dt, "team": team, "cost": cost, "year": 2027,
            "players": [{"player_name": n, "action_type": a, "units_bid": u, "position": "OF"}
                        for n, a, u in players]}


TXNS = [
    _tx("2027-05-03T01:00:00", "Stompers", ("New Guy", "Add", 4), ("Old Guy", "Drop", None)),
    _tx("2027-05-03T01:00:00", "Legacy", ("Call Up", "Add", 0), ("Hurt Guy", "IL", None), cost=5.0),
    _tx("2027-05-04T09:00:00", "Gems", ("Cut Guy", "Drop", None)),
    _tx("2027-05-05T09:00:00", "Gems", ("Back Guy", "Activated", None), cost=0.0),
    _tx("2027-05-06T09:00:00", "OGs", ("Sent Guy", "Trade", None), cost=5.0),
    _tx("2027-04-01T09:00:00", "OGs", ("Early Add", "Add", 1), ("Early Drop", "Drop", None)),
]


def test_moves_are_paired_and_windowed():
    moves = wc.moves_from_transactions(TXNS, date(2027, 4, 28), date(2027, 5, 8))
    assert [(m["kind"], m["player_in_name"], m["player_out_name"]) for m in moves] == [
        ("swap", "New Guy", "Old Guy"),
        ("add", "Call Up", None),
        ("drop", None, "Cut Guy"),
    ]                                                       # activation, trade, April move left out
    assert moves[0]["units_paid"] == 4 and moves[0]["team"] == "Stompers"
    assert moves[1]["shelved_with"] == ["Hurt Guy"] and moves[1]["fee"] == 5.0
    assert len({m["key"] for m in moves}) == 3


def test_season_window():
    assert not wc.in_capture_window(2027, date(2027, 3, 1))
    assert wc.in_capture_window(2027, date(2027, 3, 25))
    assert wc.in_capture_window(2027, date(2027, 10, 2))    # final week still captured
    assert not wc.in_capture_window(2027, date(2027, 11, 1))


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Point every path at tmp_path and lay down two small input files."""
    monkeypatch.setattr(wc, "BASE_DIR", tmp_path)
    monkeypatch.setattr(wc, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(wc, "WEEKLY_DIR", tmp_path / "data" / "weekly")
    monkeypatch.setattr(wc, "HISTORY_DIR", tmp_path / "data" / "league_history")
    (tmp_path / "data" / "projections").mkdir(parents=True)
    (tmp_path / "data" / "league_history").mkdir(parents=True)
    (tmp_path / "data" / "projections" / "steamer_ros_batting.csv").write_text("Name,PA\nA,300\n")
    (tmp_path / "data" / "league_history" / "transactions_2027.json").write_text(json.dumps(TXNS))
    return tmp_path


def test_archive_restore_and_unchanged_files(sandbox):
    week1 = wc.archive_inputs(2027, date(2027, 5, 3), {"steamer_ros": "ok"})
    man1 = json.loads((week1 / "manifest.json").read_text())
    assert man1["refresh"] == {"steamer_ros": "ok"}
    assert man1["files"]["steamer_ros_batting"]["saved"]
    assert man1["files"]["rosters"] == {"saved": False, "reason": "missing"}
    with gzip.open(week1 / "steamer_ros_batting.csv.gz", "rt") as f:
        assert f.read() == "Name,PA\nA,300\n"

    # Week 2: Steamer changed, transactions did not.
    (sandbox / "data" / "projections" / "steamer_ros_batting.csv").write_text("Name,PA\nA,280\n")
    week2 = wc.archive_inputs(2027, date(2027, 5, 10))
    man2 = json.loads((week2 / "manifest.json").read_text())
    assert "same_as" not in man2["files"]["steamer_ros_batting"]
    assert man2["files"]["transactions"]["same_as"] == "2027-05-03"
    assert not (week2 / "transactions_2027.json.gz").exists()

    # Week 3: still unchanged; the pointer goes to the week that holds the file.
    week3 = wc.archive_inputs(2027, date(2027, 5, 17))
    assert json.loads((week3 / "manifest.json").read_text())["files"]["transactions"]["same_as"] == "2027-05-03"

    out = wc.restore(2027, "2027-05-17", sandbox / "rerun")
    assert sorted(p.name for p in out) == ["steamer_ros_batting.csv", "transactions_2027.json"]
    assert (sandbox / "rerun" / "steamer_ros_batting.csv").read_text() == "Name,PA\nA,280\n"
    assert json.loads((sandbox / "rerun" / "transactions_2027.json").read_text()) == TXNS
    with pytest.raises(FileNotFoundError):
        wc.restore(2027, "2027-06-01", sandbox / "nope")


def _fake_scorer(monkeypatch):
    calls = []

    def fake_score(player_in_name=None, player_out_name=None, units_paid=None,
                   tx_date=None, context=None, year=None):
        calls.append((player_in_name, player_out_name, units_paid, tx_date))

        def _p(name, v):
            if not name or name == "Call Up":               # Call Up is not in the projections
                return None
            return evaluator.PlayerEval(name=name, side="batting", total_sgp=v, unit_value=1.0,
                                        value_sgp=v, ros_sgp=v, pace_sgp=v, pace_weight=0.5)
        pin, pout = _p(player_in_name, 2.0), _p(player_out_name, 1.2)
        delta = (pin.value_sgp if pin else 0.0) - (pout.value_sgp if pout else 0.0)
        return evaluator.EvalResult(
            move_type="pickup" if player_in_name else "drop", player_in=pin, player_out=pout,
            sgp_delta={"total_sgp_delta": delta}, bid_cost=units_paid, unit_value_in=0.0,
            unit_value_out=0.0, ev_units=None, ev_verdict="N/A",
            verdict=evaluator._sgp_verdict(delta, swap=bool(pin and pout)), sgp_per_unit=0.15,
            max_bid=5 if pin else None)

    monkeypatch.setattr(evaluator, "league_move_context", lambda year, use_ros=None: {"year": year})
    monkeypatch.setattr(evaluator, "score_league_move", fake_score)
    return calls


def test_each_move_is_scored_once(sandbox, monkeypatch):
    calls = _fake_scorer(monkeypatch)
    today = date(2027, 5, 8)
    moves = wc.moves_from_transactions(wc.load_transactions(2027), date(2027, 4, 28), today)
    counts = wc.score_moves(2027, moves, today)
    assert counts == {"in_window": 3, "already_scored": 0, "scored": 3,
                      "not_in_projections": 1, "failed": 0}
    rows = [json.loads(l) for l in wc.scores_path(2027).read_text().splitlines()]
    swap = rows[0]
    assert swap["source"] == "weekly" and swap["kind"] == "swap" and swap["team"] == "Stompers"
    assert swap["in"]["name"] == "New Guy" and swap["out"]["name"] == "Old Guy"
    assert swap["units_paid"] == 4 and swap["bid"] == 4 and swap["lag_days"] == 5
    assert swap["verdict"] == "Small gain" and swap["tx_date"] == "2027-05-03"
    assert rows[1]["in"] is None and rows[1]["not_in_projections"] == ["Call Up"]
    assert rows[2]["kind"] == "drop" and rows[2]["verdict"] == "Clear loss"
    assert calls[0] == ("New Guy", "Old Guy", 4, date(2027, 5, 3))

    again = wc.score_moves(2027, moves, date(2027, 5, 15))
    assert again["scored"] == 0 and again["already_scored"] == 3
    assert len(wc.scores_path(2027).read_text().splitlines()) == 3 and len(calls) == 3


def test_run_is_idle_out_of_season_and_dry_run_writes_nothing(sandbox, monkeypatch):
    _fake_scorer(monkeypatch)
    idle = wc.run(year=2027, today=date(2027, 12, 1), fetch=False)
    assert idle["status"].startswith("idle") and not (sandbox / "data" / "weekly").exists()

    dry = wc.run(year=2027, today=date(2027, 5, 8), fetch=False, dry_run=True)
    assert dry["moves"] == {"in_window": 3, "unscored": 3}
    assert not (sandbox / "data" / "weekly").exists() and not wc.scores_path(2027).exists()

    done = wc.run(year=2027, today=date(2027, 5, 8), fetch=False)
    assert done["status"] == "ok" and done["moves"]["scored"] == 3
    manifest = json.loads((Path(done["archive"]) / "manifest.json").read_text())
    assert manifest["moves"]["scored"] == 3 and manifest["refresh"] == {"refresh": "skipped (--no-fetch)"}


def test_refresh_reports_a_missing_cbs_login_and_keeps_going(monkeypatch):
    import types
    fake = types.SimpleNamespace(session_from_browser=lambda: None, verify_session=lambda s: False)
    monkeypatch.setitem(sys.modules, "scraper", fake)
    for mod, attr in (("projections", "_refresh_steamer_ros_if_stale"),):
        monkeypatch.setattr(__import__(mod), attr, lambda *a, **k: None)
    import closer_monkey
    import data_fetcher
    import pandas as pd
    monkeypatch.setattr(closer_monkey, "fetch_closer_data", lambda force=False: {"depth_chart": [1] * 30})
    monkeypatch.setattr(data_fetcher, "fetch_fangraphs_batting_actuals",
                        lambda **k: pd.DataFrame({"pa": [1]}))
    monkeypatch.setattr(data_fetcher, "fetch_fangraphs_pitching_actuals",
                        lambda **k: pd.DataFrame({"ip": [1]}))
    status = wc.refresh_inputs(2027, snapshot=False)
    assert status["cbs_login"].startswith("failed")
    assert status["rosters"] == status["standings"] == "skipped: no CBS login"
    assert status["ytd_stats"].startswith("ok") and status["closer_chart"].startswith("ok")
