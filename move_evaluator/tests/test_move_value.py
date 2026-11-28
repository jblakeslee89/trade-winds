"""move_value.py and the evaluator rework from the 2026 audit.

Unit price falls through the season; pace weight grows with sample; pace
lines carry volume forward; closer roles move saves; max bid divides the edge
over the free alternative by the unit price; the bid reference describes paid
adds; the evaluator headline reads from the blended SGP delta.
"""

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import evaluator
import move_value as M


def test_unit_price_falls_through_season():
    assert M.sgp_per_unit(2027, date(2027, 4, 10)) == 0.15
    assert M.sgp_per_unit(2027, date(2027, 2, 1)) == 0.15      # pre-season
    assert M.sgp_per_unit(2027, date(2027, 6, 27)) == pytest.approx(0.05, abs=0.002)  # 13 weeks left
    assert M.sgp_per_unit(2027, date(2027, 8, 29)) == pytest.approx(0.02)             # 4 weeks left
    assert M.sgp_per_unit(2027, date(2027, 9, 20)) == M.LAMBDA_FLOOR
    assert M.LAMBDA_FLOOR > 0


def test_unit_price_has_no_cliffs():
    """The same edge must never reprice by a large step from one day to the
    next (the old schedule tripled the max bid overnight on May 23)."""
    d, last = date(2027, 3, 25), None
    while d <= date(2027, 9, 26):
        lam = M.sgp_per_unit(2027, d)
        assert lam >= M.LAMBDA_FLOOR
        if last is not None:
            assert lam <= last + 1e-12                         # never rises
            assert last / lam < 1.06                           # under 6% a day
            assert abs(M.max_bid(1.0, lam, 100) - M.max_bid(1.0, last, 100)) <= 3
        last = lam
        d += timedelta(days=1)


def test_early_season_window():
    assert M.early_season(2027, date(2027, 4, 20))
    assert M.early_season(2027, date(2027, 5, 28))
    assert not M.early_season(2027, date(2027, 6, 5))
    assert not M.early_season(2027, date(2027, 2, 1))          # before Opening Day


def test_in_season_window():
    assert not M.in_season(2027, date(2027, 3, 24))
    assert M.in_season(2027, date(2027, 3, 25))
    assert M.in_season(2027, date(2027, 9, 26))
    assert not M.in_season(2027, date(2027, 9, 27))


def test_pace_weight_grows_with_sample():
    assert M.pace_weight("batting", 0) == 0.0
    assert M.pace_weight("batting", 50) == pytest.approx(M.PACE_WEIGHT_MAX / 2)
    assert M.pace_weight("batting", 400) == M.PACE_WEIGHT_MAX
    assert M.pace_weight("pitching", 15) == pytest.approx(M.PACE_WEIGHT_MAX / 2)


def test_constants_match_the_six_season_backtest():
    """The figures quoted beside the verdict are the six-season ones for the
    shipped pace cap (audit/2026/six_season/key_numbers.json)."""
    import json
    assert M.PACE_WEIGHT_MAX == 0.75
    key = Path(__file__).resolve().parent.parent / "audit" / "2026" / "six_season" / "key_numbers.json"
    if not key.exists():
        pytest.skip("six-season key numbers not on disk")
    k = json.loads(key.read_text())
    fig = k["three_figures_by_season_pace_075"]["all six"]
    assert M.SWAP_BASE_RATE == round(fig["base"], 2)
    assert M.SWAP_GAIN_HIT_RATE == round(fig["pos_right"], 2)
    assert M.SWAP_NEGATIVE_HIT_RATE == round(fig["neg_right"], 2)
    size = k["faab_small_vs_large"]["all six"]
    assert M.SMALL_BID_RETURN == round(size["per unit, 1 to 4"], 2)
    assert M.LARGE_BID_RETURN == round(size["per unit, 5+"], 3)


