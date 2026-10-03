#!/usr/bin/env python3
"""
run_weekly_auto.py - thin CLI wrapper around weekly.py for unattended runs.

All logic lives in weekly.py (the shared engine also used by the dashboard's
Moves & Money tab). This wrapper only handles argv, the STATUS stdout
contract, exit codes, and a macOS notification per terminal status, so
launchd/cron callers keep working unchanged.

Usage:
  run_weekly_auto.py [--week-ending MM/DD/YYYY] [--reclass-il "Team:Player[:Label]"]...

Exit codes / STATUS lines (the caller greps these):
  STATUS: SENT      exit 0 - emailed Ken
  STATUS: NO_CBS    exit 2 - CBS session unavailable (log into CBS in Chrome)
  STATUS: NO_DATA   exit 3 - no FAAB batch and no trades found in the window
  STATUS: QA_FAIL   exit 4 - numbers did not reconcile; nothing sent
  STATUS: DUPLICATE exit 5 - this window was already sent; nothing sent
                             (rerun with --force to send anyway)
  STATUS: ERROR     exit 1 - unexpected error; nothing sent
  STATUS: CHECK_OK / CHECK_FAIL  exit 0 / 6 - --check preflight only

Never emails unless STATUS would be SENT. The .xlsx is written to the Desktop
regardless so it can be reviewed even if the send is withheld.
"""

import argparse
import smtplib
import subprocess
import sys
import traceback
from pathlib import Path

AYRL_DIR = Path(__file__).resolve().parent
if str(AYRL_DIR) not in sys.path:
    sys.path.insert(0, str(AYRL_DIR))

import weekly

# Every SENT run records its reporting-window key here; a later run with the
# same key refuses to send (STATUS: DUPLICATE) unless --force is passed. This
# is the guard against double emails from overlapping schedulers/manual runs
# (Ken got three "July 15" sheets on 2026-07-16, each re-deducting balances).
SENT_MARKER_PATH = AYRL_DIR / ".ayrl_last_sent.json"


def log(msg):
    print(msg, flush=True)


def notify(title, message):
    """macOS notification via osascript; best-effort, never fatal."""
    try:
        safe_title = title.replace('"', "'")
        safe_msg = message.replace('"', "'").replace("\n", " ")[:200]
        subprocess.run(
            ["osascript", "-e",
             f'display notification "{safe_msg}" with title "{safe_title}"'],
            capture_output=True, timeout=10,
        )
    except Exception:
        pass


def fail(status, code, msg="", notify_msg=None):
    if msg:
        log(msg)
    notify(f"AYRL Weekly: {status}", notify_msg or msg or status)
    log(f"STATUS: {status}")
    sys.exit(code)


