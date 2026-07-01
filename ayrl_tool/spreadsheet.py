"""
Excel spreadsheet generator for AYRL Moves & Money report.
Matches the format of the example "June 15 Moves and Money" PDF.
"""

from collections import defaultdict
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


# ── Palette ───────────────────────────────────────────────────────────────────
NAVY        = "1F4E79"   # title row background
COL_HDR_BG  = "BDD7EE"   # column-header background
TEAM_ALT    = "D9E1F2"   # alternating team-section background
WHITE       = "FFFFFF"
TOTAL_BG    = "FCE4D6"   # control-totals row
DEPOSIT_BG  = "E2EFDA"   # green tint for deposit-payment rows
DEPOSIT_FG  = "375623"   # dark green text for deposit rows


def _border() -> Border:
    t = Side(style="thin")
    return Border(left=t, right=t, top=t, bottom=t)


def _font(bold=False, size=9, color="000000") -> Font:
    return Font(name="Calibri", bold=bold, size=size, color=color)


def _fill(hex_color: str) -> PatternFill:
    return PatternFill("solid", fgColor=hex_color)


def _align(h="left", wrap=False) -> Alignment:
    return Alignment(horizontal=h, vertical="center", wrap_text=wrap)


# Columns that get center alignment (move type, units bid/left, cost, deposit)
_CENTER_COLS = {3, 5, 6, 7, 8}

# Columns formatted as text so Ken can type "+5", "-3", etc. without Excel
# converting the leading + or = into a formula. Covers units bid / left,
# cost, and deposit-left — the cells he annotates by hand.
_TEXT_COLS = {5, 6, 7, 8}


