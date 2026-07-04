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
  STATUS: ERROR     exit 1 - unexpected error; nothing sent

Never emails unless STATUS would be SENT. The .xlsx is written to the Desktop
regardless so it can be reviewed even if the send is withheld.
"""

import argparse
import subprocess
import sys
import traceback
from pathlib import Path

AYRL_DIR = Path(__file__).resolve().parent
if str(AYRL_DIR) not in sys.path:
    sys.path.insert(0, str(AYRL_DIR))

import weekly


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
    args = parser.parse_args()

    result = weekly.run_weekly(
        week_ending=args.week_ending,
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
    try:
        weekly.send_report_email(result)
    except RuntimeError as exc:
        fail("ERROR", 1, f"{exc} Not sent.")
    log(f"Emailed to {weekly.COMMISSIONER_EMAIL}.")

    # ── Persist balances + pool, clear applied queues, snapshot ────────
    weekly.persist_balances(result, log=log)

    log(f"SUMMARY: {result.message}")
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
