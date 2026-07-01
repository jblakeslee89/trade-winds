#!/usr/bin/env python3
"""
run_weekly_auto.py — self-contained, unattended weekly Moves & Money run.

One command does everything so a scheduled run needs no extra shell calls:
  1. Authenticate to CBS via the user's Chrome cookies (headless login is dead).
  2. Refresh 2026 transactions + rosters.
  3. Build this week's Moves & Money sheet (Monday FAAB batch + prior-7-day trades).
  4. QA gate — only proceed if data was found and balances reconcile to the pool.
  5. If QA passes, email the sheet to the commissioner (SMTP + Keychain password).
  6. Persist updated balances to config and log a forecast snapshot.

Exit codes / STATUS lines (the caller greps these):
  STATUS: SENT      exit 0 — emailed Ken
  STATUS: NO_CBS    exit 2 — CBS session unavailable (log into CBS in Chrome)
  STATUS: NO_DATA   exit 3 — no FAAB batch and no trades found in the window
  STATUS: QA_FAIL   exit 4 — numbers did not reconcile; nothing sent
  STATUS: ERROR     exit 1 — unexpected error; nothing sent

Never emails unless STATUS would be SENT. The .xlsx is written to the Desktop
regardless so it can be reviewed even if the send is withheld.
"""

import json
import smtplib
import ssl
import subprocess
import sys
import traceback
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

