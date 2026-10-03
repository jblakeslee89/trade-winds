"""
weekly.py - the ONE shared Moves & Money weekly engine.

Pure functions, no UI, no sys.exit. Both the headless CLI
(run_weekly_auto.py) and the dashboard tab (dashboard/tabs/ayrl_tab.py)
call into this module, so the fee math, QA gate, and pending-queue
handling can never drift apart again.

Pipeline (run_weekly):
  1. Load config + pending queues (manual deposits, traded FAAB units).
  2. Authenticate to CBS via Chrome cookies (unless transactions are
     injected by the caller) and fetch the season's transactions.
  3. Compute the reporting window: week-ending Sunday -> Monday FAAB
     batch (00:00-06:00), plus trades from the prior 7 days. An explicit
     (start, end) window can be passed instead for manual date ranges.
  4. Apply exclusions (commissioner-voided transactions) and
     reclassifications (Drop -> IL/BL/PL relabels).
  5. Build rows via fee_calculator.build_team_summary.
  6. Run the QA gate: control-total identity, unit ranges, deposit
     swings, no-negative-cost rows.
  7. Write the .xlsx (unless dry_run). Email and persistence are
     separate explicit steps (send_report_email / persist_balances) so
     a caller can preview, then confirm.

Trade-units canonicalization
----------------------------
Historically there were TWO implementations of "FAAB units swapped
inside a trade":

  * fee_calculator.build_team_summary(trade_units=...) - the canonical
    path. Each queue entry is {"from": giver, "to": receiver,
    "units": n, "player": <player the giver got>}. The giver's units
    ride on its CBS Trade row (units_bid = n), the receiver gets a
    synthetic "+n units from <giver>" row, and BOTH sides pay the $5
    trade fee (overridable per entry via giver_fee / receiver_fee).

  * generate_weekly.py's --trade-counter reshape (now DELETED). It put
    units_bid = -n on the receiving CBS row and inserted a +n synthetic
    row for the player's sender, with different fee placement.

This module uses ONLY the fee_calculator path, fed from the
pending-trade-units queue (~/.ayrl_pending_trade_units.json). Any tool
that needs a unit-trade recorded must append to that queue; nothing may
reshape trade rows after build_team_summary.
"""

from __future__ import annotations

import copy
import json
import smtplib
import ssl
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