def parse_window(spec):
    """Parse an explicit window 'START,END' where each endpoint is
    'MM/DD/YYYY[ HH:MM]' (or ISO). Returns (start_dt, end_dt) or None."""
    if not spec:
        return None
    from datetime import datetime
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 2:
        raise SystemExit("--window must be 'START,END' (two comma-separated datetimes)")

    def _p(s):
        for fmt in ("%m/%d/%Y %H:%M", "%m/%d/%Y", "%Y-%m-%dT%H:%M",
                    "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                continue
        raise SystemExit(f"--window: could not parse datetime '{s}'")

    return (_p(parts[0]), _p(parts[1]))


def load_sent_marker():
    import json
    try:
        return json.loads(SENT_MARKER_PATH.read_text())
    except Exception:
        return {}


def record_sent(key, label):
    import json
    from datetime import datetime
    marker = load_sent_marker()
    marker[key] = {"label": label, "sent_at": datetime.now().isoformat(timespec="seconds")}
    try:
        SENT_MARKER_PATH.write_text(json.dumps(marker, indent=2))
    except Exception as exc:
        log(f"(warn) could not record sent marker: {exc}")


def parse_reclass(specs):
    """Parse repeated --reclass-il 'Team:Player[:Label]' specs."""
    out = []
    for spec in specs:
        parts = spec.split(":")
        if len(parts) < 2:
            log(f"WARN: ignoring --reclass-il '{spec}' "
                f"(expected 'Team:Player[:Label]')")
            continue
        label = parts[2].strip() if len(parts) >= 3 and parts[2].strip() else "IL"
        out.append({"team": parts[0].strip(), "player": parts[1].strip(),
                    "label": label})
    return out


def run_check():
    """--check: verify CBS session + SMTP login, then exit. Sends nothing."""
    problems = []
    try:
        import scraper
        session = scraper.session_from_browser()
        cbs_ok = bool(session is not None and scraper.verify_session(session))
    except Exception as exc:
        cbs_ok = False
        log(f"(check) CBS probe raised {type(exc).__name__}: {exc}")
    log(f"CHECK cbs: {'OK' if cbs_ok else 'FAIL'}")
    if not cbs_ok:
        problems.append("CBS: log into CBS in Chrome.")

    smtp_ok, detail = weekly.check_smtp_login()
    log(f"CHECK smtp: {'OK' if smtp_ok else 'FAIL'} - {detail}")
    if not smtp_ok:
        problems.append("Email: Gmail login rejected; renew the app password.")

    if problems:
        fail("CHECK_FAIL", 6, notify_msg=" ".join(problems))
    notify("AYRL Weekly: CHECK OK", "CBS session and Gmail login both work.")
    log("STATUS: CHECK_OK")
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(
        description="Unattended weekly AYRL Moves & Money run.")
    parser.add_argument("--week-ending", dest="week_ending",
                        help="Sunday date of the week-ending label "
                             "(MM/DD/YYYY). Defaults to the most recent "
                             "Sunday's Monday FAAB batch.")
    parser.add_argument("--reclass-il", dest="reclass_il", action="append",
                        default=[],
                        help='Reclassify a Drop as an IL-type $5 move. '
                             'Format: "Team Name:Player Name[:Label]" '
                             '(Label defaults to IL; use BL for bereavement, '
                             'PL for paternity). Repeatable.')
    parser.add_argument("--window", dest="window",
                        help="Explicit reporting window "
                             "'START,END' as 'MM/DD/YYYY[ HH:MM]' each. "
                             "Overrides --week-ending; for off-cycle batches "
                             "like an All-Star-week pickup. No prior-trade "
                             "lookback is added in this mode.")
    parser.add_argument("--week-label", dest="week_label",
                        help="Report label for the email subject and filename "
                             "(e.g. 'July 15'). Defaults to the window/Sunday "
                             "label.")
    parser.add_argument("--force", action="store_true",
                        help="Send even if this reporting window was already "
                             "sent (overrides the duplicate guard).")
    parser.add_argument("--mark-sent", action="store_true",
                        help="Run the full pipeline but skip the email; "
                             "record the sent marker and persist balances. "
                             "Use after the report was emailed to Ken "
                             "manually, so the auto run does not resend.")
    parser.add_argument("--check", action="store_true",
                        help="Preflight only: verify the CBS session in "
                             "Chrome and the Gmail SMTP login. Sends "
                             "nothing, writes nothing.")
    args = parser.parse_args()

    # ── Season guard ────────────────────────────────────────────────────
    # Only weeks inside the MLB regular season get a report. The window
    # comes from league_config (season_start / season_end per year), so the
    # job needs no edit at rollover: add the new year's LeagueConfig and it
    # starts with the first week-ending Sunday on or after Opening Day.
    # Off-season runs (October through March) exit quietly as NO_DATA.
    try:
        _target_sunday = weekly.compute_week_window(args.week_ending).sunday.date()
    except Exception:
        _target_sunday = None
    if _target_sunday:
        from league_config import season_dates
        _open, _last = season_dates(_target_sunday.year)
        if _target_sunday > _last:
            fail("NO_DATA", 3,
                 f"Season over: week-ending {_target_sunday} is after the "
                 f"{_target_sunday.year} season's last day ({_last}). Nothing "
                 f"sent. The job resumes automatically next season.",
                 notify_msg="AYRL season over. Weekly run idle until next season.")
        if _target_sunday < _open:
            fail("NO_DATA", 3,
                 f"Pre-season: week-ending {_target_sunday} is before Opening "
                 f"Day ({_open}). Nothing sent.",
                 notify_msg="AYRL pre-season. Weekly run idle.")

    # ── Preflight (--check) ─────────────────────────────────────────────
    # The two things that break an unattended send both need John's hands
    # (a lapsed CBS login in Chrome, a rejected Gmail app password), so
    # check them while he can still fix them, not at 3 AM.
    if args.check:
        run_check()

    # ── Duplicate guard ─────────────────────────────────────────────────
    # Key the run on its reporting window; refuse a second send of the
    # same window unless --force. Keeps overlapping schedulers or a manual
    # rerun from emailing Ken twice and re-deducting balances.
    window = parse_window(args.window)
    if window:
        sent_key = f"window:{window[0].isoformat()},{window[1].isoformat()}"
    elif _target_sunday:
        sent_key = f"week:{_target_sunday.isoformat()}"
    else:
        sent_key = None
    if sent_key and not args.force:
        prior = load_sent_marker().get(sent_key)
        if prior:
            fail("DUPLICATE", 5,
                 f"Window already sent as '{prior.get('label')}' at "
                 f"{prior.get('sent_at')}. Nothing sent. "
                 f"Rerun with --force to send anyway.",
                 notify_msg="Already sent this window. Nothing was sent.")

    result = weekly.run_weekly(
        week_ending=args.week_ending,
        window=window,
        week_label=args.week_label,
        reclass=parse_reclass(args.reclass_il),
        dry_run=False,
        log=log,
    )
    for w in result.warnings:
        log(f"(warn) {w}")

    if result.status == weekly.STATUS_NO_CBS:
        fail("NO_CBS", 2, result.message,
             notify_msg="Open Chrome, log into CBS, then Retry.")
    if result.status == weekly.STATUS_NO_DATA:
        fail("NO_DATA", 3, result.message + " Not sending.")
    if result.status == weekly.STATUS_QA_FAIL:
        fail("QA_FAIL", 4,
             "QA failed; NOT sending:\n  - "
             + "\n  - ".join(result.qa_problems),
             notify_msg="Numbers did not reconcile. Nothing was sent.")

    # ── Email Ken (SMTP + Keychain) ─────────────────────────────────────
    if args.mark_sent:
        log("(--mark-sent) Skipping email; report assumed sent manually.")
    else:
        try:
            weekly.send_report_email(result)
        except RuntimeError as exc:
            fail("ERROR", 1, f"{exc} Not sent.")
        except smtplib.SMTPAuthenticationError:
            fail("ERROR", 1,
                 f"Gmail rejected the app password for {weekly.FROM_EMAIL}. "
                 f"Not sent. The sheet is on the Desktop; after renewing the "
                 f"password, rerun this script to send it.",
                 notify_msg="Gmail rejected the app password. Nothing was "
                            "sent to Ken.")
        log(f"Emailed to {weekly.COMMISSIONER_EMAIL}.")
    if sent_key:
        record_sent(sent_key, result.week_label)

    # ── Persist balances + pool, clear applied queues, snapshot ────────
    weekly.persist_balances(result, log=log)

    log(f"SUMMARY: {result.message}")
    if args.mark_sent:
        notify("AYRL Weekly: MARKED SENT",
               f"Moves & Money '{result.week_label}' marked sent "
               f"(no email). ${result.total_fees:.0f} in fees.")
        log("STATUS: MARKED_SENT")
    else:
        notify("AYRL Weekly: SENT",
               f"Moves & Money '{result.week_label}' emailed to Ken. "
               f"${result.total_fees:.0f} in fees.")
        log("STATUS: SENT")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        notify("AYRL Weekly: ERROR", "Unexpected error. Nothing was sent.")
        log("STATUS: ERROR")
        sys.exit(1)