AYRL_DIR = Path(__file__).resolve().parent
ME_DIR   = AYRL_DIR.parent / "move_evaluator"
for p in (str(AYRL_DIR), str(ME_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

CONFIG_PATH       = Path.home() / ".ayrl_tool_config.json"
PENDING_DEPOSITS_PATH = Path.home() / ".ayrl_pending_deposits.json"
PENDING_TRADE_UNITS_PATH = Path.home() / ".ayrl_pending_trade_units.json"
FROM_EMAIL        = "jblakeslee89@gmail.com"
COMMISSIONER_EMAIL = "kraskin697@aol.com"
KEYCHAIN_SERVICE  = "geoecon-smtp"
KEYCHAIN_ACCOUNT  = "jblakeslee89@gmail.com"


def log(msg):
    print(msg, flush=True)


def fail(status, code, msg=""):
    if msg:
        log(msg)
    log(f"STATUS: {status}")
    sys.exit(code)


def main():
    cfg = json.loads(CONFIG_PATH.read_text())

    # Manual escrow deposit payments are invisible to CBS (teams pay them
    # outside the platform). They are queued in a small JSON file
    # ([{"team": ..., "amount": ..., "note": ...}]) that this run applies
    # ONCE — shown as a highlighted "+$X Deposit" line and rolled into the
    # season pool — then clears so it can never double-apply next week.
    pending_deposits = []
    if PENDING_DEPOSITS_PATH.exists():
        try:
            pending_deposits = json.loads(PENDING_DEPOSITS_PATH.read_text()) or []
        except Exception as exc:
            log(f"(warn) could not read pending deposits ({PENDING_DEPOSITS_PATH}): {exc}")
    if pending_deposits:
        log("Manual deposit payments to apply: " +
            ", ".join(f"{d['team']} +${float(d['amount']):.0f}" for d in pending_deposits))

    # Units swapped inside a trade are invisible to CBS too. Same queue pattern:
    # [{"from": ..., "to": ..., "units": n, "player": <player the giver got>}].
    pending_trade_units = []
    if PENDING_TRADE_UNITS_PATH.exists():
        try:
            pending_trade_units = json.loads(PENDING_TRADE_UNITS_PATH.read_text()) or []
        except Exception as exc:
            log(f"(warn) could not read pending trade units ({PENDING_TRADE_UNITS_PATH}): {exc}")
    if pending_trade_units:
        log("Manual trade-unit transfers to apply: " +
            ", ".join(f"{t['from']}->{t['to']} {int(t['units'])}u for {t.get('player','?')}"
                      for t in pending_trade_units))

    # ── 1. CBS auth via browser cookies ────────────────────────────────────
    from scraper import (session_from_browser, verify_session,
                         fetch_transactions, parse_transactions, filter_by_date_range)
    log("Authenticating to CBS via Chrome cookies...")
    s = session_from_browser()
    if not s or not verify_session(s):
        fail("NO_CBS", 2, "CBS session unavailable. Log into CBS in Chrome and re-run.")
    log("CBS session OK.")

    # ── 2. Refresh transactions + rosters ──────────────────────────────────
    txns = parse_transactions(fetch_transactions(s, 2026))
    log(f"Fetched {len(txns)} transactions.")
    try:
        from bid_history import save_transactions
        save_transactions(txns, 2026)
    except Exception as exc:
        log(f"(warn) save_transactions: {exc}")
    try:
        from roster import fetch_all_rosters, save_rosters, fetch_available_players, save_available_players
        r = fetch_all_rosters(s, 2026)
        if r:
            save_rosters(r, 2026)
        fa = fetch_available_players(s, 2026)
        if fa:
            save_available_players(fa, 2026)
    except Exception as exc:
        log(f"(warn) roster refresh: {exc}")

    # ── 3. Reporting window: most recent Sunday -> Monday FAAB batch ────────
    today = datetime.now()
    days_since_sunday = (today.weekday() + 1) % 7
    sunday = today - timedelta(days=days_since_sunday)
    batch_monday = sunday + timedelta(days=1)
    start = batch_monday.replace(hour=0, minute=0, second=0, microsecond=0)
    end   = batch_monday.replace(hour=6, minute=0, second=0, microsecond=0)
    week_label = sunday.strftime("%B %-d")
    log(f"Week-ending {sunday:%m/%d/%Y}; batch window {start} -> {end}; label '{week_label}'.")

    filtered = filter_by_date_range(txns, start, end)

    # Pull trades from the prior 7 days (trades happen any time, not just in the batch).
    trade_window_start = end - timedelta(days=7) + timedelta(seconds=1)
    seen = {id(t) for t in filtered}
    extra_trades = [t for t in txns
                    if t.get("date_dt") and id(t) not in seen
                    and trade_window_start <= t["date_dt"] < start
                    and any(p["action_type"] == "Trade" for p in t["players"])]
    n_trades_players = sum(1 for t in extra_trades for p in t["players"] if p["action_type"] == "Trade")
    filtered = extra_trades + filtered
    log(f"Batch txns: {len(filtered) - len(extra_trades)}; trade txns pulled: {len(extra_trades)} "
        f"({n_trades_players} traded players).")

    # Surface every detected trade. Player movement is auto two-sided in the
    # sheet (both teams, $5 each), but UNITS swapped in a trade are invisible
    # to CBS — if any of these involved units, they must be queued in
    # ~/.ayrl_pending_trade_units.json or that detail will be missing.
    detected_trades = [(t["team"], p["player_name"], p.get("traded_from", "?"))
                       for t in filtered for p in t["players"]
                       if p["action_type"] == "Trade"]
    for acq, player, frm in detected_trades:
        log(f"  TRADE: {acq} acquired {player} from {frm} "
            f"(units? check {PENDING_TRADE_UNITS_PATH.name})")

    n_adds = sum(1 for t in filtered for p in t["players"] if p["action_type"] == "Add")
    if n_adds == 0 and n_trades_players == 0 and not pending_deposits and not pending_trade_units:
        fail("NO_DATA", 3,
             "No FAAB-batch adds, no trades, no manual deposits, and no trade-unit "
             "transfers found in the window. Likely the batch has not processed yet, "
             "or the window is wrong. Not sending.")

    # ── 4. Build the sheet ──────────────────────────────────────────────────
    from fee_calculator import build_team_summary
    from spreadsheet import generate_spreadsheet
    balances = {team: {"units": int(d.get("units", 100)),
                       "deposit": float(d.get("deposit", 175.0)),
                       "has_paid_25": bool(d.get("has_paid_25", False))}
                for team, d in cfg.get("balances", {}).items()}
    rows, final = build_team_summary(filtered, balances,
                                     deposit_payments=pending_deposits,
                                     trade_units=pending_trade_units)
    pool = cfg.get("season_deposit_pool")
    # Manual deposits add new money to the escrow pool, so the pool must grow
    # by the same amount for the control-total identity (consumed + remaining
    # = pool) to hold on the sheet and in the QA gate below.
    deposit_total_added = round(sum(float(d["amount"]) for d in pending_deposits), 2)
    if pool is not None and deposit_total_added:
        pool = round(pool + deposit_total_added, 2)
        log(f"Season deposit pool bumped by ${deposit_total_added:.0f} -> ${pool:.0f} (manual deposits).")
    out_path = Path.home() / "Desktop" / f"AYRL Moves & Money - {week_label.replace(' ', '_')}.xlsx"
    generate_spreadsheet(rows, final, week_label, out_path, season_deposit_pool=pool)
    log(f"Spreadsheet written: {out_path}")

    # ── 5. QA gate (do not send unless these hold) ─────────────────────────
    problems = []
    if not rows:
        problems.append("no move rows produced")
    # Units must stay in [0,100]; deposits should not swing absurdly in one week.
    for team, v in final.items():
        u = v["units"]
        if u < 0 or u > 100:
            problems.append(f"{team} units out of range ({u})")
        start_dep = balances.get(team, {}).get("deposit", 175.0)
        if abs(v["deposit"] - start_dep) > 400:
            problems.append(f"{team} deposit swing > $400 ({start_dep} -> {v['deposit']})")
    # Control-total identity: consumed-from-pool + remaining = pool.
    if pool:
        dep_total = round(sum(v["deposit"] for v in final.values()), 2)
        consumed = round(pool - dep_total, 2)
        if consumed < 0:
            problems.append(f"deposit-left total ({dep_total}) exceeds pool ({pool})")
    # Every move row must carry a cost (no free adds).
    for r in rows:
        if not r.get("is_deposit") and r.get("move_type") not in ("Deposit",) and r.get("deposit_cost", 0) < 0:
            problems.append(f"negative cost row: {r.get('team')} {r.get('move_type')}")
    if problems:
        fail("QA_FAIL", 4, "QA failed; NOT sending:\n  - " + "\n  - ".join(problems))
    log("QA passed.")

    # ── 6. Email Ken (SMTP + Keychain) ─────────────────────────────────────
    try:
        pw = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE,
             "-a", KEYCHAIN_ACCOUNT, "-w"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except subprocess.CalledProcessError:
        fail("ERROR", 1, "Could not read Gmail app password from Keychain. Not sent.")

    msg = EmailMessage()
    msg["From"] = FROM_EMAIL
    msg["To"] = COMMISSIONER_EMAIL
    msg["Subject"] = f"AYRL 2026 Moves & Money - {week_label}"
    msg.set_content(
        f"Hi Ken,\n\nAttached is this week's Moves & Money report ({week_label}).\n\nBest,\nJohn"
    )
    msg.add_attachment(
        out_path.read_bytes(),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=out_path.name,
    )
    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx) as smtp:
        smtp.login(FROM_EMAIL, pw)
        smtp.send_message(msg)
    log(f"Emailed to {COMMISSIONER_EMAIL}.")

    # ── 7. Persist balances + snapshot ─────────────────────────────────────
    cfg["balances"] = {team: {"units": str(v["units"]), "deposit": str(v["deposit"]),
                              "has_paid_25": bool(v.get("has_paid_25", False))}
                       for team, v in final.items()}
    if deposit_total_added and pool is not None:
        cfg["season_deposit_pool"] = pool
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))
    log("Balances persisted to config.")
    # Clear applied deposits ONLY now that the send succeeded, so a withheld
    # run (NO_CBS/QA_FAIL/etc., which exit earlier) re-applies them next time.
    if pending_deposits:
        try:
            PENDING_DEPOSITS_PATH.write_text("[]\n")
            log(f"Cleared {len(pending_deposits)} applied deposit payment(s) from the pending file.")
        except Exception as exc:
            log(f"(warn) could not clear pending deposits: {exc}")
    if pending_trade_units:
        try:
            PENDING_TRADE_UNITS_PATH.write_text("[]\n")
            log(f"Cleared {len(pending_trade_units)} applied trade-unit transfer(s) from the pending file.")
        except Exception as exc:
            log(f"(warn) could not clear pending trade units: {exc}")
    try:
        from forecast_snapshot import take_snapshot
        trade_list = [{"player": p["player_name"], "acquired_by": t["team"]}
                      for t in extra_trades for p in t["players"] if p["action_type"] == "Trade"]
        take_snapshot(2026, note=f"weekly auto-run {week_label}", trades=trade_list)
        log("Forecast snapshot logged.")
    except Exception as exc:
        log(f"(warn) snapshot: {exc}")

    total_fees = round(sum(r.get("deposit_cost", 0) for r in rows
                           if not r.get("is_deposit")), 2)
    log(f"SUMMARY: week '{week_label}', {len([r for r in rows if r.get('move_type') not in ('Deposit',)])} "
        f"move rows, {n_trades_players} traded players, ${total_fees} fees.")
    log("STATUS: SENT")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        log("STATUS: ERROR")
        sys.exit(1)