AYRL_DIR = Path(__file__).resolve().parent
ME_DIR   = AYRL_DIR.parent / "move_evaluator"
for _p in (str(AYRL_DIR), str(ME_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

CONFIG_PATH              = Path.home() / ".ayrl_tool_config.json"
PENDING_DEPOSITS_PATH    = Path.home() / ".ayrl_pending_deposits.json"
PENDING_TRADE_UNITS_PATH = Path.home() / ".ayrl_pending_trade_units.json"

# Sends from the secondary account: the primary (jblakeslee89) is enrolled
# in Google Advanced Protection, which blocks app passwords and SMTP.
# Replies go to the primary via the Reply-To header.
FROM_EMAIL         = "johnpblakeslee@gmail.com"
REPLY_TO_EMAIL     = "jblakeslee89@gmail.com"
COMMISSIONER_EMAIL = "kraskin697@aol.com"
KEYCHAIN_SERVICE   = "ayrl-smtp"
KEYCHAIN_ACCOUNT   = "johnpblakeslee@gmail.com"

# Terminal statuses (the CLI maps these to STATUS lines + exit codes).
STATUS_OK      = "OK"
STATUS_NO_CBS  = "NO_CBS"
STATUS_NO_DATA = "NO_DATA"
STATUS_QA_FAIL = "QA_FAIL"


def _noop_log(msg: str) -> None:
    pass


# ---------------------------------------------------------------------------
# Week window math
# ---------------------------------------------------------------------------

@dataclass
class WeekWindow:
    start: datetime          # Monday 00:00 (batch window open)
    end: datetime            # Monday 06:00 (batch window close)
    sunday: datetime         # the week-ending Sunday
    week_label: str          # e.g. "May 17"


def _result_year(result: "WeeklyResult") -> int:
    """Season year of a weekly run: the year of its batch window."""
    if result.window_start is not None:
        return result.window_start.year
    from league_config import current_year
    return current_year()


def compute_week_window(week_ending: str | date | datetime | None = None,
                        today: datetime | None = None) -> WeekWindow:
    """Resolve the Monday FAAB batch window for a week-ending Sunday.

    week_ending  Sunday of the reporting week, as "MM/DD/YYYY", a date,
                 or a datetime. None means the most recent Sunday
                 relative to `today` (default: now).
    """
    if week_ending is None:
        now = today or datetime.now()
        days_since_sunday = (now.weekday() + 1) % 7
        sunday = (now - timedelta(days=days_since_sunday)).replace(
            hour=0, minute=0, second=0, microsecond=0)
    elif isinstance(week_ending, str):
        sunday = datetime.strptime(week_ending, "%m/%d/%Y")
    elif isinstance(week_ending, datetime):
        sunday = week_ending.replace(hour=0, minute=0, second=0, microsecond=0)
    else:  # date
        sunday = datetime(week_ending.year, week_ending.month, week_ending.day)

    batch_monday = sunday + timedelta(days=1)
    start = batch_monday.replace(hour=0, minute=0, second=0, microsecond=0)
    end   = batch_monday.replace(hour=6, minute=0, second=0, microsecond=0)
    return WeekWindow(start=start, end=end, sunday=sunday,
                      week_label=sunday.strftime("%B %-d"))


# ---------------------------------------------------------------------------
# Pending queues (manual deposits + traded units, both invisible to CBS)
# ---------------------------------------------------------------------------

def _load_queue(path: Path, warnings: list[str] | None = None) -> list[dict]:
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text()) or []
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"could not read pending queue {path}: {exc}")
        return []


def load_pending_deposits(path: Path = PENDING_DEPOSITS_PATH) -> list[dict]:
    """Queued manual escrow payments: [{"team", "amount", "note"}]."""
    return _load_queue(path)


def save_pending_deposits(items: list[dict],
                          path: Path = PENDING_DEPOSITS_PATH) -> None:
    path.write_text(json.dumps(items, indent=2) + "\n")


def load_pending_trade_units(path: Path = PENDING_TRADE_UNITS_PATH) -> list[dict]:
    """Queued unit-trades: [{"from", "to", "units", "player"}]."""
    return _load_queue(path)


def save_pending_trade_units(items: list[dict],
                             path: Path = PENDING_TRADE_UNITS_PATH) -> None:
    path.write_text(json.dumps(items, indent=2) + "\n")


# ---------------------------------------------------------------------------
# Reclassification (Drop -> IL/BL/PL relabel)
# ---------------------------------------------------------------------------

def normalize_reclass(reclass) -> dict[tuple[str, str], str]:
    """Accept a list of {"team", "player", "label"} dicts (label defaults
    to "IL") or an already-normalized {(team_lc, player_lc): label} map.
    """
    if not reclass:
        return {}
    if isinstance(reclass, dict):
        return {(t.strip().lower(), p.strip().lower()): lbl
                for (t, p), lbl in reclass.items()}
    out: dict[tuple[str, str], str] = {}
    for item in reclass:
        team   = (item.get("team") or "").strip()
        player = (item.get("player") or "").strip()
        label  = (item.get("label") or "IL").strip() or "IL"
        if team and player:
            out[(team.lower(), player.lower())] = label
    return out


def apply_reclass(transactions: list[dict],
                  labels: dict[tuple[str, str], str]) -> tuple[list[dict], int]:
    """Deep-copy transactions and flip matching Drop actions to IL so the
    fee calculator treats them as $5 reserve moves. Returns (copy, count).
    """
    out = copy.deepcopy(transactions)
    applied = 0
    if not labels:
        return out, 0
    for tx in out:
        team_lc = tx["team"].strip().lower()
        for p in tx["players"]:
            key = (team_lc, p["player_name"].strip().lower())
            if key in labels and p["action_type"] == "Drop":
                p["action_type"] = "IL"
                applied += 1
    return out, applied