def test_pace_line_carries_volume_forward():
    ytd = {"pa": 300, "ab": 270, "h": 81, "hr": 15, "r": 40, "rbi": 45, "sb": 5}
    mid = date(2027, 6, 25)        # about half the season played
    line = M.pace_ros_line(ytd, "batting", 2027, mid)
    frac = (1 - M.season_fraction_elapsed(2027, mid)) / M.season_fraction_elapsed(2027, mid)
    assert line["hr"] == pytest.approx(15 * frac)
    assert line["avg"] == pytest.approx(0.300)
    assert M.pace_ros_line(None, "batting", 2027, mid)["hr"] == 0.0


def test_pace_is_measured_to_the_stats_date():
    """A stats file a week old must give the same pace as a current one."""
    today = date(2027, 4, 20)
    per_day = 1.0                                              # one HR a day, say
    start = M.season_dates(2027)[0]
    fresh_asof, stale_asof = today - timedelta(days=1), today - timedelta(days=8)
    fresh = {"pa": 100, "ab": 90, "h": 27, "hr": per_day * ((fresh_asof - start).days + 1),
             "r": 0, "rbi": 0, "sb": 0}
    stale = dict(fresh, hr=per_day * ((stale_asof - start).days + 1))
    a = M.pace_ros_line(fresh, "batting", 2027, today, asof=fresh_asof)["hr"]
    b = M.pace_ros_line(stale, "batting", 2027, today, asof=stale_asof)["hr"]
    assert b == pytest.approx(a)
    # Without the as-of date the stale file understates pace (the old bug).
    assert M.pace_ros_line(stale, "batting", 2027, today)["hr"] < 0.8 * a


def test_innings_read_in_either_notation():
    assert M._ip_from_fg(79.0) == 79.0
    assert M._ip_from_fg(79.333) == pytest.approx(79 + 1 / 3)  # saved by data_fetcher
    assert M._ip_from_fg(79.667) == pytest.approx(79 + 2 / 3)
    assert M._ip_from_fg(79.1) == pytest.approx(79 + 1 / 3)    # raw Fangraphs
    assert M._ip_from_fg(79.2) == pytest.approx(79 + 2 / 3)
    assert M._ip_from_fg(None) == 0.0


def test_ytd_index_reloads_and_keeps_small_samples(tmp_path, monkeypatch):
    import os
    import pandas as pd
    monkeypatch.setattr(M, "ACTUALS_DIR", tmp_path)
    f = tmp_path / "batting_2027.csv"
    fetched = "2027-05-10T07:00:00"
    pd.DataFrame([{"PlayerName": "Call Up", "PA": 12, "AB": 11, "H": 4, "HR": 1, "R": 2,
                   "RBI": 3, "SB": 0, "_qual": 0, "_fetched_at": fetched}]).to_csv(f, index=False)
    assert M.ytd_line("Call Up", "batting", 2027)["pa"] == 12  # under the old 50 PA floor
    assert M.ytd_asof(2027, "batting") == date(2027, 5, 9)
    assert M.ytd_age_days(2027, "batting", today=date(2027, 5, 20)) == 10
    # The file changes on disk; the next lookup sees it without a restart.
    pd.DataFrame([{"PlayerName": "Call Up", "PA": 30, "AB": 27, "H": 9, "HR": 2, "R": 5,
                   "RBI": 6, "SB": 1, "_qual": 0, "_fetched_at": "2027-05-18T07:00:00"}]).to_csv(f, index=False)
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))
    assert M.ytd_line("Call Up", "batting", 2027)["pa"] == 30
    assert M.ytd_asof(2027, "batting") == date(2027, 5, 17)
    assert M.ytd_line("Nobody", "batting", 2027) is None
    assert M.ytd_asof(2028, "batting") is None                 # no file


def test_closer_role_moves_saves():
    line = {"sv": 4.0, "ip": 30}
    up = M.apply_closer_role(line, "Closer", 0.5)            # target 12
    assert up["sv"] == pytest.approx(8.0)                     # halfway
    comm = M.apply_closer_role(line, "Closer", 0.5, committee=True)
    assert comm["sv"] == pytest.approx(5.0)                   # target 6, halfway
    hc = M.apply_closer_role({"sv": 0.0}, "1st in Line", 0.5)
    assert hc["sv"] == pytest.approx(2.1)
    assert M.apply_closer_role({"sv": 0.0}, "Ranked", 0.5)["sv"] == 0.0


