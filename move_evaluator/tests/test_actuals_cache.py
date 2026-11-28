"""Year-to-date stats cache (data_fetcher._fetch_actuals).

The cache holds every player and records when it was fetched; the PA / IP
minimum is applied when the file is read. A file fetched with the old
50 PA minimum cannot answer a request for every player.
"""

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import data_fetcher as D


@pytest.fixture
def actuals_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "ACTUALS_DIR", tmp_path)
    return tmp_path


def _api_frame():
    return pd.DataFrame({"Name": ["Regular", "Call Up"], "PlayerName": ["Regular", "Call Up"],
                         "Team": ["NYY", "SEA"], "PA": [220, 12], "AB": [200, 11],
                         "H": [60, 4], "HR": [9, 1], "R": [30, 2], "RBI": [31, 3], "SB": [4, 0]})


def test_fetch_keeps_everyone_and_filters_on_read(actuals_dir, monkeypatch):
    calls = []

    def fake(stats, year, qual):
        calls.append(qual)
        return _api_frame()

    monkeypatch.setattr(D, "fetch_fg_leaders_actuals", fake)
    out = D.fetch_fangraphs_batting_actuals(year=2027, min_pa=50, force=True)
    assert calls == [0]                                        # asked for every player
    assert list(out["player_name"]) == ["Regular"]             # minimum applied to the return
    saved = pd.read_csv(actuals_dir / "batting_2027.csv")
    assert len(saved) == 2 and saved["_qual"].iloc[0] == 0 and "_fetched_at" in saved.columns
    # A second call inside the freshness window reads the file, for any minimum.
    allp = D.fetch_fangraphs_batting_actuals(year=2027, min_pa=0)
    assert calls == [0] and len(allp) == 2


def test_legacy_file_cannot_answer_a_request_for_everyone(actuals_dir):
    f = actuals_dir / "batting_2027.csv"
    _api_frame().iloc[:1].to_csv(f, index=False)               # old file: 50 PA minimum, no markers
    assert D._actuals_cache_meta(f, "bat")[0] == 50
    assert D._actuals_cache_usable(f, 2027, "bat", 50)
    assert not D._actuals_cache_usable(f, 2027, "bat", 0)


def test_stale_file_is_refetched_but_a_final_one_is_kept(actuals_dir):
    f = actuals_dir / "batting_2026.csv"
    df = _api_frame()
    df["_qual"] = 0
    df["_fetched_at"] = (datetime.now() - timedelta(days=3)).isoformat(timespec="seconds")
    df.to_csv(f, index=False)                                  # fetched after the 2026 season ended
    assert D._actuals_cache_usable(f, 2026, "bat", 0)
    g = actuals_dir / "batting_2099.csv"
    df.to_csv(g, index=False)                                  # three days old, season not over
    assert not D._actuals_cache_usable(g, 2099, "bat", 0)
    assert D.actuals_fetched_at(2099, "bat") is not None
    assert D.actuals_fetched_at(2098, "bat") is None