def apply_reclass_labels(rows: list[dict],
                         labels: dict[tuple[str, str], str]) -> None:
    """Relabel reclassified IL rows with the custom move_type (BL, PL, ...)."""
    if not labels:
        return
    for r in rows:
        key = (r.get("team", "").strip().lower(),
               (r.get("player_dropped") or "").strip().lower())
        label = labels.get(key)
        if label and r.get("move_type") == "IL":
            r["move_type"] = label


# ---------------------------------------------------------------------------
# QA gate
# ---------------------------------------------------------------------------

def qa_gate(rows: list[dict],
            final_balances: dict[str, dict],
            starting_balances: dict[str, dict],
            pool: float | None) -> list[str]:
    """Return a list of QA problems (empty list means PASS).

    Checks (identical to the original run_weekly_auto.py gate):
      - at least one move row was produced
      - units stay in [0, 100]
      - no team's deposit swings more than $400 in one week
      - control-total identity: consumed-from-pool + remaining = pool
      - every non-deposit row carries a non-negative cost
    """
    problems: list[str] = []
    if not rows:
        problems.append("no move rows produced")
    for team, v in final_balances.items():
        u = v["units"]
        if u < 0 or u > 100:
            problems.append(f"{team} units out of range ({u})")
        start_dep = starting_balances.get(team, {}).get("deposit", 175.0)
        if abs(v["deposit"] - start_dep) > 400:
            problems.append(
                f"{team} deposit swing > $400 ({start_dep} -> {v['deposit']})")
    if pool:
        dep_total = round(sum(v["deposit"] for v in final_balances.values()), 2)
        consumed  = round(pool - dep_total, 2)
        if consumed < 0:
            problems.append(
                f"deposit-left total ({dep_total}) exceeds pool ({pool})")
    for r in rows:
        if (not r.get("is_deposit") and r.get("move_type") not in ("Deposit",)
                and r.get("deposit_cost", 0) < 0):
            problems.append(
                f"negative cost row: {r.get('team')} {r.get('move_type')}")
    return problems


# ---------------------------------------------------------------------------
# Result object
# ---------------------------------------------------------------------------

@dataclass
class WeeklyResult:
    status: str                      # OK / NO_CBS / NO_DATA / QA_FAIL
    message: str = ""                # human-readable status detail
    week_label: str = ""
    window_start: datetime | None = None
    window_end: datetime | None = None

    all_transactions: list = field(default_factory=list)  # full season parse
    transactions: list = field(default_factory=list)      # filtered window (pre-exclusion)
    excluded: list = field(default_factory=list)          # sorted excluded indices
    excluded_rows: list = field(default_factory=list)     # display-only rows for excluded txns

    rows: list = field(default_factory=list)
    final_balances: dict = field(default_factory=dict)
    starting_balances: dict = field(default_factory=dict)

    qa_problems: list = field(default_factory=list)
    pool_before: float | None = None
    pool_after: float | None = None
    deposit_total_added: float = 0.0

    applied_deposits: list = field(default_factory=list)
    applied_trade_units: list = field(default_factory=list)
    queues_from_files: bool = False   # True when queues were read from disk

    detected_trades: list = field(default_factory=list)   # (acquirer, player, from_team)
    extra_trade_players: list = field(default_factory=list)  # [{"player", "acquired_by"}]
    n_adds: int = 0
    n_trade_players: int = 0
    total_fees: float = 0.0

    warnings: list = field(default_factory=list)
    xlsx_path: Path | None = None
    dry_run: bool = True

    @property
    def qa_passed(self) -> bool:
        return not self.qa_problems

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK


# ---------------------------------------------------------------------------
# The weekly run
# ---------------------------------------------------------------------------

