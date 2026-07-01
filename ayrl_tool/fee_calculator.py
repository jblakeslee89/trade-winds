"""
Fee calculator for AYRL transactions.

Fee schedule (from 2026 bylaws + commissioner corrections):
  - Drop (before Sept 1): $25
  - Drop (Sept 1 or after): $10
  - IL move (current player to IR + replacement acquired): $5
  - ILPU (player signed and placed on IR, no current player dropped):
      First $25 IL-slot fee is paid ONCE per team per SEASON. Any
      prior Drop or first ILPU establishes the slot. Once established,
      every subsequent ILPU that season costs $5.
      Tracked via the per-team has_paid_25 flag in team_balances.
  - Trade: $5 per player to the team that trades the MOST players
  - Activated (elective reactivation): $0 (not shown in report)
  - Deposit payment: positive credit added to deposit balance

  Every transaction must have a cost. There is no free "Add" type.
  Standalone adds (no drop, no IL of current player) are classified as
  ILPU because the acquired player goes to an IR slot.

  IL vs ILPU distinction:
  - IL: a CURRENT roster player goes to IR, a DIFFERENT player is acquired
  - ILPU: a player is SIGNED and placed on IR (same player in both actions),
    or a player is added to an open IR slot with no current player involved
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


def _merge_split_transactions(transactions: list[dict]) -> list[dict]:
    """
    CBS sometimes reports a single logical move as separate table rows.

    Common split patterns:
      - IL-only row (player Moved to IR, no replacement) followed by
        Add-only row (Signed for $X, no drop) from the same team
        => combine into one IL or ILPU transaction
      - Add-only row followed by IL-only row from the same team
        => combine into one IL or ILPU transaction
      - Drop-only row followed by Add-only row from the same team
        => combine into one Drop transaction

    CBS often batches all Adds together then all ILs for the same team,
    so the lookahead skips past same-type rows (only breaks on Drops
    which indicate a fundamentally different transaction type).

    Activated-only rows are dropped entirely (they are $0 fee, and Ken's
    format never shows them).
    """
    merged: list[dict] = []
    consumed: set[int] = set()

    # Wider lookahead: teams can have many transactions (e.g. 8+ ILPUs)
    _LOOKAHEAD = 20

    for i, tx in enumerate(transactions):
        if i in consumed:
            continue

        players = tx["players"]
        il_moves = [p for p in players if p["action_type"] == "IL"]
        adds     = [p for p in players if p["action_type"] == "Add"]
        drops    = [p for p in players if p["action_type"] == "Drop"]
        acts     = [p for p in players if p["action_type"] == "Activated"]

        # Suppress Activated-only transactions
        if acts and not il_moves and not adds and not drops:
            consumed.add(i)
            continue

        def _tag(tx_dict, *indices):
            """Tag a merged transaction with source raw-transaction indices."""
            tx_dict["_src_indices"] = sorted(set(indices))
            return tx_dict

        # IL-only (no replacement in this row): look ahead for a matching
        # Add-only from the same team to combine with.
        # Skip past other IL-only rows (CBS batches ILs together).
        if il_moves and not adds and not drops:
            paired = False
            for j in range(i + 1, min(i + _LOOKAHEAD, len(transactions))):
                if j in consumed:
                    continue
                tx2 = transactions[j]
                if tx2["team"] != tx["team"]:
                    continue
                p2 = tx2["players"]
                adds2  = [p for p in p2 if p["action_type"] == "Add"]
                drops2 = [p for p in p2 if p["action_type"] == "Drop"]
                il2    = [p for p in p2 if p["action_type"] == "IL"]
                # Must be Add-only (no drops, no ILs)
                if adds2 and not drops2 and not il2:
                    combined_players = list(players) + adds2
                    combined_tx = dict(tx)
                    combined_tx["players"] = combined_players
                    merged.append(_tag(combined_tx, i, j))
                    consumed.add(i)
                    consumed.add(j)
                    paired = True
                    break
                # Only stop on Drops (different transaction type)
                if drops2:
                    break
            if not paired:
                merged.append(_tag(dict(tx), i))
            continue

        # Drop-only (no add in this row): look ahead for a matching
        # Add-only from the same team
        if drops and not adds and not il_moves:
            paired = False
            for j in range(i + 1, min(i + _LOOKAHEAD, len(transactions))):
                if j in consumed:
                    continue
                tx2 = transactions[j]
                if tx2["team"] != tx["team"]:
                    continue
                p2 = tx2["players"]
                adds2  = [p for p in p2 if p["action_type"] == "Add"]
                drops2 = [p for p in p2 if p["action_type"] == "Drop"]
                il2    = [p for p in p2 if p["action_type"] == "IL"]
                if adds2 and not drops2 and not il2:
                    combined_players = list(players) + adds2
                    combined_tx = dict(tx)
                    combined_tx["players"] = combined_players
                    merged.append(_tag(combined_tx, i, j))
                    consumed.add(i)
                    consumed.add(j)
                    paired = True
                    break
                # Only stop on other Drops
                if drops2:
                    break
            if not paired:
                merged.append(_tag(dict(tx), i))
            continue

        # Add-only (no drop, no IL in this row): look ahead for a matching
        # IL-only from the same team (CBS sometimes puts the "Signed for"
        # row before the "Moved to IR" row, and batches Adds together).
        # Skip past other Add-only rows.
        if adds and not drops and not il_moves:
            paired = False
            for j in range(i + 1, min(i + _LOOKAHEAD, len(transactions))):
                if j in consumed:
                    continue
                tx2 = transactions[j]
                if tx2["team"] != tx["team"]:
                    continue
                p2 = tx2["players"]
                adds2  = [p for p in p2 if p["action_type"] == "Add"]
                drops2 = [p for p in p2 if p["action_type"] == "Drop"]
                il2    = [p for p in p2 if p["action_type"] == "IL"]
                if il2 and not adds2 and not drops2:
                    combined_players = list(players) + il2
                    combined_tx = dict(tx)
                    combined_tx["players"] = combined_players
                    merged.append(_tag(combined_tx, i, j))
                    consumed.add(i)
                    consumed.add(j)
                    paired = True
                    break
                # Only stop on Drops (different transaction type)
                if drops2:
                    break
            if not paired:
                merged.append(_tag(dict(tx), i))
            continue

        merged.append(_tag(dict(tx), i))

    return merged


def classify_transaction(tx: dict) -> list[dict]:
    """
    Given a raw transaction dict from the scraper, return a list of
    classified move dicts, each with:
      move_type      - display label (IL, ILPU, Drop, Trade, ...)
      player_dropped - name of player dropped / placed on IR (or None)
      player_acquired- name of player signed / activated (or None)
      units_bid      - FAB units spent (0 if none)
      deposit_cost   - dollar fee deducted from deposit (0 if none)
      notes          - any extra info

    AYRL fee schedule (all fees from deposit, not FAAB):
      Drop = $25 (before Sept 1) / $10 (Sept 1+)
      IL   = $5   (current player to IR + different replacement acquired)
      ILPU = $25 the first time per SEASON that the team triggers the
             IL-slot fee; $5 thereafter. A prior Drop also establishes
             the slot, so any team that has paid $25 via a Drop has
             already met the initiation and future ILPUs are $5.
      Trade= $5/player
      Every transaction has a cost; standalone adds -> ILPU
    """
    players = tx["players"]
    dt      = tx.get("date_dt")

    adds        = [p for p in players if p["action_type"] == "Add"]
    drops       = [p for p in players if p["action_type"] == "Drop"]
    il_moves    = [p for p in players if p["action_type"] == "IL"]
    activations = [p for p in players if p["action_type"] == "Activated"]
    trades      = [p for p in players if p["action_type"] == "Trade"]
    minors      = [p for p in players if p["action_type"] == "Minors"]

    results = []

    # ── Trade ─────────────────────────────────────────────────────────────────
    if trades:
        for p in trades:
            results.append({
                "move_type":       "Trade",
                "player_dropped":  None,
                "player_acquired": p["player_name"],
                "units_bid":       0,
                "deposit_cost":    5.0,
                "notes":           f"from {p.get('traded_from', '')}",
                "_traded_from":    p.get("traded_from", ""),
            })
        return results

    # ── IL placement + pickup (same CBS row or merged) ────────────────────────
    # Same player in both IL and Add  =>  ILPU (player signed and placed on IR)
    # Different players               =>  IL   (current player to IR, replacement acquired)
    if il_moves and adds:
        il_names = {p["player_name"].lower().strip() for p in il_moves}
        il_available = list(il_moves)

        for add in adds:
            add_name = add["player_name"].lower().strip()
            units    = add.get("units_bid") or 0

            if add_name in il_names:
                # Same player signed and placed on IR -> ILPU
                results.append({
                    "move_type":       "ILPU",
                    "player_dropped":  None,
                    "player_acquired": add["player_name"],
                    "units_bid":       units,
                    "deposit_cost":    5.0,
                    "notes":           "",
                })
                il_names.discard(add_name)
                il_available = [p for p in il_available
                                if p["player_name"].lower().strip() != add_name]
            else:
                # Different players: current player to IR, new replacement
                paired_il = il_available[0] if il_available else None
                results.append({
                    "move_type":       "IL",
                    "player_dropped":  paired_il["player_name"] if paired_il else None,
                    "player_acquired": add["player_name"],
                    "units_bid":       units,
                    "deposit_cost":    5.0,
                    "notes":           "",
                })
                if paired_il and paired_il in il_available:
                    il_available.remove(paired_il)

        # Remaining IL moves with no paired add (IL-only, no replacement)
        for il_p in il_available:
            results.append({
                "move_type":       "IL",
                "player_dropped":  il_p["player_name"],
                "player_acquired": None,
                "units_bid":       0,
                "deposit_cost":    5.0,
                "notes":           "",
            })

        return results

    # ── IL placement only (no replacement) ────────────────────────────────────
    if il_moves and not adds:
        for p in il_moves:
            results.append({
                "move_type":       "IL",
                "player_dropped":  p["player_name"],
                "player_acquired": None,
                "units_bid":       0,
                "deposit_cost":    5.0,
                "notes":           "",
            })
        return results

    # ── Drop + Add (standard free-agent pickup with a roster drop) ────────────
    if adds and drops:
        for i, add in enumerate(adds):
            paired_drop = drops[i] if i < len(drops) else drops[-1]
            units = add.get("units_bid") or 0
            results.append({
                "move_type":       "Drop",
                "player_dropped":  paired_drop["player_name"],
                "player_acquired": add["player_name"],
                "units_bid":       units,
                "deposit_cost":    compute_drop_fee(dt),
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

    # ── Sent to minors (check before Add-only so mixed rows are handled) ────
    # Per commissioner convention, a Minors-with-replacement row is ONE
    # $10 fee covering both moves (same pattern as IL). No separate ILPU
    # fee for the replacement. If there's an add in the same row, pair
    # it as the acquired player; the $10 fee covers the whole row.
    if minors:
        if adds and not drops and len(adds) == 1 and len(minors) == 1:
            # Single Minors + single Add: pair them on one $10 row
            minor_p = minors[0]
            add = adds[0]
            results.append({
                "move_type":       "Minors",
                "player_dropped":  minor_p["player_name"],
                "player_acquired": add["player_name"],
                "units_bid":       add.get("units_bid") or 0,
                "deposit_cost":    10.0,
                "notes":           "Sent to minors",
            })
            return results
        # Otherwise, emit each Minors move on its own line
        for p in minors:
            results.append({
                "move_type":       "Minors",
                "player_dropped":  p["player_name"],
                "player_acquired": None,
                "units_bid":       0,
                "deposit_cost":    10.0,
                "notes":           "Sent to minors",
            })
        # Any remaining adds get treated as ILPU
        if adds and not drops:
            for add in adds:
                units = add.get("units_bid") or 0
                results.append({
                    "move_type":       "ILPU",
                    "player_dropped":  None,
                    "player_acquired": add["player_name"],
                    "units_bid":       units,
                    "deposit_cost":    5.0,
                    "notes":           "",
                })
        return results

    # ── Add only (no drop needed, roster has open spot) ──────────────────────
    # Commissioner rule: every transaction must have a cost.
    # Standalone adds are players going to an IL slot (ILPU) since there is
    # no roster drop.  Classify as ILPU; build_team_summary applies the
    # correct fee ($25 first, $5 subsequent).
    if adds and not drops:
        for add in adds:
            units = add.get("units_bid") or 0
            results.append({
                "move_type":       "ILPU",
                "player_dropped":  None,
                "player_acquired": add["player_name"],
                "units_bid":       units,
                "deposit_cost":    5.0,
                "notes":           "",
            })
        return results

    # ── Elective reactivation from IR (suppressed in report) ─────────────────
    if activations:
        return []

    # ── Fallback ──────────────────────────────────────────────────────────────
    return [{
        "move_type":       "Other",
        "player_dropped":  None,
        "player_acquired": None,
        "units_bid":       0,
        "deposit_cost":    0.0,
        "notes":           str(players),
    }]


def build_team_summary(
    transactions:    list[dict],
    team_balances:   dict[str, dict],
    deposit_payments: list[dict] | None = None,
    trade_units:      list[dict] | None = None,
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
    trade_units      = trade_units or []

    # Deep-copy starting balances so we don't mutate the caller's dict.
    # has_paid_25 is the season-persistent flag for whether the team has
    # already paid the $25 IL-slot establishment fee (via a Drop or a
    # prior first ILPU).
    balances: dict[str, dict] = {
        team: {"units": int(data.get("units", 100)),
               "deposit": float(data.get("deposit", 175.0)),
               "has_paid_25": bool(data.get("has_paid_25", False))}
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

    # ── 2. Merge split transactions before classifying ────────────────────────
    merged_transactions = _merge_split_transactions(transactions)

    # ── 3. Classify all moves, then sort within each team ─────────────────────
    # Commissioner processes moves in order: IL first, Drop, then ILPU.
    # This ordering matters because Drops ($25) count toward the team's
    # "has paid $25" threshold, making subsequent ILPUs cost $5 instead of $25.
    from collections import defaultdict as _defaultdict

    _MOVE_ORDER = {"IL": 0, "Trade": 0, "Drop": 1, "ILPU": 2, "Minors": 3, "Other": 4}

    # 3a. Classify into (team, tx_metadata, move) triples
    classified: list[tuple[str, dict, dict]] = []
    for tx in merged_transactions:
        team = tx["team"]
        tx_meta = {"date_str": tx.get("date_str", ""),
                   "effective_str": tx.get("effective_str", ""),
                   "_src_indices": tx.get("_src_indices", [])}
        for move in classify_transaction(tx):
            classified.append((team, tx_meta, move))

    # 3b. Group by team (preserving first-appearance order)
    team_order: list[str] = []
    by_team: dict[str, list[tuple[dict, dict]]] = _defaultdict(list)
    for team, tx_meta, move in classified:
        if team not in by_team:
            team_order.append(team)
        by_team[team].append((tx_meta, move))

    # 3c. Sort within each team: IL/Trade first, Drop second, ILPU last
    for team in team_order:
        by_team[team].sort(
            key=lambda p: _MOVE_ORDER.get(p[1]["move_type"], 4))

    # 3d. Apply ILPU fees relative to the season-persistent has_paid_25
    # flag. The $25 IL-slot fee is paid once per team per SEASON; any
    # prior Drop or first ILPU establishes the slot. Drops always cost
    # $25 (pre-Sept 1) and themselves mark has_paid_25=True.

    for team in team_order:
        if team not in balances:
            balances[team] = {"units": 100, "deposit": 175.0,
                              "has_paid_25": False}

        for tx_meta, move in by_team[team]:
            units_bid    = move.get("units_bid") or 0
            deposit_cost = move.get("deposit_cost") or 0.0

            if move["move_type"] == "ILPU":
                if balances[team].get("has_paid_25", False):
                    deposit_cost = 5.0
                else:
                    deposit_cost = 25.0
                    balances[team]["has_paid_25"] = True
            elif move["move_type"] == "Drop" and deposit_cost >= 25.0:
                # A Drop also establishes the IL slot for the season.
                balances[team]["has_paid_25"] = True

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
                "date_str":       tx_meta.get("date_str", ""),
                "effective_str":  tx_meta.get("effective_str", ""),
                "is_deposit":     False,
                "deposit_amount": 0.0,
                "_src_indices":   tx_meta.get("_src_indices", []),
                "_traded_from":   move.get("_traded_from", ""),
            })

    # ── Pair up Trade rows so both sides show the player flow ────────────────
    # CBS records a trade from each team's receiving perspective only:
    #   Team A row: acquired Y from B  (player_dropped blank)
    #   Team B row: acquired X from A  (player_dropped blank)
    # Cross-reference so each row also shows what its team gave up:
    #   Team A row: dropped X, acquired Y
    #   Team B row: dropped Y, acquired X
    # i-th receive from a partner pairs with that partner's i-th receive
    # from us (stable ordering keeps the pairing deterministic for >1-for-1).
    from collections import defaultdict as _dd
    pair_buckets: dict[tuple[str, str], list[dict]] = _dd(list)
    for r in rows:
        if r.get("move_type") != "Trade":
            continue
        from_team = r.get("_traded_from", "")
        if not from_team:
            continue
        pair_buckets[(r["team"], from_team)].append(r)

    for (team_a, team_b), a_rows in pair_buckets.items():
        if (team_a, team_b) > (team_b, team_a):
            continue  # only process each pair once
        b_rows = pair_buckets.get((team_b, team_a), [])
        for i in range(min(len(a_rows), len(b_rows))):
            if not a_rows[i].get("player_dropped"):
                a_rows[i]["player_dropped"] = b_rows[i]["player_acquired"]
            if not b_rows[i].get("player_dropped"):
                b_rows[i]["player_dropped"] = a_rows[i]["player_acquired"]

    # ── Manual traded-unit transfers ──────────────────────────────────────────
    # FAAB units swapped inside a trade are invisible to CBS (it records only
    # the player movement, and only on the acquiring side). Each entry:
    #   {"from": giver, "to": receiver, "units": n, "player": <player giver got>}
    # The giver loses n units; the receiver gains n units. We attach the unit
    # count to the giver's existing CBS Trade row for that player when present
    # (so there is one row, carrying both the $5 fee and the units), and always
    # add a row for the receiver (CBS gives them none, since they sent units).
    # Per the commissioner, BOTH sides of a trade pay the $5 fee. The giver's
    # $5 rides on its CBS trade row when present (else on the synthetic row
    # below); the receiver, which has no CBS row, is charged $5 here. Each
    # side's fee is overridable per entry via "giver_fee" / "receiver_fee".
    for tu in trade_units:
        frm    = tu["from"]
        to     = tu["to"]
        n      = int(tu["units"])
        player = (tu.get("player") or "").strip()
        giver_fee    = float(tu.get("giver_fee", 5.0))
        receiver_fee = float(tu.get("receiver_fee", 5.0))
        for t in (frm, to):
            if t not in balances:
                balances[t] = {"units": 100, "deposit": 175.0, "has_paid_25": False}

        # Giver: reduce units, annotate the matching CBS trade row if one exists.
        balances[frm]["units"] = max(0, balances[frm]["units"] - n)
        giver_row = next(
            (r for r in rows
             if r.get("team") == frm and r.get("move_type") == "Trade"
             and player
             and r.get("player_acquired", "").lower().strip() == player.lower()),
            None)
        if giver_row is not None:
            giver_row["units_bid"]  = n
            giver_row["units_left"] = balances[frm]["units"]
            if not giver_row.get("player_dropped"):
                giver_row["player_dropped"] = f"{n} units to {to}"
        else:
            # No CBS trade row was found for the giver (trade not yet scraped),
            # so this synthetic row must carry the giver's $5 trade fee itself,
            # keeping the charge at exactly one giver fee either way.
            balances[frm]["deposit"] = balances[frm]["deposit"] - giver_fee
            rows.append({
                "team": frm, "player_dropped": f"{n} units to {to}",
                "move_type": "Trade", "player_acquired": player,
                "units_bid": n, "units_left": balances[frm]["units"],
                "deposit_cost": giver_fee, "deposit_left": balances[frm]["deposit"],
                "date_str": "", "effective_str": "",
                "is_deposit": False, "deposit_amount": 0.0,
            })

        # Receiver: gains n units, gives up the player, pays its own $5 fee.
        # CBS records no row for this side, so the fee is applied here.
        balances[to]["units"]   = balances[to]["units"] + n
        balances[to]["deposit"] = balances[to]["deposit"] - receiver_fee
        rows.append({
            "team": to, "player_dropped": player,
            "move_type": "Trade", "player_acquired": f"{n} units from {frm}",
            "units_bid": f"+{n}", "units_left": balances[to]["units"],
            "deposit_cost": receiver_fee, "deposit_left": balances[to]["deposit"],
            "date_str": "", "effective_str": "",
            "is_deposit": False, "deposit_amount": 0.0,
        })

    # ── Every trade affects TWO teams (commissioner rule) ─────────────────────
    # CBS records a trade only on the ACQUIRING side. A player-for-player trade
    # usually yields a row on each team (reciprocal), but a player-for-units
    # trade (units are invisible to CBS) leaves the giving team with no row at
    # all. For any acquiring trade row whose counterparty side is still missing,
    # synthesize it here and charge that team its $5 — so a one-sided trade can
    # never print. Known unit swaps are already two-sided via trade_units above;
    # this is the safety net for everything else.
    for r in list(rows):
        if r.get("move_type") != "Trade":
            continue
        frm    = (r.get("_traded_from") or "").strip()   # team the player came FROM
        player = (r.get("player_acquired") or "").strip()
        acquirer = r.get("team")
        if not frm or not player:
            continue  # only CBS acquiring rows carry _traded_from
        already_two_sided = any(
            x.get("move_type") == "Trade" and x.get("team") == frm
            and ((x.get("_traded_from") or "").strip() == acquirer            # reciprocal CBS row
                 or (x.get("player_dropped") or "").strip().lower() == player.lower())  # unit-trade / synthesized counterparty
            for x in rows)
        if already_two_sided:
            continue
        if frm not in balances:
            balances[frm] = {"units": 100, "deposit": 175.0, "has_paid_25": False}
        balances[frm]["deposit"] = balances[frm]["deposit"] - 5.0
        rows.append({
            "team": frm, "player_dropped": player,
            "move_type": "Trade", "player_acquired": f"traded to {acquirer}",
            "units_bid": 0, "units_left": balances[frm]["units"],
            "deposit_cost": 5.0, "deposit_left": balances[frm]["deposit"],
            "date_str": r.get("date_str", ""), "effective_str": r.get("effective_str", ""),
            "is_deposit": False, "deposit_amount": 0.0,
        })

    return rows, balances
