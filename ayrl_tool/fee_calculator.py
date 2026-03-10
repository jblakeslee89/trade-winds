"""
Fee calculator for AYRL transactions.

Fee schedule (from 2026 bylaws):
  - Drop (before Sept 1): $25
  - Drop (Sept 1 or after): $10
  - IL move (Moved to IR): $5
  - ILPU (IL Pickup — IR player replaced by $0 pickup): $5
  - Add (Signed for $X, X > 0): units bid deducted from FAB; no deposit fee
  - Trade: $5 per player to the team that trades the MOST players
  - Activated (elective reactivation): $0
  - Deposit payment: positive credit added to deposit balance
"""

from datetime import datetime

# The drop fee changes on September 1 each year
_SEPT_1_MONTH_DAY = (9, 1)


def _is_sept1_or_later(dt: datetime | None) -> bool:
    if dt is None:
        return False
    return (dt.month, dt.day) >= _SEPT_1_MONTH_DAY


def compute_drop_fee(dt: datetime | None) -> float:
    """$25 before Sept 1, $10 on/after Sept 1."""
    return 10.0 if _is_sept1_or_later(dt) else 25.0


def classify_transaction(tx: dict) -> list[dict]:
    """
    Given a raw transaction dict from the scraper, return a list of
    classified move dicts, each with:
      move_type      - display label (IL, ILPU, Drop, Add/Drop, Trade, Activated, ...)
      player_dropped - name of player dropped / placed on IR (or None)
      player_acquired- name of player signed / activated (or None)
      units_bid      - FAB units spent (0 if none)
      deposit_cost   - dollar fee deducted from deposit (0 if none)
      notes          - any extra info
    """
    players = tx["players"]
    dt      = tx.get("date_dt")
    cost    = tx.get("cost", 0.0)

    adds        = [p for p in players if p["action_type"] == "Add"]
    drops       = [p for p in players if p["action_type"] == "Drop"]
    il_moves    = [p for p in players if p["action_type"] == "IL"]
    activations = [p for p in players if p["action_type"] == "Activated"]
    trades      = [p for p in players if p["action_type"] == "Trade"]
    minors      = [p for p in players if p["action_type"] == "Minors"]

    results = []

    # ── Trade ─────────────────────────────────────────────────────────────────
    if trades:
        per_player_cost = cost / max(len(trades), 1)
        for p in trades:
            results.append({
                "move_type":       "Trade",
                "player_dropped":  None,
                "player_acquired": p["player_name"],
                "units_bid":       0,
                "deposit_cost":    per_player_cost,
                "notes":           f"from {p.get('traded_from', '')}",
            })
        return results

    # ── IL placement + pickup (same CBS row) ──────────────────────────────────
    # units_bid == 0  →  ILPU (picked up a free/waiver player for the IR spot)
    # units_bid  > 0  →  IL   (bid on a replacement)
    if il_moves and adds:
        for add in adds:
            paired_il = il_moves[0] if il_moves else None
            units     = add.get("units_bid") or 0
            label     = "ILPU" if units == 0 else "IL"
            results.append({
                "move_type":       label,
                "player_dropped":  paired_il["player_name"] if paired_il else None,
                "player_acquired": add["player_name"],
                "units_bid":       units,
                "deposit_cost":    5.0,
                "notes":           "",
            })
        return results

    # ── IL placement only (no replacement yet) ────────────────────────────────
    if il_moves and not adds:
        for p in il_moves:
            results.append({
                "move_type":       "IL",
                "player_dropped":  p["player_name"],
                "player_acquired": None,
                "units_bid":       0,
                "deposit_cost":    5.0,
                "notes":           "IR only — no replacement",
            })
        return results

    # ── Add + Drop (standard free-agent pickup) ───────────────────────────────
    if adds and drops:
        for i, add in enumerate(adds):
            paired_drop = drops[i] if i < len(drops) else drops[-1]
            units = add.get("units_bid") or 0
            results.append({
                "move_type":       "Add/Drop",
                "player_dropped":  paired_drop["player_name"],
                "player_acquired": add["player_name"],
                "units_bid":       units,
                "deposit_cost":    cost,
                "notes":           "",
            })
        return results

    # ── Drop only ─────────────────────────────────────────────────────────────
    if drops and not adds:
        for p in drops:
            results.append({
                "move_type":       "Drop",
                "player_dropped":  p["player_name"],
                "player_acquired": None,
                "units_bid":       0,
                "deposit_cost":    compute_drop_fee(dt),
                "notes":           "",
            })
        return results

    # ── Add only (rare — no drop needed) ─────────────────────────────────────
    if adds and not drops:
        for add in adds:
            units = add.get("units_bid") or 0
            results.append({
                "move_type":       "Add",
                "player_dropped":  None,
                "player_acquired": add["player_name"],
                "units_bid":       units,
                "deposit_cost":    cost,
                "notes":           "",
            })
        return results

    # ── Elective reactivation from IR ────────────────────────────────────────
    if activations:
        for p in activations:
            results.append({
                "move_type":       "Activated",
                "player_dropped":  None,
                "player_acquired": p["player_name"],
                "units_bid":       0,
                "deposit_cost":    0.0,
                "notes":           "IL reactivation",
            })
        return results

    # ── Sent to minors ────────────────────────────────────────────────────────
    if minors:
        for p in minors:
            results.append({
                "move_type":       "Minors",
                "player_dropped":  p["player_name"],
                "player_acquired": None,
                "units_bid":       0,
                "deposit_cost":    cost,
                "notes":           "Sent to minors",
            })
        return results

    # ── Fallback ──────────────────────────────────────────────────────────────
    return [{
        "move_type":       "Other",
        "player_dropped":  None,
        "player_acquired": None,
        "units_bid":       0,
        "deposit_cost":    cost,
        "notes":           str(players),
    }]