def test_max_bid():
    assert M.max_bid(1.5, 0.15, 50) == 10
    assert M.max_bid(1.5, 0.15, 6) == 6                       # capped at units on hand
    assert M.max_bid(-0.2, 0.15, 50) == 0                     # free alternative is better
    assert M.max_bid(0.0, 0.0, 12) == 0
    # A zero price is floored, so the bid still scales with the edge instead
    # of jumping to the whole balance.
    assert M.max_bid(0.1, 0.0, 40) == 5
    assert M.max_bid(0.4, 0.0, 40) == 20
    assert M.max_bid(0.4, 0.0, 12) == 12                      # capped at units on hand


def test_bid_reference_shape():
    ref = M.bid_reference("SP", 7)
    assert ref["n"] > 0 and ref["median"] >= 1
    assert 0.0 <= ref["free_share"] <= 1.0
    assert ref["p90"] >= ref["p75"] >= ref["median"]
    assert all(u > 0 for _n, u, _y, _m in ref["comps"])


def test_blend_sgp_weights_pace():
    den = {"hr": 9.0, "r": 18.5, "rbi": 19.0, "sb": 11.0, "avg": 0.0019}
    ros = {"pa": 300, "ab": 270, "h": 75, "hr": 15, "r": 40, "rbi": 40, "sb": 5, "avg": 0.278}
    pace = {"pa": 300, "ab": 270, "h": 75, "hr": 0, "r": 40, "rbi": 40, "sb": 5, "avg": 0.278}
    full = M.blend_sgp(ros, None, 0.0, "batting", den)
    half = M.blend_sgp(ros, pace, 0.5, "batting", den)
    assert half["hr"] == pytest.approx(full["hr"] / 2, rel=1e-6)


def test_sgp_verdict_bands():
    assert evaluator._sgp_verdict(1.2) == "Clear gain"
    assert evaluator._sgp_verdict(0.5) == "Small gain"
    assert evaluator._sgp_verdict(0.1) == "Toss-up"
    assert evaluator._sgp_verdict(-0.5) == "Small loss"
    assert evaluator._sgp_verdict(-1.5) == "Clear loss"


def test_swap_verdict_never_says_loss():
    """An add paired with a drop: a negative reading is 'Not confirmed'."""
    assert evaluator._sgp_verdict(1.2, swap=True) == "Clear gain"
    assert evaluator._sgp_verdict(0.5, swap=True) == "Small gain"
    assert evaluator._sgp_verdict(0.1, swap=True) == "Toss-up"
    assert evaluator._sgp_verdict(-0.5, swap=True) == "Not confirmed"
    assert evaluator._sgp_verdict(-2.5, swap=True) == "Not confirmed"


def _swap_result(delta, **kw):
    pin = evaluator.PlayerEval(name="In Guy", side="batting", total_sgp=2.0, unit_value=1.0,
                               value_sgp=2.0 + delta, ros_sgp=2.2, pace_sgp=1.8, pace_weight=0.5,
                               ytd_sample=140.0, value_sgp_by_cat={"hr": 1.0})
    pout = evaluator.PlayerEval(name="Out Guy", side="batting", total_sgp=2.0, unit_value=1.0,
                                value_sgp=2.0, ros_sgp=2.5, pace_sgp=1.5, pace_weight=0.5,
                                ytd_sample=200.0)
    base = dict(move_type="pickup", player_in=pin, player_out=pout,
                sgp_delta={"total_sgp_delta": delta}, bid_cost=3, unit_value_in=1.0,
                unit_value_out=1.0, ev_units=1.0, ev_verdict="Positive EV",
                verdict=evaluator._sgp_verdict(delta, swap=True), sgp_per_unit=0.15, max_bid=4,
                excess_sgp=0.6, alt_value={"player": "Free Guy", "value_sgp": 1.4},
                bid_reference={"n": 300, "free_share": 0.4, "median": 3.0, "p75": 6.0, "p90": 12.0,
                               "slot": "UT", "slot_n": 50, "slot_median": 2.0, "slot_p90": 9.0,
                               "comps": []},
                pickup_ranking=[{"player": "Free Guy", "value_sgp": 1.4},
                                {"player": "Other Guy", "value_sgp": 0.9}],
                pickup_rank=1)
    base.update(kw)
    return evaluator.EvalResult(**base)


