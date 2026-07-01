"""
Headless weekly Moves & Money generator + emailer.
Usage: python3 generate_weekly.py [--from MM/DD/YYYY] [--to MM/DD/YYYY] [--email]
Defaults to current Monday-Sunday week.
"""

import json
import smtplib
import ssl
import subprocess
import sys
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from scraper import login, fetch_transactions, parse_transactions, filter_by_date_range
from fee_calculator import build_team_summary
from spreadsheet import generate_spreadsheet

CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
FROM_EMAIL = "jblakeslee89@gmail.com"
KEYCHAIN_SERVICE = "geoecon-smtp"
KEYCHAIN_ACCOUNT = "jblakeslee89@gmail.com"
COMMISSIONER_EMAIL = "kraskin697@aol.com"


def load_config():
    with open(CONFIG_PATH) as f:
        return json.load(f)


def save_config(cfg):
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)


def get_password_from_keychain() -> str:
    try:
        result = subprocess.run(
            [
                "security", "find-generic-password",
                "-s", KEYCHAIN_SERVICE,
                "-a", KEYCHAIN_ACCOUNT,
                "-w",
            ],
            capture_output=True, text=True, check=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError:
        print("ERROR: Could not retrieve Gmail app password from macOS Keychain.", file=sys.stderr)
        sys.exit(1)


def send_email(xlsx_path: Path, week_label: str):
    password = get_password_from_keychain()

    msg = EmailMessage()
    msg["From"] = FROM_EMAIL
    msg["To"] = COMMISSIONER_EMAIL
    msg["Subject"] = f"AYRL 2026 Moves & Money - {week_label}"
    msg.set_content(
        f"Hi Ken,\n\n"
        f"Attached is this week's Moves & Money report ({week_label}).\n\n"
        f"Best,\nJohn"
    )

    xlsx_data = xlsx_path.read_bytes()
    msg.add_attachment(
        xlsx_data,
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=xlsx_path.name,
    )

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context) as smtp:
        smtp.login(FROM_EMAIL, password)
        smtp.send_message(msg)

    print(f"Email sent to {COMMISSIONER_EMAIL}")


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--week-ending", dest="week_ending",
                        help="Sunday date of the week-ending label (MM/DD/YYYY). "
                             "Script filters to the Monday FAAB batch that follows.")
    parser.add_argument("--from-date", dest="from_date", help="[legacy] start date")
    parser.add_argument("--to-date", dest="to_date", help="[legacy] end date")
    parser.add_argument("--output", dest="output")
    parser.add_argument("--email", action="store_true", help="Email the spreadsheet to the commissioner")
    parser.add_argument("--open", dest="open_after", action="store_true",
                        help="Open the spreadsheet after generating (macOS `open`).")
    parser.add_argument("--reclass-il", dest="reclass_il", action="append", default=[],
                        help='Reclassify a Drop as IL ($5 reserve move). '
                             'Format: "Team Name:Player Name[:Label]" (Label defaults to IL; '
                             'use BL for bereavement leave, PL for paternity, etc.). Repeatable.')
    parser.add_argument("--trade-counter", dest="trade_counter", action="append", default=[],
                        help='Record the units-side of a trade (CBS only shows the player side). '
                             'Format: "Team:PlayerSent:UnitsReceived". '
                             'Example: "Globetrotters:Grant Holmes:2" means Globetrotters '
                             'traded Grant Holmes and received 2 FAAB units. Repeatable.')
    args = parser.parse_args()

    # Parse --trade-counter specs: list of (team, player_sent, units_received)
    trade_counters: list[tuple[str, str, int]] = []
    for spec in args.trade_counter:
        parts = spec.split(":")
        if len(parts) != 3:
            print(f"WARN: ignoring --trade-counter '{spec}' (expected 'Team:Player:Units')",
                  file=sys.stderr)
            continue
        try:
            units = int(parts[2].strip())
        except ValueError:
            print(f"WARN: ignoring --trade-counter '{spec}' (units not an int)", file=sys.stderr)
            continue
        trade_counters.append((parts[0].strip(), parts[1].strip(), units))

    # Parse --reclass-il "Team:Player[:Label]" specs.
    # reclass_labels: (team_lc, player_lc) -> display label (default "IL")
    reclass_labels: dict[tuple[str, str], str] = {}
    for spec in args.reclass_il:
        parts = spec.split(":")
        if len(parts) < 2:
            print(f"WARN: ignoring --reclass-il '{spec}' (expected 'Team:Player[:Label]')",
                  file=sys.stderr)
            continue
        t, p = parts[0], parts[1]
        label = parts[2].strip() if len(parts) >= 3 and parts[2].strip() else "IL"
        reclass_labels[(t.strip().lower(), p.strip().lower())] = label
    reclass_keys = set(reclass_labels.keys())

    today = datetime.now()

    # Preferred logic: --week-ending Sunday => filter to the Monday FAAB batch
    # (midnight Monday to 6 AM Monday) after that Sunday.
    if args.week_ending:
        sunday = datetime.strptime(args.week_ending, "%m/%d/%Y")
        batch_monday = sunday + timedelta(days=1)
        start = batch_monday.replace(hour=0, minute=0, second=0)
        end = batch_monday.replace(hour=6, minute=0, second=0)
        week_label = sunday.strftime("%B %-d")
    elif args.from_date and args.to_date:
        # Legacy override: explicit range
        start = datetime.strptime(args.from_date, "%m/%d/%Y")
        end = datetime.strptime(args.to_date, "%m/%d/%Y").replace(hour=23, minute=59, second=59)
        week_label = end.strftime("%B %-d")
    else:
        # Default: last Sunday's batch (Monday following the most recent Sunday)
        days_since_sunday = (today.weekday() + 1) % 7
        sunday = today - timedelta(days=days_since_sunday)
        batch_monday = sunday + timedelta(days=1)
        start = batch_monday.replace(hour=0, minute=0, second=0)
        end = batch_monday.replace(hour=6, minute=0, second=0)
        week_label = sunday.strftime("%B %-d")

    cfg = load_config()
    username = cfg["username"]
    password = cfg["password"]

    print(f"Week: {start.strftime('%m/%d/%Y')} - {end.strftime('%m/%d/%Y')}")
    print(f"Label: {week_label}")

    # Login and fetch
    print("Logging into CBS...")
    session = login(username, password)

    print("Fetching transactions...")
    raw_html = fetch_transactions(session, start.year)
    transactions = parse_transactions(raw_html)
    print(f"Total transactions fetched: {len(transactions)}")

    # Filter to date range (FAAB batch window: typically Mon 0-6 AM)
    filtered = filter_by_date_range(transactions, start, end)
    print(f"Transactions in batch window: {len(filtered)}")

    # Trades happen any time during the week, not just in the FAAB batch.
    # Pull in any Trade-type transactions from the prior 7 days that weren't
    # already captured. Avoids double-counting against the previous week's
    # report by starting one second after the prior FAAB batch end.
    trade_window_start = end - timedelta(days=7) + timedelta(seconds=1)
    extra_trades = []
    seen_ids = {id(t) for t in filtered}
    for t in transactions:
        dt = t.get("date_dt")
        if not dt or id(t) in seen_ids:
            continue
        if not (trade_window_start <= dt < start):
            continue
        if any(p["action_type"] == "Trade" for p in t["players"]):
            extra_trades.append(t)
    if extra_trades:
        print(f"Trades pulled in from prior week: {len(extra_trades)}")
        for t in extra_trades:
            tradees = [p["player_name"] for p in t["players"] if p["action_type"] == "Trade"]
            print(f"  {t['date_str']} | {t['team']} acquired {', '.join(tradees)}")
        # Prepend so trades sort chronologically before the Monday batch
        filtered = extra_trades + filtered

    # Apply --reclass-il overrides: convert matching Drops to ILs so the fee
    # calculator treats them as $5 reserve moves (bereavement leave, etc.).
    if reclass_keys:
        applied = 0
        for tx in filtered:
            team_lc = tx["team"].strip().lower()
            for p in tx["players"]:
                key = (team_lc, p["player_name"].strip().lower())
                if key in reclass_keys and p["action_type"] == "Drop":
                    p["action_type"] = "IL"
                    applied += 1
                    print(f"  Reclassified Drop -> IL: {tx['team']} / {p['player_name']}")
        if applied == 0:
            print("WARN: --reclass-il specified but no matching Drops found in range",
                  file=sys.stderr)

    # Build summary
    balances = {
        team: {"units": int(data.get("units", 100)),
               "deposit": float(data.get("deposit", 175.0)),
               "has_paid_25": bool(data.get("has_paid_25", False))}
        for team, data in cfg.get("balances", {}).items()
    }
    rows, final_balances = build_team_summary(filtered, balances)

    # Apply custom labels (e.g. "BL" for bereavement) to the reclassified IL rows
    for r in rows:
        key = (r.get("team", "").strip().lower(),
               r.get("player_dropped", "").strip().lower())
        label = reclass_labels.get(key)
        if label and r.get("move_type") == "IL":
            r["move_type"] = label

    # Reshape trade rows for unit-trades flagged via --trade-counter.
    # CBS only records trades from the receiving team's POV. For a unit-trade:
    #   - Receiver row (already exists from CBS): set units_bid = -units, no fee
    #   - Sender row (new): current player = player_sent, units_bid = +units, no fee
    # The +units / -units net to 0 for the control row.
    for sender, player_sent, units in trade_counters:
        if units <= 0:
            continue

        recv_idx = None
        for i, r in enumerate(rows):
            if (r.get("move_type") == "Trade"
                    and (r.get("player_acquired") or "").strip().lower()
                        == player_sent.strip().lower()):
                recv_idx = i
                break
        if recv_idx is None:
            print(f"WARN: --trade-counter '{sender}:{player_sent}:{units}' "
                  f"has no matching receiver Trade row; skipping.", file=sys.stderr)
            continue

        recv_row = rows[recv_idx]
        receiver = recv_row["team"]
        # Per AYRL bylaws, both sides of a trade pay $5/player. CBS already
        # charged the receiver $5 via build_team_summary; charge sender below.
        TRADE_FEE = 5.0
        recv_row["units_bid"]  = -units
        recv_row["units_left"] -= units
        for j in range(recv_idx + 1, len(rows)):
            if rows[j].get("team") != receiver:
                break
            rows[j]["units_left"] -= units
        if receiver in final_balances:
            final_balances[receiver]["units"] -= units

        if sender not in final_balances:
            final_balances[sender] = {"units": 100, "deposit": 175.0}
        final_balances[sender]["units"]   += units
        final_balances[sender]["deposit"] -= TRADE_FEE

        synth = {
            "team":            sender,
            "player_dropped":  player_sent,
            "move_type":       "Trade",
            "player_acquired": "",
            "units_bid":       units,
            "units_left":      final_balances[sender]["units"],
            "deposit_cost":    TRADE_FEE,
            "deposit_left":    final_balances[sender]["deposit"],
            "date_str":        "",
            "effective_str":   "",
            "is_deposit":      False,
            "deposit_amount":  0.0,
        }
        last_sender_idx = -1
        for i, r in enumerate(rows):
            if r.get("team") == sender:
                last_sender_idx = i
        if last_sender_idx >= 0:
            rows.insert(last_sender_idx + 1, synth)
        else:
            inserted = False
            for i, r in enumerate(rows):
                if r.get("team") and r["team"] > sender:
                    rows.insert(i, synth)
                    inserted = True
                    break
            if not inserted:
                rows.append(synth)
        print(f"  Trade reshaped: {receiver} got {player_sent} (-{units} units), "
              f"{sender} got +{units} units (no fee)")

    # Generate spreadsheet
    if args.output:
        out_path = Path(args.output)
    else:
        out_path = Path.home() / "Desktop" / f"AYRL Moves & Money - {week_label.replace(' ', '_')}.xlsx"

    pool = cfg.get("season_deposit_pool")
    path = generate_spreadsheet(rows, final_balances, week_label, out_path,
                                season_deposit_pool=pool)
    print(f"Spreadsheet saved: {path}")

    # Update balances in config (persist has_paid_25 so the season-wide IL
    # slot flag carries forward across weekly runs).
    new_bal = {
        team: {"units": str(v["units"]),
               "deposit": str(v["deposit"]),
               "has_paid_25": bool(v.get("has_paid_25", False))}
        for team, v in final_balances.items()
    }
    cfg["balances"] = new_bal
    save_config(cfg)
    print("Balances updated in config.")

    # Email if requested
    if args.email:
        send_email(path, week_label)

    if args.open_after:
        subprocess.run(["open", str(path)], check=False)

    return str(path)


if __name__ == "__main__":
    main()