def _load_config(config: dict | None) -> dict:
    if config is not None:
        return config
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text())
        except Exception:
            return {}
    return {}


def _normalize_balances(raw: dict) -> dict[str, dict]:
    return {team: {"units": int(d.get("units", 100)),
                   "deposit": float(d.get("deposit", 175.0)),
                   "has_paid_25": bool(d.get("has_paid_25", False))}
            for team, d in raw.items()}


def run_weekly(week_ending: str | date | datetime | None = None,
               reclass=None,
               exclusions=None,
               dry_run: bool = True,
               config: dict | None = None,
               *,
               balances: dict | None = None,
               transactions: list[dict] | None = None,
               window: tuple[datetime, datetime] | None = None,
               week_label: str | None = None,
               include_prior_trades: bool | None = None,
               pending_deposits: list[dict] | None = None,
               pending_trade_units: list[dict] | None = None,
               output_path: str | Path | None = None,
               refresh_side_data: bool = True,
               season_year: int | None = None,
               log=None) -> WeeklyResult:
    """Run one weekly Moves & Money computation. Never raises for the
    expected failure modes; returns a WeeklyResult whose status is one of
    OK / NO_CBS / NO_DATA / QA_FAIL.

    dry_run=True computes everything (rows, QA, pool math) with zero side
    effects: no .xlsx, no config writes, no queue clears, no email.
    dry_run=False additionally writes the .xlsx (even when QA fails, so
    the sheet can be reviewed). Email and persistence stay separate:
    call send_report_email() and persist_balances() explicitly.
    """
    log = log or _noop_log
    cfg = _load_config(config)
    result = WeeklyResult(status=STATUS_OK, dry_run=dry_run)

    # ── Pending queues ──────────────────────────────────────────────────
    if pending_deposits is None:
        pending_deposits = _load_queue(PENDING_DEPOSITS_PATH, result.warnings)
        deposits_from_file = True
    else:
        deposits_from_file = False
    if pending_trade_units is None:
        pending_trade_units = _load_queue(PENDING_TRADE_UNITS_PATH, result.warnings)
        trade_units_from_file = True
    else:
        trade_units_from_file = False
    result.queues_from_files = deposits_from_file and trade_units_from_file
    result.applied_deposits = list(pending_deposits)
    result.applied_trade_units = list(pending_trade_units)

    if pending_deposits:
        log("Manual deposit payments to apply: " +
            ", ".join(f"{d['team']} +${float(d['amount']):.0f}"
                      for d in pending_deposits))
    if pending_trade_units:
        log("Manual trade-unit transfers to apply: " +
            ", ".join(f"{t['from']}->{t['to']} {int(t['units'])}u "
                      f"for {t.get('player', '?')}"
                      for t in pending_trade_units))

    # ── Window ──────────────────────────────────────────────────────────
    if window is not None:
        start, end = window
        label = week_label or end.strftime("%B %-d")
        batch_mode = False
    else:
        ww = compute_week_window(week_ending)
        start, end, label = ww.start, ww.end, week_label or ww.week_label
        batch_mode = True
    result.window_start, result.window_end = start, end
    result.week_label = label
    log(f"Window {start} -> {end}; label '{label}'.")

    # ── CBS auth + fetch (skipped when transactions are injected) ───────
    from scraper import filter_by_date_range
    if transactions is None:
        from scraper import (session_from_browser, verify_session,
                             fetch_transactions, parse_transactions)
        log("Authenticating to CBS via Chrome cookies...")
        s = session_from_browser()
        if not s or not verify_session(s):
            result.status = STATUS_NO_CBS
            result.message = ("CBS session unavailable. "
                              "Log into CBS in Chrome and re-run.")
            return result
        log("CBS session OK.")
        year = season_year or start.year
        transactions = parse_transactions(fetch_transactions(s, year))
        log(f"Fetched {len(transactions)} transactions.")
        if refresh_side_data:
            try:
                from bid_history import save_transactions
                save_transactions(transactions, year)
            except Exception as exc:
                result.warnings.append(f"save_transactions: {exc}")
            try:
                from roster import (fetch_all_rosters, save_rosters,
                                    fetch_available_players,
                                    save_available_players)
                r = fetch_all_rosters(s, year)
                if r:
                    save_rosters(r, year)
                fa = fetch_available_players(s, year)
                if fa:
                    save_available_players(fa, year)
            except Exception as exc:
                result.warnings.append(f"roster refresh: {exc}")
    result.all_transactions = transactions

    # ── Filter to window (+ prior-7-day trades in batch mode) ───────────
    filtered = filter_by_date_range(transactions, start, end)
    if include_prior_trades is None:
        include_prior_trades = batch_mode
    extra_trades: list[dict] = []
    if include_prior_trades:
        trade_window_start = end - timedelta(days=7) + timedelta(seconds=1)
        seen = {id(t) for t in filtered}
        extra_trades = [t for t in transactions
                        if t.get("date_dt") and id(t) not in seen
                        and trade_window_start <= t["date_dt"] < start
                        and any(p["action_type"] == "Trade"
                                for p in t["players"])]
        filtered = extra_trades + filtered
    result.transactions = filtered
    result.extra_trade_players = [
        {"player": p["player_name"], "acquired_by": t["team"]}
        for t in extra_trades for p in t["players"]
        if p["action_type"] == "Trade"]
    log(f"Batch txns: {len(filtered) - len(extra_trades)}; "
        f"trade txns pulled: {len(extra_trades)}.")

    # ── Exclusions (indices into result.transactions) ───────────────────
    excl = set(int(i) for i in (exclusions or []))
    result.excluded = sorted(i for i in excl if 0 <= i < len(filtered))
    orig_idx = [i for i in range(len(filtered)) if i not in excl]
    active = [filtered[i] for i in orig_idx]
    excluded_txs = [filtered[i] for i in result.excluded]

    # ── Reclassification ─────────────────────────────────────────────────
    labels = normalize_reclass(reclass)
    active, n_reclassed = apply_reclass(active, labels)
    if labels and n_reclassed == 0:
        result.warnings.append(
            "reclassifications specified but no matching Drops found in range")
    elif n_reclassed:
        log(f"Reclassified {n_reclassed} Drop(s) as IL-type moves.")

    # ── Surface every detected trade (units are invisible to CBS) ───────
    result.detected_trades = [
        (t["team"], p["player_name"], p.get("traded_from", "?"))
        for t in active for p in t["players"]
        if p["action_type"] == "Trade"]
    for acq, player, frm in result.detected_trades:
        log(f"  TRADE: {acq} acquired {player} from {frm} "
            f"(units? check {PENDING_TRADE_UNITS_PATH.name})")

    result.n_adds = sum(1 for t in active for p in t["players"]
                        if p["action_type"] == "Add")
    result.n_trade_players = len(result.detected_trades)
    if (result.n_adds == 0 and result.n_trade_players == 0
            and not pending_deposits and not pending_trade_units):
        result.status = STATUS_NO_DATA
        result.message = (
            "No FAAB-batch adds, no trades, no manual deposits, and no "
            "trade-unit transfers found in the window. Likely the batch has "
            "not processed yet, or the window is wrong.")
        return result

    # ── Build rows (fee_calculator is the single fee authority) ─────────
    from fee_calculator import build_team_summary
    starting = _normalize_balances(balances if balances is not None
                                   else cfg.get("balances", {}))
    result.starting_balances = starting
    rows, final = build_team_summary(active, starting,
                                     deposit_payments=pending_deposits,
                                     trade_units=pending_trade_units)
    # Remap _src_indices from positions in `active` back to positions in
    # result.transactions so exclusion toggles stay stable across re-runs.
    for r in rows:
        src = r.get("_src_indices")
        if src:
            r["_src_indices"] = [orig_idx[j] for j in src
                                 if 0 <= j < len(orig_idx)]
    apply_reclass_labels(rows, labels)
    result.rows = rows
    result.final_balances = final

    # Display-only rows for excluded transactions (greyed out in the UI).
    if excluded_txs:
        excl_rows, _ = build_team_summary(excluded_txs, starting)
        for r in excl_rows:
            src = r.get("_src_indices")
            if src:
                r["_src_indices"] = [result.excluded[j] for j in src
                                     if 0 <= j < len(result.excluded)]
        result.excluded_rows = excl_rows

    # ── Season pool ──────────────────────────────────────────────────────
    pool = cfg.get("season_deposit_pool")
    result.pool_before = pool
    result.deposit_total_added = round(
        sum(float(d["amount"]) for d in pending_deposits), 2)
    if pool is not None and result.deposit_total_added:
        pool = round(pool + result.deposit_total_added, 2)
        log(f"Season deposit pool bumped by "
            f"${result.deposit_total_added:.0f} -> ${pool:.0f} "
            f"(manual deposits).")
    result.pool_after = pool

    result.total_fees = round(sum(r.get("deposit_cost", 0) for r in rows
                                  if not r.get("is_deposit")), 2)

    # ── Write the sheet (even if QA fails, so it can be reviewed) ───────
    if not dry_run:
        from spreadsheet import generate_spreadsheet
        out = Path(output_path) if output_path else (
            Path.home() / "Desktop" /
            f"AYRL Moves & Money - {label.replace(' ', '_')}.xlsx")
        generate_spreadsheet(rows, final, label, out, season_deposit_pool=pool)
        result.xlsx_path = out
        log(f"Spreadsheet written: {out}")

    # ── QA gate ──────────────────────────────────────────────────────────
    result.qa_problems = qa_gate(rows, final, starting, pool)
    if result.qa_problems:
        result.status = STATUS_QA_FAIL
        result.message = ("QA failed:\n  - "
                          + "\n  - ".join(result.qa_problems))
        return result

    log("QA passed.")
    result.message = (f"week '{label}', "
                      f"{len([r for r in rows if r.get('move_type') not in ('Deposit',)])} "
                      f"move rows, {result.n_trade_players} traded players, "
                      f"${result.total_fees} fees.")
    return result


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