def test_summary_leads_with_ranking_and_qualifies_the_verdict():
    lines = evaluator._build_summary(_swap_result(-0.8))
    assert lines[0].startswith("Best free hitters")
    text = "\n".join(lines)
    assert "Verdict: Not confirmed" in text and "loss" not in text.lower()
    assert f"{M.SWAP_NEGATIVE_HIT_RATE:.0%}" in text and f"{M.SWAP_BASE_RATE:.0%}" in text
    assert M.SWAP_RECORD_SPAN in text
    gain = "\n".join(evaluator._build_summary(_swap_result(0.8)))
    assert f"{M.SWAP_GAIN_HIT_RATE:.0%}" in gain
    assert "In Guy (+2.8) rates above all of them" in gain


def test_price_lines_show_the_bid_size_record():
    small = "\n".join(evaluator._build_summary(_swap_result(0.8)))          # bid 3, max bid 4
    assert "bids of 1 to 4 units returned 0.14 SGP per unit" in small
    assert "A unit in a small early bid buys about 0.15 SGP" in small
    assert "returned little per unit" not in small
    big = "\n".join(evaluator._build_summary(_swap_result(0.8, bid_cost=12, max_bid=15,
                                                           sgp_per_unit=0.04)))
    assert "A bid above 4 units is in the range that has returned little per unit" in big
    assert "A unit buys about 0.04 SGP at this point in the season" in big


def test_bid_record_leads_before_june():
    early = evaluator._build_summary(_swap_result(0.8, early_season=True))
    late = evaluator._build_summary(_swap_result(0.8, early_season=False))
    i = lambda ls, key: next(n for n, l in enumerate(ls) if key in l)
    assert i(early, "Past AYRL winning bids") < i(early, "Computed max bid")
    assert "rough guide" in "\n".join(early)
    assert i(late, "Max bid worth making") < i(late, "Past AYRL winning bids")


def test_evaluation_log_records_both_players(tmp_path):
    import json
    out = tmp_path / "log.jsonl"
    rec = evaluator.log_evaluation(_swap_result(0.8), 2027, source="weekly", path=out,
                                   team="Stompers", tx_date="2027-05-02", units_paid=3)
    row = json.loads(out.read_text().splitlines()[0])
    assert row == json.loads(json.dumps(rec, default=str))
    assert row["in"]["name"] == "In Guy" and row["out"]["name"] == "Out Guy"
    assert row["in"]["ros_sgp"] == 2.2 and row["in"]["pace_sgp"] == 1.8
    assert row["out"]["pace_weight"] == 0.5 and row["verdict"] == "Small gain"
    assert row["max_bid"] == 4 and row["best_free"]["player"] == "Free Guy"
    assert row["source"] == "weekly" and row["team"] == "Stompers" and row["units_paid"] == 3


def test_first_in_line_premium_reduced():
    assert evaluator._CLOSER_ROLE_ADJUSTMENTS["1st in Line"] == 0.5


def test_use_ros_defaults_to_season(monkeypatch):
    monkeypatch.setattr(M, "in_season", lambda year=None, today=None: True)
    assert evaluator._resolve_use_ros(None, 2027) is True
    assert evaluator._resolve_use_ros(False, 2027) is False


def test_opponents_ranked_by_units_without_model():
    p = evaluator.PlayerEval(name="X", side="batting", total_sgp=1.0, unit_value=1.0)
    balances = {"A": {"units": 40}, "B": {"units": 2}, "C": {"units": 15}}
    out = evaluator.assess_opponent_impact(
        p, team_balances=balances, active_teams=list(balances),
        bid_ref={"slot_median": 4})
    assert [o.team_name for o in out] == ["A", "C", "B"]
    assert [o.likely_to_bid for o in out] == [True, True, False]
    assert all(o.estimated_bid is None for o in out)
