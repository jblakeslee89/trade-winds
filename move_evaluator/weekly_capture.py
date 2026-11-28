"""
weekly_capture.py -- save each week's inputs and score every league move.

Why this exists (audit/2026/REPORT.md, audit/2026/POST_FIX_REVIEW.md): the
2026 audit could rebuild what the tool believed on only three dates, because
the rest-of-season projection files are overwritten on every refresh and
rosters were never saved. And only 3 of Trade Winds' 85 adds were ever run
through the evaluator, so there was almost nothing to grade it on.

Each run does three things:

  1. Refresh: rosters, transactions and standings from CBS (using the CBS
     login already in Chrome, the same way the weekly email does), Steamer
     rest-of-season projections and year-to-date stats from Fangraphs, the
     closer chart, and a forecast snapshot.
  2. Archive: a compressed, dated copy of every input under
     data/weekly/<year>/<date>/, with a manifest of what was saved, how old
     each file was, and which refresh steps failed.
  3. Score: every add, drop and swap in the league since the last run goes
     through the same valuation as the Move Evaluator and is appended to
     data/league_history/move_scores_<year>.jsonl. Each move is scored once,
     the first time it is seen, so the record shows what the tool believed
     within a few days of the move.

Run:
  /opt/anaconda3/bin/python3 move_evaluator/weekly_capture.py
      --dry-run      show what would be saved and scored; changes nothing
      --no-fetch     skip the refresh; archive and score from files on disk
      --no-snapshot  skip the forecast snapshot
      --since DATE   score moves from DATE (default: 10 days back)
      --force        run outside the season window
      --restore DATE --to DIR   unpack an archived week for a re-run

Schedule: com.tradewinds.weekly-capture.plist in this folder runs it Monday
at 03:30, half an hour after the Moves & Money email.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sys
from datetime import date, datetime, timedelta
from itertools import zip_longest
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from league_config import current_year, season_dates  # noqa: E402

DATA_DIR = BASE_DIR / "data"
WEEKLY_DIR = DATA_DIR / "weekly"
HISTORY_DIR = DATA_DIR / "league_history"
AYRL_DIR = BASE_DIR.parent / "ayrl_tool"

# Days after the last regular-season day the job keeps running, so the final
# week's moves and the final standings are captured.
SEASON_TAIL_DAYS = 7
DEFAULT_LOOKBACK_DAYS = 10


def scores_path(year: int) -> Path:
    return HISTORY_DIR / f"move_scores_{year}.jsonl"


def capture_files(year: int) -> list[tuple[str, Path]]:
    """(label, file) for every input the archive keeps."""
    proj = DATA_DIR / "projections"
    return [
        ("steamer_ros_batting", proj / "steamer_ros_batting.csv"),
        ("steamer_ros_pitching", proj / "steamer_ros_pitching.csv"),
        ("zipsdc_ros_batting", proj / "zipsdc_ros_batting.csv"),
        ("zipsdc_ros_pitching", proj / "zipsdc_ros_pitching.csv"),
        ("depthcharts_ros_batting", proj / "depthcharts_ros_batting.csv"),
        ("depthcharts_ros_pitching", proj / "depthcharts_ros_pitching.csv"),
        ("actuals_batting", DATA_DIR / "actuals" / f"batting_{year}.csv"),
        ("actuals_pitching", DATA_DIR / "actuals" / f"pitching_{year}.csv"),
        ("rosters", DATA_DIR / "rosters" / f"rosters_{year}.json"),
        ("standings", HISTORY_DIR / f"standings_{year}.json"),
        ("transactions", HISTORY_DIR / f"transactions_{year}.json"),
        ("closer_chart", DATA_DIR / "closer_monkey" / "depth_chart.json"),
    ]


def in_capture_window(year: int, today: date) -> bool:
    start, end = season_dates(year)
    return start <= today <= end + timedelta(days=SEASON_TAIL_DAYS)


# ---------------------------------------------------------------------------
# 1. Refresh
# ---------------------------------------------------------------------------

def refresh_inputs(year: int, snapshot: bool = True) -> dict[str, str]:
    """Bring every input up to date. Returns {step: "ok ..." | "failed: ..."};
    one step failing never stops the others."""
    status: dict[str, str] = {}

    def step(name: str, fn):
        try:
            status[name] = "ok" + (f": {msg}" if (msg := fn()) else "")
        except Exception as exc:
            status[name] = f"failed: {exc}"
        print(f"[capture] {name}: {status[name]}")

    # CBS, through the login already in Chrome (no password is read or stored).
    session = None

    def _cbs_session():
        nonlocal session
        if str(AYRL_DIR) not in sys.path:
            sys.path.insert(0, str(AYRL_DIR))
        import scraper
        session = scraper.session_from_browser()
        if session is None or not scraper.verify_session(session):
            session = None
            raise RuntimeError("no working CBS login in Chrome; sign in to CBS and rerun")

    def _rosters():
        from roster import fetch_all_rosters, save_rosters
        rosters = fetch_all_rosters(session, year)
        if not rosters:
            raise RuntimeError("no roster data returned")
        save_rosters(rosters, year)
        return f"{len(rosters)} teams, {sum(len(v) for v in rosters.values())} players"

    def _transactions():
        import scraper
        from bid_history import save_transactions
        txns = scraper.parse_transactions(scraper.fetch_transactions(session, year=year))
        if not txns:
            raise RuntimeError("no transactions parsed")
        save_transactions(txns, year)
        return f"{len(txns)} transactions"

    def _standings():
        import scrape_standings as ss
        parsed = ss.fetch_live_standings(session, year)
        if not parsed.get("num_teams"):
            raise RuntimeError("standings page parsed to zero teams")
        ss.save_live_standings(parsed, year)
        return f"{parsed['num_teams']} teams"

    step("cbs_login", _cbs_session)
    if session is not None:
        step("rosters", _rosters)
        step("transactions", _transactions)
        step("standings", _standings)
    else:
        for name in ("rosters", "transactions", "standings"):
            status[name] = "skipped: no CBS login"

    def _steamer():
        import projections
        projections._refresh_steamer_ros_if_stale(max_age_hours=20)
        f = DATA_DIR / "projections" / "steamer_ros_batting.csv"
        age_h = (datetime.now().timestamp() - f.stat().st_mtime) / 3600.0
        if age_h > 20:
            raise RuntimeError(f"file is still {age_h:.0f} hours old after the refresh")

    def _actuals():
        import data_fetcher as df
        b = df.fetch_fangraphs_batting_actuals(year=year, min_pa=0)
        p = df.fetch_fangraphs_pitching_actuals(year=year, min_ip=0)
        if b.empty or p.empty:
            raise RuntimeError("Fangraphs returned no year-to-date stats")
        return f"{len(b)} batters, {len(p)} pitchers"

    def _closers():
        import closer_monkey
        data = closer_monkey.fetch_closer_data(force=True)
        if not data.get("depth_chart"):
            raise RuntimeError("no closer chart returned")
        return f"{len(data['depth_chart'])} clubs"

    step("steamer_ros", _steamer)
    step("ytd_stats", _actuals)
    step("closer_chart", _closers)

    if snapshot:
        def _snapshot():
            import forecast_snapshot as fs
            return fs.take_snapshot(year, note="weekly capture").name
        step("forecast_snapshot", _snapshot)
    return status


# ---------------------------------------------------------------------------
# 2. Archive
# ---------------------------------------------------------------------------

def _previous_manifest(root: Path, year: int, before: date) -> Optional[dict]:
    """The most recent manifest dated before `before`, or None."""
    base = root / str(year)
    if not base.is_dir():
        return None
    for d in sorted((p for p in base.iterdir() if p.is_dir()), reverse=True):
        if d.name < before.isoformat() and (d / "manifest.json").exists():
            try:
                return json.loads((d / "manifest.json").read_text())
            except Exception:
                continue
    return None


def archive_inputs(year: int, today: date, steps: Optional[dict] = None,
                   out_root: Optional[Path] = None) -> Path:
    """Compressed, dated copies of every input, plus manifest.json.

    The manifest records each file's size, when it was last modified, how
    many days old it was, and a content hash. A file identical to the one in
    the previous archive is not stored again: the manifest points back to
    the week that holds it ("same_as"). A file that keeps pointing back is a
    feed that has stopped updating.
    """
    root = out_root or WEEKLY_DIR
    out = root / str(year) / today.isoformat()
    out.mkdir(parents=True, exist_ok=True)
    prev = _previous_manifest(root, year, today) or {}
    files = {}
    for label, src in capture_files(year):
        if not src.exists():
            files[label] = {"saved": False, "reason": "missing"}
            continue
        raw = src.read_bytes()
        sha = hashlib.sha1(raw).hexdigest()
        mtime = datetime.fromtimestamp(src.stat().st_mtime)
        entry = {
            "saved": True, "file": src.name + ".gz", "source": str(src.relative_to(BASE_DIR)),
            "bytes": len(raw), "modified": mtime.isoformat(timespec="seconds"),
            "age_days": max(0.0, round((datetime.combine(today, datetime.min.time())
                                        + timedelta(days=1) - mtime).total_seconds() / 86400.0, 1)),
            "sha1": sha,
        }
        before = (prev.get("files") or {}).get(label) or {}
        if before.get("saved") and before.get("sha1") == sha:
            entry["same_as"] = before.get("same_as") or prev.get("date")
        else:
            with gzip.open(out / entry["file"], "wb", compresslevel=6) as gz:
                gz.write(raw)
        files[label] = entry
    manifest = {
        "year": year, "date": today.isoformat(),
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "refresh": steps or {}, "files": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return out


def restore(year: int, date_tag: str, dest: Path, src_root: Optional[Path] = None) -> list[Path]:
    """Unpack one archived week into `dest` (original file names) for a re-run."""
    root = src_root or WEEKLY_DIR
    src = root / str(year) / date_tag
    if not (src / "manifest.json").exists():
        raise FileNotFoundError(f"no archive for {date_tag} under {src.parent}")
    manifest = json.loads((src / "manifest.json").read_text())
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for entry in manifest.get("files", {}).values():
        if not entry.get("saved"):
            continue
        gz = root / str(year) / (entry.get("same_as") or date_tag) / entry["file"]
        target = dest / entry["file"][:-3]
        with gzip.open(gz, "rb") as f_in, open(target, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        out.append(target)
    return out


# ---------------------------------------------------------------------------
# 3. Score
# ---------------------------------------------------------------------------

def load_transactions(year: int) -> list[dict]:
    f = HISTORY_DIR / f"transactions_{year}.json"
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text())
    except Exception:
        return []


def moves_from_transactions(txns: list[dict], since: date, until: date) -> list[dict]:
    """One move per add or drop in the window.

    A transaction's adds and drops are paired in order (CBS lists them that
    way): add + drop is a swap, a lone add is an add, a lone drop is a drop.
    An add made alongside an IL or minors move is an add; the other player
    stays on the roster and is only named. Activations and trades are not
    scored here.
    """
    moves = []
    for t in txns:
        try:
            d = date.fromisoformat(str(t.get("date_dt", ""))[:10])
        except ValueError:
            continue
        if not (since <= d <= until):
            continue
        players = t.get("players", []) or []
        adds = [p for p in players if p.get("action_type") == "Add"]
        drops = [p for p in players if p.get("action_type") == "Drop"]
        shelved = [p.get("player_name") for p in players
                   if p.get("action_type") in ("IL", "Minors")]
        for a, dr in zip_longest(adds, drops):
            name_in = (a or {}).get("player_name") or None
            name_out = (dr or {}).get("player_name") or None
            if not name_in and not name_out:
                continue
            kind = "swap" if (name_in and name_out) else ("add" if name_in else "drop")
            moves.append({
                "key": f"{t.get('date_dt')}|{t.get('team')}|{name_in or ''}|{name_out or ''}",
                "tx_date": d.isoformat(), "tx_time": t.get("date_dt"),
                "team": t.get("team"), "kind": kind,
                "player_in_name": name_in, "player_out_name": name_out,
                "position_in": (a or {}).get("position"),
                "units_paid": (a or {}).get("units_bid"),
                "shelved_with": shelved or None,
                "fee": t.get("cost"),
            })
    return moves


def scored_keys(path: Path) -> set[str]:
    keys: set[str] = set()
    if not path.exists():
        return keys
    for line in path.read_text().splitlines():
        try:
            k = json.loads(line).get("key")
        except Exception:
            continue
        if k:
            keys.add(k)
    return keys


def score_moves(year: int, moves: list[dict], today: date,
                path: Optional[Path] = None) -> dict:
    """Score each move not already in the log and append it. Returns counts."""
    import evaluator as ev
    path = path or scores_path(year)
    done = scored_keys(path)
    todo = [m for m in moves if m["key"] not in done]
    counts = {"in_window": len(moves), "already_scored": len(moves) - len(todo),
              "scored": 0, "not_in_projections": 0, "failed": 0}
    if not todo:
        return counts
    ctx = ev.league_move_context(year)
    for m in todo:
        try:
            tx_date = date.fromisoformat(m["tx_date"])
            units = m.get("units_paid")
            result = ev.score_league_move(
                m["player_in_name"], m["player_out_name"],
                units_paid=int(units) if units is not None else None,
                tx_date=tx_date, context=ctx)
            missing = [n for n, p in ((m["player_in_name"], result.player_in),
                                      (m["player_out_name"], result.player_out))
                       if n and p is None]
            if missing:
                counts["not_in_projections"] += 1
            rec = ev.log_evaluation(result, year, source="weekly", path=path,
                                    lag_days=(today - tx_date).days,
                                    not_in_projections=missing or None, **m)
            counts["scored" if rec else "failed"] += 1
        except Exception as exc:
            counts["failed"] += 1
            print(f"[capture] could not score {m['key']}: {exc}")
    return counts


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(year: Optional[int] = None, today: Optional[date] = None, fetch: bool = True,
        snapshot: bool = True, since: Optional[date] = None, force: bool = False,
        dry_run: bool = False) -> dict:
    today = today or date.today()
    year = year or current_year(today)
    report: dict = {"year": year, "date": today.isoformat()}
    if not force and not in_capture_window(year, today):
        start, end = season_dates(year)
        report["status"] = (f"idle: {today} is outside the {year} season "
                            f"({start} to {end}); nothing saved")
        print(f"[capture] {report['status']}")
        return report

    since = since or today - timedelta(days=DEFAULT_LOOKBACK_DAYS)
    if dry_run:
        moves = moves_from_transactions(load_transactions(year), since, today)
        done = scored_keys(scores_path(year))
        report["status"] = "dry run"
        report["files"] = {label: ("present" if f.exists() else "missing")
                           for label, f in capture_files(year)}
        report["moves"] = {"in_window": len(moves),
                           "unscored": sum(1 for m in moves if m["key"] not in done)}
        print(json.dumps(report, indent=2))
        return report

    steps = refresh_inputs(year, snapshot=snapshot) if fetch else {"refresh": "skipped (--no-fetch)"}
    out = archive_inputs(year, today, steps)
    moves = moves_from_transactions(load_transactions(year), since, today)
    counts = score_moves(year, moves, today)

    manifest = json.loads((out / "manifest.json").read_text())
    manifest["moves"] = counts
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))

    failed = [k for k, v in steps.items() if str(v).startswith("failed")]
    saved = sum(1 for v in manifest["files"].values() if v.get("saved"))
    unchanged = sorted(k for k, v in manifest["files"].items() if v.get("same_as"))
    report.update({"status": "ok" if not failed else "partial", "archive": str(out),
                   "files_saved": saved, "files_unchanged": unchanged,
                   "refresh_failed": failed, "moves": counts})
    print(f"[capture] {report['status']}: {saved} files archived to {out}; "
          f"{counts['scored']} moves scored ({counts['already_scored']} already on file, "
          f"{counts['not_in_projections']} with a player missing from projections)"
          + (f"; unchanged since the last archive: {', '.join(unchanged)}" if unchanged else "")
          + (f"; refresh steps that failed: {', '.join(failed)}" if failed else ""))
    return report


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Save the week's inputs and score every league move.")
    ap.add_argument("--year", type=int)
    ap.add_argument("--since", help="score moves from this date (YYYY-MM-DD)")
    ap.add_argument("--no-fetch", action="store_true", help="archive and score from files on disk")
    ap.add_argument("--no-snapshot", action="store_true", help="skip the forecast snapshot")
    ap.add_argument("--dry-run", action="store_true", help="report only; change nothing")
    ap.add_argument("--force", action="store_true", help="run outside the season window")
    ap.add_argument("--restore", metavar="DATE", help="unpack the archive for DATE")
    ap.add_argument("--to", metavar="DIR", help="where --restore unpacks to")
    args = ap.parse_args(argv)

    if args.restore:
        if not args.to:
            ap.error("--restore needs --to DIR")
        files = restore(args.year or current_year(), args.restore, Path(args.to))
        print(f"[capture] restored {len(files)} files to {args.to}")
        return 0

    report = run(year=args.year, fetch=not args.no_fetch, snapshot=not args.no_snapshot,
                 since=date.fromisoformat(args.since) if args.since else None,
                 force=args.force, dry_run=args.dry_run)
    return 1 if report.get("status") == "partial" else 0


if __name__ == "__main__":
    sys.exit(main())