def get_smtp_password() -> str:
    """Read the Gmail app password from the macOS Keychain."""
    try:
        return subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE,
             "-a", KEYCHAIN_ACCOUNT, "-w"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except subprocess.CalledProcessError:
        raise RuntimeError(
            "Could not read Gmail app password from Keychain.")


def check_smtp_login(from_email: str = FROM_EMAIL,
                     smtp_password: str | None = None) -> tuple[bool, str]:
    """Log into Gmail SMTP and hang up without sending anything.

    Reading the Keychain entry only proves a password is stored, not that
    Google still accepts it (the Aug 31 app password read fine for weeks
    while every login was rejected). Returns (ok, detail); never raises.
    """
    try:
        pw = smtp_password if smtp_password is not None else get_smtp_password()
    except RuntimeError as exc:
        return False, str(exc)
    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx,
                              timeout=30) as smtp:
            smtp.login(from_email, pw)
        return True, f"Gmail accepted the login for {from_email}."
    except smtplib.SMTPAuthenticationError:
        return False, (
            f"Gmail rejected the app password for {from_email} (535). "
            f"Generate a new one at myaccount.google.com/apppasswords and "
            f"store it in Keychain service '{KEYCHAIN_SERVICE}'.")
    except Exception as exc:
        return False, f"Could not reach Gmail SMTP: {type(exc).__name__}: {exc}"