def generate_spreadsheet(
    rows: list[dict],
    final_balances: dict[str, dict],
    week_label: str,
    output_path: str | Path,
    season_deposit_pool: float | None = None,
) -> Path:
    """
    Generate the AYRL Moves & Money Excel file.

    rows            - move dicts from fee_calculator.build_team_summary()
    final_balances  - {team: {units, deposit}} after all moves
    week_label      - e.g. "June 15"
    output_path     - destination .xlsx path
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Moves & Money"

    # ── Column widths ─────────────────────────────────────────────────────────
    widths = {1: 22, 2: 26, 3: 14, 4: 26, 5: 10, 6: 10, 7: 10, 8: 13}
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = w

    # ── Row 1: title ──────────────────────────────────────────────────────────
    ws.merge_cells("A1:H1")
    c = ws["A1"]
    c.value     = f"AYRL  MOVES & MONEY     {week_label.upper()}"
    c.font      = Font(name="Calibri", bold=True, size=14, color=WHITE)
    c.fill      = _fill(NAVY)
    c.alignment = _align("center")
    ws.row_dimensions[1].height = 26

    # ── Row 2: column headers ─────────────────────────────────────────────────
    headers = [
        "TEAM\nNAME", "CURRENT\nPLAYER",
        "TYPE OF\nMOVE", "ACQUIRED\nPLAYER",
        "UNITS\nBID", "UNITS\nLEFT", "COST", "DEPOSIT\nLEFT",
    ]
    for col, h in enumerate(headers, 1):
        c = ws.cell(row=2, column=col, value=h)
        c.font      = _font(bold=True, size=9)
        c.fill      = _fill(COL_HDR_BG)
        c.border    = _border()
        c.alignment = _align("center", wrap=True)
    ws.row_dimensions[2].height = 32

    # ── Group rows by team, preserving order of first appearance ──────────────
    seen: list[str] = []
    by_team: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        t = r["team"]
        if t not in seen:
            seen.append(t)
        by_team[t].append(r)

    # All known teams in alphabetical order; teams with no moves still get a row
    all_teams = sorted(set(list(seen) + list(final_balances.keys())))

    cur_row    = 3
    fill_toggle = False

    for team in all_teams:
        team_rows  = by_team.get(team, [])
        team_fill  = _fill(TEAM_ALT if fill_toggle else WHITE)
        fill_toggle = not fill_toggle

        if team_rows:
            for i, move in enumerate(team_rows):
                is_dep = move.get("is_deposit", False)

                # Cost / deposit columns
                if is_dep:
                    cost_str    = f"+{move['deposit_amount']:.0f}"
                    dep_str     = f"{move['deposit_left']:.0f}"
                    row_fill    = _fill(DEPOSIT_BG)
                    text_color  = DEPOSIT_FG
                else:
                    cost_str   = f"{move['deposit_cost']:.0f}"
                    dep_str    = f"{move['deposit_left']:.0f}"
                    row_fill   = team_fill
                    text_color = "000000"

                vals = [
                    team if i == 0 else "",
                    move["player_dropped"],
                    move["move_type"],
                    move["player_acquired"],
                    move["units_bid"],
                    move["units_left"],
                    cost_str,
                    dep_str,
                ]

                for col, val in enumerate(vals, 1):
                    # For text-formatted columns, coerce numeric values to
                    # strings so Excel doesn't show "number stored as text"
                    # warnings on the cells Ken can edit.
                    if col in _TEXT_COLS and isinstance(val, (int, float)):
                        val = str(val)
                    c = ws.cell(row=cur_row, column=col, value=val)
                    c.font      = _font(
                        bold=(col == 1 and i == 0),
                        size=9,
                        color=DEPOSIT_FG if is_dep else "000000",
                    )
                    c.fill      = row_fill
                    c.border    = _border()
                    c.alignment = _align(
                        "center" if col in _CENTER_COLS else "left"
                    )
                    if col in _TEXT_COLS:
                        c.number_format = "@"

                cur_row += 1

        else:
            # Team had no moves this week: show a row with units left + deposit
            final = final_balances.get(team, {})
            vals  = [
                team,
                "", "", "",
                "",
                final.get("units", ""),
                "",
                f"{final.get('deposit', 0):.0f}",
            ]
            for col, val in enumerate(vals, 1):
                if col in _TEXT_COLS and isinstance(val, (int, float)):
                    val = str(val)
                c = ws.cell(row=cur_row, column=col, value=val)
                c.font      = _font(bold=(col == 1), size=9)
                c.fill      = team_fill
                c.border    = _border()
                c.alignment = _align("center" if col in _CENTER_COLS else "left")
                if col in _TEXT_COLS:
                    c.number_format = "@"
            cur_row += 1

    # ── Control totals row ────────────────────────────────────────────────────
    total_units_left  = sum(v["units"]   for v in final_balances.values())
    total_dep_left    = sum(v["deposit"] for v in final_balances.values())
    # Cumulative season-to-date totals derived from starting pools
    num_teams         = len(final_balances)
    total_units_bid   = (num_teams * 100) - total_units_left
    # Cost is cumulative: total deposit pool (incl. deposit payments) minus remaining
    if season_deposit_pool is not None:
        total_fee = season_deposit_pool - total_dep_left
    else:
        total_fee = (num_teams * 175) - total_dep_left

    totals = [
        "CONTROL TOTALS", "", "", "",
        total_units_bid,
        total_units_left,
        f"{total_fee:.0f}",
        f"{total_dep_left:.0f}",
    ]
    for col, val in enumerate(totals, 1):
        if col in _TEXT_COLS and isinstance(val, (int, float)):
            val = str(val)
        c = ws.cell(row=cur_row, column=col, value=val)
        c.font      = _font(bold=True, size=9)
        c.fill      = _fill(TOTAL_BG)
        c.border    = _border()
        c.alignment = _align("center" if col in _CENTER_COLS else "left")
        if col in _TEXT_COLS:
            c.number_format = "@"

    # ── Polish ────────────────────────────────────────────────────────────────
    ws.freeze_panes = "A3"   # keep headers visible when scrolling

    # Print setup: landscape, fit to one page
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.5
    ws.page_margins.right = 0.5
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5

    output_path = Path(output_path)
    wb.save(output_path)
    return output_path