def build_team_summary(
    transactions:    list[dict],
    team_balances:   dict[str, dict],
    deposit_payments: list[dict] | None = None,
) -> tuple[list[dict], dict[str, dict]]:
    """
    Process all transactions (plus any manual deposit payments) and return:

      rows          - list of display row dicts for the spreadsheet
      final_balances- {team: {units, deposit}} after everything

    Each row dict has:
      team, player_dropped, move_type, player_acquired,
      units_bid, units_left, deposit_cost, deposit_left,
      date_str, effective_str,
      is_deposit (bool), deposit_amount (float, only when is_deposit=True)
    """
    deposit_payments = deposit_payments or []

    # Deep-copy starting balances so we don't mutate the caller's dict
    balances: dict[str, dict] = {
        team: {"units": int(data.get("units", 100)),
               "deposit": float(data.get("deposit", 175.0))}
        for team, data in team_balances.items()
    }

    rows: list[dict] = []

    # ── 1. Apply deposit payments FIRST (they typically arrive before moves) ──
    for pmt in deposit_payments:
        team   = pmt["team"]
        amount = float(pmt["amount"])
        note   = pmt.get("note", "Deposit payment")

        if team not in balances:
            balances[team] = {"units": 100, "deposit": 175.0}

        bal = balances[team]
        bal["deposit"] += amount

        rows.append({
            "team":           team,
            "player_dropped": "",
            "move_type":      "Deposit",
            "player_acquired": note,   # use this column for the description
            "units_bid":      0,
            "units_left":     bal["units"],
            "deposit_cost":   0.0,
            "deposit_left":   bal["deposit"],
            "date_str":       "",
            "effective_str":  "",
            "is_deposit":     True,
            "deposit_amount": amount,
        })

    # ── 2. Apply each transaction ─────────────────────────────────────────────
    for tx in transactions:
        team = tx["team"]
        if team not in balances:
            balances[team] = {"units": 100, "deposit": 175.0}

        for move in classify_transaction(tx):
            units_bid    = move.get("units_bid") or 0
            deposit_cost = move.get("deposit_cost") or 0.0

            bal = balances[team]
            bal["units"]   = max(0, bal["units"] - units_bid)
            bal["deposit"] = bal["deposit"] - deposit_cost

            rows.append({
                "team":           team,
                "player_dropped": move.get("player_dropped") or "",
                "move_type":      move.get("move_type") or "",
                "player_acquired": move.get("player_acquired") or "",
                "units_bid":      units_bid,
                "units_left":     bal["units"],
                "deposit_cost":   deposit_cost,
                "deposit_left":   bal["deposit"],
                "date_str":       tx.get("date_str", ""),
                "effective_str":  tx.get("effective_str", ""),
                "is_deposit":     False,
                "deposit_amount": 0.0,
            })

    return rows, balances