def send_report_email(result: WeeklyResult,
                      from_email: str = FROM_EMAIL,
                      to_email: str = COMMISSIONER_EMAIL,
                      smtp_password: str | None = None) -> None:
    """Email the generated .xlsx to the commissioner. Raises on failure."""
    from email.message import EmailMessage
    if not result.xlsx_path or not Path(result.xlsx_path).exists():
        raise RuntimeError("No spreadsheet to send (run with dry_run=False first).")
    pw = smtp_password if smtp_password is not None else get_smtp_password()

    msg = EmailMessage()
    msg["From"] = from_email
    msg["To"] = to_email
    msg["Reply-To"] = REPLY_TO_EMAIL
    msg["Subject"] = f"AYRL {_result_year(result)} Moves & Money - {result.week_label}"
    msg.set_content(
        f"Hi Ken,\n\nAttached is this week's Moves & Money report "
        f"({result.week_label}).\n\nBest,\nJohn"
    )
    msg.add_attachment(
        Path(result.xlsx_path).read_bytes(),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=Path(result.xlsx_path).name,
    )
    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx) as smtp:
        smtp.login(from_email, pw)
        smtp.send_message(msg)


# ---------------------------------------------------------------------------
# Persistence (balances, pool, pending-queue clears, forecast snapshot)
# ---------------------------------------------------------------------------

def persist_balances(result: WeeklyResult,
                     config: dict | None = None,
                     config_path: Path = CONFIG_PATH,
                     clear_queues: bool = True,
                     snapshot: bool = True,
                     log=None) -> dict:
    """Write end-of-week balances (+ pool, + has_paid_25 flags) back to the
    config, clear the applied pending queues, and log a forecast snapshot.

    Call this ONLY after the run's outputs were accepted (sheet generated,
    or generated and emailed). A withheld run must not persist, so the
    pending queues re-apply next time. Returns the updated config dict.
    """
    log = log or _noop_log
    cfg = config if config is not None else _load_config(None)

    cfg["balances"] = {
        team: {"units": str(v["units"]), "deposit": str(v["deposit"]),
               "has_paid_25": bool(v.get("has_paid_25", False))}
        for team, v in result.final_balances.items()
    }
    if result.deposit_total_added and result.pool_after is not None:
        cfg["season_deposit_pool"] = result.pool_after
    config_path.write_text(json.dumps(cfg, indent=2))
    log("Balances persisted to config.")

    if clear_queues and result.queues_from_files:
        if result.applied_deposits:
            try:
                PENDING_DEPOSITS_PATH.write_text("[]\n")
                log(f"Cleared {len(result.applied_deposits)} applied deposit "
                    f"payment(s) from the pending file.")
            except Exception as exc:
                log(f"(warn) could not clear pending deposits: {exc}")
        if result.applied_trade_units:
            try:
                PENDING_TRADE_UNITS_PATH.write_text("[]\n")
                log(f"Cleared {len(result.applied_trade_units)} applied "
                    f"trade-unit transfer(s) from the pending file.")
            except Exception as exc:
                log(f"(warn) could not clear pending trade units: {exc}")

    if snapshot:
        take_weekly_snapshot(result, log=log)

    return cfg


def take_weekly_snapshot(result: WeeklyResult, log=None) -> Path | None:
    """Log a forecast snapshot for the week, or skip it with a warning.

    Unattended: a broken input (empty roster scrape, stale or mismatched
    standings and projection files, corrupt team line) skips the snapshot
    instead of saving a bad one, and never takes the weekly email down.
    """
    log = log or _noop_log
    try:
        from forecast_snapshot import SnapshotSkipped, take_snapshot
        from season_forecast import ForecastInputError
    except Exception as exc:
        log(f"(warn) snapshot unavailable: {exc}")
        return None
    try:
        path = take_snapshot(_result_year(result),
                             note=f"weekly auto-run {result.week_label}",
                             trades=result.extra_trade_players)
        log("Forecast snapshot logged.")
        return path
    except (ForecastInputError, SnapshotSkipped) as exc:
        log(f"(warn) forecast snapshot SKIPPED: {exc}")
    except Exception as exc:
        log(f"(warn) snapshot: {exc}")
    return None
