"""
moves_tab.py -- Move Evaluator tab (Phase 2).

Two sub-tabs via CTkTabview:
  - Pickup / Drop: evaluate a single add/drop with optional bid cost
  - Trade: multi-player side-by-side evaluation with autocomplete,
           roster picker, and 2- or 3-team trade support

All evaluation logic lives in move_evaluator/evaluator.py unchanged.
Imports from that package are done lazily inside worker threads so the
app starts fast regardless of whether projections are loaded.
"""

from __future__ import annotations

import sys
import threading
import tkinter as tk
from pathlib import Path

import customtkinter as ctk

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT, BG_HOVER,
    BLUE, GOLD, RED, WHITE, NAVY,
    POSITIVE,
    FG_PRIMARY, FG_DIM,
    FONT_HEADER, FONT_SUBHEADER, FONT_BODY, FONT_SMALL, FONT_MONO,
)
from dashboard.widgets.autocomplete import AutocompleteEntry
from dashboard.widgets.explainers import Legend, InfoButton
from league_config import current_year

# Path to move_evaluator package (set by app.py on startup, but we guard here too)
_MOVE_EVAL_DIR = Path(__file__).parent.parent.parent / "move_evaluator"

# Plain-English key for every model number this tab shows.
# Thresholds quoted from move_evaluator source (evaluator.py, pa_confidence.py,
# injury_model.py, faab_forecast.py, bid_model.py); update both together.
_MOVES_EXPLAINER = """\
• SGP (standings gain points): how much a player moves you across the 10 roto categories. About 1.0 SGP is roughly one expected standings point gained.

• Unit value: the player's worth on the league auction-dollar scale. Computed from SGP above replacement level, with the league's dollar pool split proportionally; replacement-level players sit near 1. Closers carry a labeled role premium or discount (for example: 1st in line +2.0, top-5 Closer Monkey rank +2.0, committee -1.5).

• Verdict (standings impact): the headline verdict is the projected change in YOUR final roto standings points if the move goes through, scored against the season forecast with the other 11 teams held fixed (ties split per CBS rules). Bands: under 0.5 points either way reads Negligible; +0.5 or more is Positive; +2 or more is a Strong gain; the negative side mirrors. A category where your rank is locked contributes zero points, however much raw SGP the player carries. Trades score both sides the same way, and a 2-for-1 refills the opened roster slot with the best available free agent before scoring.

• Best alternative: the top free agent at the same lineup slot type, with the standings points a straight add of him would produce. When he approaches your target's impact for free, rethink the bid.

• EV of a move (the price dimension): unit value of the player added, minus unit value of the player dropped, minus your bid. Above +3 units is Positive EV, below -3 is Negative EV, in between is Fair value. A standings-positive move at worse than -3 EV carries a price warning in the verdict. Chained-move (trade plus follow-on drops/adds) combined verdicts still use +/-0.5 net SGP.

• Market bid forecast: the projected winning FAAB bid, with a low-high range. The headline is the p50 (median) of a clearing-price model trained on past AYRL winning bids; the range brackets it with the p25 and p90, and the "Bid to win" line quotes the p90, a bid that would have beaten roughly 90% of past markets. NFBC market data blends in when available (High confidence); comparable past AYRL bids are shown for context only. Ranges are wide for hyped adds on purpose: comparable past players drew bids anywhere from 1 to 56 units.

• Likely competing bidders: per-team bids predicted by a model trained on 2025 AYRL transactions, rescaled so the top bid matches the market clearing p50. A team is listed when its predicted bid clears the market p25 (3 units when the clearing model is unavailable), it has at least 5 units of budget left, and its budget covers the market median. When the model lacks data it falls back to a simple heuristic (about 40% of the player's unit value).

• Injury risk: 0-10 score driven by IL history (stints and days), age, position, and workload. Labels: Low under 2.5, Moderate 2.5-4.4, Elevated 4.5-6.4, High 6.5-8.9, Severe 9.0 and up.

• PT confidence (playing time): 0-100 score from projected PA/IP volume, lineup slot, Depth Charts agreement, role, and injury risk. Tiers: High 72+, Moderate 52+, Low 35+, Speculative below 35. In ROS mode the volume thresholds scale down by the fraction of season remaining, so a July call-up is judged on remaining pace, not a full year.

• Colors: green = positive / win, gold = fair or negligible, red = negative / loss. Per-category deltas are tinted by leverage: green means GAINABLE (a standings point is cheap in that category), gray means MAXED or PUNT (extra production there buys nothing). In the roster popup, a red row means the player is on the IL.
"""


# ---------------------------------------------------------------------------
# Module-level formatting helpers (mirrors app_eval.py)
# ---------------------------------------------------------------------------

def _color_ev(verdict: str) -> str:
    """Map a verdict string (standings or EV based) to a theme color."""
    v = verdict.lower()
    if "gain" in v or "positive" in v or "win" in v:
        return POSITIVE
    if "loss" in v or "negative" in v:
        return RED
    if "fair" in v or "negligible" in v or "neutral" in v:
        return GOLD
    return FG_DIM


# Leverage coloring for per-category deltas: green where a point is cheap,
# gray where extra production buys nothing.
_LEV_GREEN = {"GAINABLE"}
_LEV_GRAY  = {"MAXED", "PUNT"}


def _leverage_spans(text: str, cat_leverage: dict) -> list[tuple[int, int, int, str]]:
    """
    Locate category tokens in rendered output text that should be tinted by
    leverage class. Returns (line_number, start_col, end_col, tag) tuples,
    1-based line numbers as tkinter expects. Matches the three places the tab
    renders per-category numbers: "HR: +0.25" (SGP line), "HR +1.0"
    (point-swing line), and "HR GAINABLE" (leverage line).
    """
    import re
    spans: list[tuple[int, int, int, str]] = []
    if not cat_leverage:
        return spans
    lines = text.split("\n")
    for cat, info in cat_leverage.items():
        klass = str(info.get("leverage_class", "")).upper()
        if klass in _LEV_GREEN:
            tag = "lev_gain"
        elif klass in _LEV_GRAY:
            tag = "lev_dead"
        else:
            continue
        pat = re.compile(
            r"\b" + re.escape(cat.upper())
            + r"(?::\s?|\s)(?:[+-]?\d+(?:\.\d+)?|GAINABLE|MAXED|PUNT|HOLD|STRONG|AT-RISK)"
        )
        for i, line in enumerate(lines, start=1):
            for m in pat.finditer(line):
                spans.append((i, m.start(), m.end(), tag))
    return spans


def _result_to_text(result) -> str:
    """Format an EvalResult as plain text for the pickup output box."""
    lines = list(result.summary_lines)

    # "Bid to win" guidance from the clearing-price p90: the level that
    # would have beaten roughly 90% of past markets for players like this.
    fc = getattr(result, "faab_forecast", None)
    if fc is not None and getattr(fc, "clearing_p90", 0.0):
        guidance = f"  Bid to win (~90% of past markets): {fc.clearing_p90:.0f}u"
        if fc.confidence == "Low":
            import re
            m = re.search(
                r"elite call-up:.*?treat the range as a floor",
                fc.reasoning or "",
            )
            if m:
                guidance += f"  [{m.group(0)}]"
        for i, ln in enumerate(lines):
            if ln.lstrip().startswith("Market bid forecast"):
                lines.insert(i + 1, guidance)
                break

    if result.warnings:
        lines.append("")
        for w in result.warnings:
            lines.append(f"[!] {w}")
    return "\n".join(lines)


def _player_phase2_line(p) -> str:
    """Compact Phase 2 annotation line: PA/IP, injury risk, PT confidence."""
    parts = []
    if p.side == "batting" and p.projected_pa:
        adj = f"->{p.adjusted_pa}adj" if p.adjusted_pa and p.adjusted_pa != p.projected_pa else ""
        parts.append(f"PA: {p.projected_pa}{adj}")
    elif p.side == "pitching" and p.projected_ip:
        adj = (
            f"->{p.adjusted_ip:.0f}adj"
            if p.adjusted_ip and abs(p.adjusted_ip - p.projected_ip) > 0.5
            else ""
        )
        parts.append(f"IP: {p.projected_ip:.0f}{adj}")
    if p.injury_risk_score is not None:
        lbl    = f" [{p.injury_risk_label}]" if p.injury_risk_label else ""
        stints = f" ({p.il_stints}IL)" if p.il_stints else ""
        parts.append(f"Risk: {p.injury_risk_score:.1f}/10{lbl}{stints}")
    if p.pt_confidence_tier:
        parts.append(f"PT: {p.pt_confidence_tier} ({p.pt_confidence:.0f}/100)")
    return "    " + "  |  ".join(parts) if parts else ""


def _marginal_lines(trade: dict) -> list[str]:
    """Standings-impact block for a trade result dict (both sides)."""
    lines: list[str] = []
    mm = trade.get("my_marginal_pts")
    if mm is None:
        return lines
    lines.append(f"Standings impact (you):  {mm:+.1f} projected roto pts")
    cats = trade.get("my_marginal_cats") or {}
    if cats:
        swings = "  ".join(f"{c.upper()} {d:+.1f}"
                           for c, d in sorted(cats.items(), key=lambda kv: -kv[1]))
        lines.append(f"  Category point swings: {swings}")
    fills = trade.get("my_replacement_fills") or []
    if fills:
        lines.append(f"  Replacement fill from wire: {', '.join(fills)}")
    lev = trade.get("cat_leverage") or {}
    if lev:
        tags = " | ".join(f"{c.upper()} {lev[c]['leverage_class']}"
                          for c in ("hr", "rbi", "r", "sb", "avg",
                                    "w", "k", "sv", "era", "whip") if c in lev)
        if tags:
            lines.append(f"  Category leverage: {tags}")
    pm = trade.get("partner_marginal_pts")
    other = trade.get("other_team")
    if pm is not None and other:
        lines.append(f"Standings impact ({other}):  {pm:+.1f} projected roto pts")
        pcats = trade.get("partner_marginal_cats") or {}
        if pcats:
            swings = "  ".join(f"{c.upper()} {d:+.1f}"
                               for c, d in sorted(pcats.items(), key=lambda kv: -kv[1]))
            lines.append(f"  Their category point swings: {swings}")
    return lines


def _trade_result_to_text(
    trade: dict,
    drop_results=None,
    add_results=None,
    activate_results=None,
) -> str:
    """
    Format a trade evaluation dict as plain text for the trade output box.
    Optionally includes chained drop/add/activate results after the trade block.
    """
    lines = ["You send:"]
    for p in trade["your_side"]:
        lines.append(f"  {p.name:26s} SGP: {p.total_sgp:+.2f}  Value: {p.unit_value:.1f} units")
        detail = _player_phase2_line(p)
        if detail:
            lines.append(detail)
    lines.append(
        f"  {'TOTAL':26s} SGP: {trade['your_total_sgp']:+.2f}"
        f"  Value: {trade['your_unit_value']:.1f} units"
    )
    lines.append("")
    lines.append("You receive:")
    for p in trade["their_side"]:
        lines.append(f"  {p.name:26s} SGP: {p.total_sgp:+.2f}  Value: {p.unit_value:.1f} units")
        detail = _player_phase2_line(p)
        if detail:
            lines.append(detail)
    lines.append(
        f"  {'TOTAL':26s} SGP: {trade['their_total_sgp']:+.2f}"
        f"  Value: {trade['their_unit_value']:.1f} units"
    )
    lines.append("")

    # ── Trade-level verdict ───────────────────────────────────────────
    sign = "+" if trade["sgp_delta"] >= 0 else ""
    lines.append(f"Net SGP delta:   {sign}{trade['sgp_delta']:.2f} pts")
    sign = "+" if trade["unit_value_delta"] >= 0 else ""
    lines.append(f"Net unit delta:  {sign}{trade['unit_value_delta']:.1f} units")
    lines.extend(_marginal_lines(trade))
    lines.append(f"Verdict:         {trade['verdict']}")

    # ── Your standings context ────────────────────────────────────────
    ctx = trade.get("standings_context")
    if ctx is not None:
        try:
            _ensure_move_eval_path()
            from standings_context import format_standings_context
            lines.extend(format_standings_context(ctx))
        except Exception:
            pass

    # ── Other team's standings context (ripple effect) ────────────────
    other_ctx   = trade.get("other_standings_context")
    other_team  = trade.get("other_team")
    if other_ctx is not None and other_team:
        try:
            _ensure_move_eval_path()
            from standings_context import format_standings_context
            lines.append("")
            lines.append(f"  ── {other_team} standings impact ──")
            for line in format_standings_context(other_ctx):
                lines.append(line)
        except Exception:
            pass

    # ── Chained drops ────────────────────────────────────────────────
    if drop_results:
        lines.append("")
        lines.append("  ── Follow-on drops ──")
        for dr in drop_results:
            name  = dr.player_out.name if dr.player_out else "?"
            delta = dr.sgp_delta
            sign  = "+" if delta >= 0 else ""
            lines.append(f"  DROP  {name:24s} SGP: {sign}{delta:.2f}")

    # ── Chained adds ─────────────────────────────────────────────────
    if add_results:
        lines.append("")
        lines.append("  ── Follow-on adds (FAAB) ──")
        for ar in add_results:
            name  = ar.player_in.name if ar.player_in else "?"
            delta = ar.sgp_delta
            sign  = "+" if delta >= 0 else ""
            lines.append(f"  ADD      {name:22s} SGP: {sign}{delta:.2f}")

    # ── Activations from bench / IR ───────────────────────────────────
    if activate_results:
        lines.append("")
        lines.append("  ── Activate from bench/IR ──")
        for ar in activate_results:
            name  = ar.player_in.name if ar.player_in else "?"
            delta = ar.sgp_delta
            sign  = "+" if delta >= 0 else ""
            lines.append(f"  ACTIVATE {name:22s} SGP: {sign}{delta:.2f}")

    # ── Combined verdict (if any follow-on moves) ─────────────────────
    if drop_results or add_results or activate_results:
        drop_sgp  = sum(r.sgp_delta for r in (drop_results     or []))
        add_sgp   = sum(r.sgp_delta for r in (add_results      or []))
        act_sgp   = sum(r.sgp_delta for r in (activate_results or []))
        combined  = trade["sgp_delta"] + drop_sgp + add_sgp + act_sgp
        csign     = "+" if combined >= 0 else ""
        lines.append("")
        lines.append("  ── Combined transaction chain ──")
        tsign = "+" if trade["sgp_delta"] >= 0 else ""
        lines.append(f"  Trade:          {tsign}{trade['sgp_delta']:.2f} SGP")
        if drop_results:
            dsign = "+" if drop_sgp >= 0 else ""
            lines.append(f"  Drops:          {dsign}{drop_sgp:.2f} SGP")
        if add_results:
            asign = "+" if add_sgp >= 0 else ""
            lines.append(f"  FAAB adds:      {asign}{add_sgp:.2f} SGP")
        if activate_results:
            xsign = "+" if act_sgp >= 0 else ""
            lines.append(f"  Activations:    {xsign}{act_sgp:.2f} SGP")
        lines.append(f"  ─────────────────────────────")
        lines.append(f"  Net total:      {csign}{combined:.2f} SGP")
        combined_verdict = (
            "Win  (net positive)" if combined > 0.5
            else "Loss (net negative)" if combined < -0.5
            else "Fair trade (net)"
        )
        lines.append(f"  Combined verdict: {combined_verdict}")

    if trade.get("projection_mode") == "ros":
        lines.append("")
        lines.append("  [Projection mode: ROS (Rest of Season)]")

    if trade["warnings"]:
        lines.append("")
        for w in trade["warnings"]:
            lines.append(f"[!] {w}")
    return "\n".join(lines)


def _ensure_move_eval_path():
    """Make sure move_evaluator/ is on sys.path (idempotent)."""
    p = str(_MOVE_EVAL_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)


# ---------------------------------------------------------------------------
# AYRL teams list
# ---------------------------------------------------------------------------

_AYRL_TEAMS = [
    "", "Big Reds Roids", "Bombers", "Boulders", "Gems", "Globetrotters",
    "Hanover Shoes", "Lancers", "Legacy", "OGs", "Stompers",
    "Trade Winds", "Yankees",
]

# ---------------------------------------------------------------------------
# Tab widget
# ---------------------------------------------------------------------------

class MovesTab(ctk.CTkFrame):
    """Move Evaluator: Pickup/Drop and Trade sub-tabs."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        self._ros_var = ctk.BooleanVar(value=False)
        self._player_names: list[str] = []
        self._names_loaded = False
        self._build()
        # Load projection names in background
        self._load_player_names()

    # ------------------------------------------------------------------
    # Background player name loading for autocomplete
    # ------------------------------------------------------------------

    def _load_player_names(self):
        """Load all player names from projections for autocomplete."""
        def worker():
            try:
                _ensure_move_eval_path()
                from projections import get_blended_batting, get_blended_pitching
                names = set()
                bat = get_blended_batting()
                if not bat.empty and "player_name" in bat.columns:
                    names.update(bat["player_name"].dropna().tolist())
                pit = get_blended_pitching()
                if not pit.empty and "player_name" in pit.columns:
                    names.update(pit["player_name"].dropna().tolist())
                sorted_names = sorted(names)
                self.after(0, lambda: self._on_names_loaded(sorted_names))
            except Exception:
                pass  # autocomplete just won't work until names load

        threading.Thread(target=worker, daemon=True).start()

    def _on_names_loaded(self, names: list[str]):
        """Push loaded names into all autocomplete entries."""
        self._player_names = names
        self._names_loaded = True
        for entry in self._all_autocomplete_entries:
            entry.set_candidates(names)

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build(self):
        self._all_autocomplete_entries: list[AutocompleteEntry] = []

        # ── Header row ────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color=BG_MAIN, corner_radius=0)
        hdr.pack(fill="x", padx=30, pady=(24, 0))

        ctk.CTkLabel(
            hdr, text="Move Evaluator",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(side="left")

        InfoButton(
            hdr, title="Move Evaluator", body=_MOVES_EXPLAINER,
        ).pack(side="left", padx=(10, 0))

        # ROS mode toggle (right side of header)
        ctk.CTkLabel(
            hdr, text="Projection mode:",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(side="right", padx=(0, 6))
        ctk.CTkCheckBox(
            hdr,
            text="ROS Mode",
            variable=self._ros_var,
            font=FONT_SMALL,
            text_color=FG_DIM,
            fg_color=BLUE,
            hover_color=BLUE,
            checkmark_color=WHITE,
        ).pack(side="right")

        ctk.CTkLabel(
            self,
            text="AYRL 5x5 Roto decision support: SGP delta, unit value, injury risk, opponent impact.",
            font=FONT_SMALL,
            text_color=FG_DIM,
        ).pack(anchor="w", padx=30, pady=(4, 4))

        # Verdict banner color key (applies to both sub-tabs)
        Legend(self, [
            (POSITIVE, "Positive / Win"),
            (GOLD, "Fair value"),
            (RED, "Negative / Loss"),
        ]).pack(anchor="w", padx=30, pady=(0, 12))

        # ── Inner CTkTabview (Pickup / Drop | Trade) ──────────────────
        self._tabview = ctk.CTkTabview(
            self,
            fg_color=BG_PANEL,
            segmented_button_fg_color=BG_PANEL,
            segmented_button_selected_color=BLUE,
            segmented_button_selected_hover_color="#1557B0",
            segmented_button_unselected_color=BG_PANEL,
            segmented_button_unselected_hover_color="#253050",
            text_color=FG_PRIMARY,
            text_color_disabled=FG_DIM,
            corner_radius=10,
        )
        self._tabview.pack(fill="both", expand=True, padx=24, pady=(0, 20))

        self._tabview.add("Pickup / Drop")
        self._tabview.add("Trade")

        self._build_pickup_pane(self._tabview.tab("Pickup / Drop"))
        self._build_trade_pane(self._tabview.tab("Trade"))

    # ------------------------------------------------------------------
    # Pickup / Drop pane
    # ------------------------------------------------------------------

    def _build_pickup_pane(self, parent: ctk.CTkFrame):
        inputs = ctk.CTkFrame(parent, fg_color="transparent")
        inputs.pack(fill="x", padx=16, pady=(14, 0))

        # ── Row 1: Player In | Player Out ─────────────────────────────
        row1 = ctk.CTkFrame(inputs, fg_color="transparent")
        row1.pack(fill="x", pady=(0, 8))
        row1.columnconfigure(1, weight=1)
        row1.columnconfigure(3, weight=1)

        ctk.CTkLabel(
            row1, text="Player In (Add):", font=FONT_BODY,
            text_color=FG_PRIMARY, width=150, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_in = AutocompleteEntry(
            row1, candidates=self._player_names, multi=False,
        )
        self._entry_in.grid(row=0, column=1, sticky="ew", padx=(4, 18))
        self._all_autocomplete_entries.append(self._entry_in)

        ctk.CTkLabel(
            row1, text="Player Out (Drop):", font=FONT_BODY,
            text_color=FG_PRIMARY, width=155, anchor="w",
        ).grid(row=0, column=2, sticky="w")
        self._entry_out = AutocompleteEntry(
            row1, candidates=self._player_names, multi=False,
        )
        self._entry_out.grid(row=0, column=3, sticky="ew", padx=(4, 0))
        self._all_autocomplete_entries.append(self._entry_out)

        # ── Row 2: Bid | Year | Evaluate ──────────────────────────────
        row2 = ctk.CTkFrame(inputs, fg_color="transparent")
        row2.pack(fill="x", pady=(0, 4))

        ctk.CTkLabel(
            row2, text="Bid (units):", font=FONT_BODY, text_color=FG_PRIMARY,
        ).pack(side="left")
        self._entry_bid = ctk.CTkEntry(
            row2, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6, width=70,
        )
        self._entry_bid.pack(side="left", padx=(4, 20))

        ctk.CTkLabel(
            row2, text="Year:", font=FONT_BODY, text_color=FG_PRIMARY,
        ).pack(side="left")
        self._entry_year_pickup = ctk.CTkEntry(
            row2, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6, width=62,
        )
        self._entry_year_pickup.insert(0, str(current_year()))
        self._entry_year_pickup.pack(side="left", padx=(4, 20))

        self._btn_evaluate = ctk.CTkButton(
            row2,
            text="Evaluate",
            font=FONT_BODY,
            fg_color=BLUE,
            hover_color="#1557B0",
            corner_radius=8,
            width=110,
            command=self._run_pickup_eval,
        )
        self._btn_evaluate.pack(side="left")

        # ── Verdict banner ─────────────────────────────────────────────
        self._verdict_label = ctk.CTkLabel(
            parent, text="", font=FONT_SUBHEADER, text_color=FG_DIM,
        )
        self._verdict_label.pack(anchor="w", padx=20, pady=(10, 2))

        # ── Output textbox ─────────────────────────────────────────────
        self._output_pickup = ctk.CTkTextbox(
            parent,
            font=FONT_MONO,
            fg_color=BG_MAIN,
            text_color=FG_PRIMARY,
            corner_radius=8,
            state="disabled",
            wrap="word",
        )
        self._output_pickup.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        # Only the bid field triggers evaluate on Return (it's not autocomplete)
        self._entry_bid.bind("<Return>", lambda e: self._run_pickup_eval())

    def _run_pickup_eval(self):
        player_in  = self._entry_in.get().strip()  or None
        player_out = self._entry_out.get().strip()  or None
        bid_str    = self._entry_bid.get().strip()
        year_str   = self._entry_year_pickup.get().strip()

        if not player_in and not player_out:
            self._set_output(self._output_pickup, "Enter at least one player name.")
            return

        try:
            bid  = int(bid_str)  if bid_str  else None
            year = int(year_str) if year_str else current_year()
        except ValueError:
            self._set_output(self._output_pickup, "Bid and year must be integers.")
            return

        self._verdict_label.configure(text="Evaluating...", text_color=FG_DIM)
        self._set_output(self._output_pickup, "Running evaluation...")
        self._btn_evaluate.configure(state="disabled")
        use_ros = self._ros_var.get()

        def worker():
            try:
                _ensure_move_eval_path()
                from evaluator import evaluate_move
                result  = evaluate_move(
                    player_in_name  = player_in,
                    player_out_name = player_out,
                    bid_cost        = bid,
                    year            = year,
                    use_ros         = use_ros,
                )
                text    = _result_to_text(result)
                # Headline verdict reads from marginal standings points;
                # EV units ride along as the price dimension.
                ev = result.ev_units
                mp = getattr(result, "marginal_pts", None)
                sv = getattr(result, "standings_verdict", "N/A")
                leverage = getattr(result, "cat_leverage", None)
                sgp_total = result.sgp_delta.get("total_sgp_delta", 0.0)
                if mp is not None:
                    ev_part = ""
                    if ev is not None:
                        ev_sign = "+" if ev >= 0 else ""
                        ev_part = f" / EV {ev_sign}{ev:.0f}u"
                    verdict = f"{sv}  ({mp:+.1f} pts{ev_part})"
                    color   = _color_ev(sv)
                elif ev is not None:
                    ev_sign = "+" if ev >= 0 else ""
                    sgp_sign = "+" if sgp_total >= 0 else ""
                    verdict = f"{result.ev_verdict}  ({ev_sign}{ev:.0f} units / {sgp_sign}{sgp_total:.1f} SGP)"
                    color   = _color_ev(result.ev_verdict)
                else:
                    sgp_sign = "+" if sgp_total >= 0 else ""
                    verdict = f"{sgp_sign}{sgp_total:.1f} SGP"
                    color   = _color_ev(result.ev_verdict)
                self.after(0, lambda: self._on_pickup_done(text, verdict, color, leverage))
            except Exception as exc:
                msg = f"Error: {exc}"
                self.after(0, lambda: self._on_pickup_done(msg, "Error", RED))
            finally:
                self.after(0, lambda: self._btn_evaluate.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_pickup_done(self, text: str, verdict: str, color: str,
                        cat_leverage: dict | None = None):
        self._verdict_label.configure(text=verdict, text_color=color)
        self._set_output(self._output_pickup, text, cat_leverage)

    # ------------------------------------------------------------------
    # Trade pane
    # ------------------------------------------------------------------

    def _build_trade_pane(self, parent: ctk.CTkFrame):
        # Store parent for roster picker popup positioning
        self._trade_parent = parent

        # ── Scrollable input area ────────────────────────────────────
        inputs = ctk.CTkFrame(parent, fg_color="transparent")
        inputs.pack(fill="x", padx=16, pady=(14, 0))

        ctk.CTkLabel(
            inputs,
            text="Player names autocomplete as you type. Select a trade partner to browse their roster.",
            font=FONT_SMALL,
            text_color=FG_DIM,
        ).pack(anchor="w", pady=(0, 10))

        # ── You SEND ──────────────────────────────────────────────────
        row1 = ctk.CTkFrame(inputs, fg_color="transparent")
        row1.pack(fill="x", pady=(0, 8))
        row1.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row1, text="You SEND:", font=FONT_BODY,
            text_color=FG_PRIMARY, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_trade_out = AutocompleteEntry(
            row1, candidates=self._player_names, multi=True,
        )
        self._entry_trade_out.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._all_autocomplete_entries.append(self._entry_trade_out)

        # ── You RECEIVE ───────────────────────────────────────────────
        row2 = ctk.CTkFrame(inputs, fg_color="transparent")
        row2.pack(fill="x", pady=(0, 8))
        row2.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row2, text="You RECEIVE:", font=FONT_BODY,
            text_color=FG_PRIMARY, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_trade_in = AutocompleteEntry(
            row2, candidates=self._player_names, multi=True,
        )
        self._entry_trade_in.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._all_autocomplete_entries.append(self._entry_trade_in)

        # ── Trading with (team 1) ────────────────────────────────────
        row_tw = ctk.CTkFrame(inputs, fg_color="transparent")
        row_tw.pack(fill="x", pady=(0, 8))
        row_tw.columnconfigure(1, weight=0)
        ctk.CTkLabel(
            row_tw, text="Trading with:", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._trade_with_var = ctk.StringVar(value="")
        self._trade_with_combo = ctk.CTkComboBox(
            row_tw, variable=self._trade_with_var,
            values=_AYRL_TEAMS, width=200, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_INPUT, text_color=FG_PRIMARY,
            button_color=BG_INPUT, dropdown_fg_color=BG_PANEL,
            dropdown_text_color=FG_PRIMARY,
            command=self._on_team_selected,
        )
        self._trade_with_combo.grid(row=0, column=1, sticky="w", padx=(4, 6))

        self._roster_btn = ctk.CTkButton(
            row_tw, text="Browse Roster", width=120, font=FONT_SMALL,
            fg_color=NAVY, hover_color=BG_HOVER, text_color=FG_DIM,
            command=self._show_roster_picker,
        )
        self._roster_btn.grid(row=0, column=2, sticky="w", padx=(0, 6))

        ctk.CTkLabel(
            row_tw, text="(shows their standings impact)",
            font=FONT_SMALL, text_color=FG_DIM,
        ).grid(row=0, column=3, sticky="w", padx=(4, 0))

        # ── Three-team trade toggle ──────────────────────────────────
        self._three_team_var = ctk.BooleanVar(value=False)
        row_3t = ctk.CTkFrame(inputs, fg_color="transparent")
        row_3t.pack(fill="x", pady=(0, 4))
        ctk.CTkCheckBox(
            row_3t,
            text="Three-team trade",
            variable=self._three_team_var,
            font=FONT_SMALL,
            text_color=FG_DIM,
            fg_color=BLUE,
            hover_color=BLUE,
            checkmark_color=WHITE,
            command=self._toggle_three_team,
        ).pack(side="left")

        # ── Third team frame (hidden by default) ─────────────────────
        self._team3_frame = ctk.CTkFrame(inputs, fg_color="transparent")
        # Not packed initially; shown via _toggle_three_team

        row_t3_team = ctk.CTkFrame(self._team3_frame, fg_color="transparent")
        row_t3_team.pack(fill="x", pady=(4, 6))
        row_t3_team.columnconfigure(1, weight=0)
        ctk.CTkLabel(
            row_t3_team, text="Third team:", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._team3_var = ctk.StringVar(value="")
        self._team3_combo = ctk.CTkComboBox(
            row_t3_team, variable=self._team3_var,
            values=_AYRL_TEAMS, width=200, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_INPUT, text_color=FG_PRIMARY,
            button_color=BG_INPUT, dropdown_fg_color=BG_PANEL,
            dropdown_text_color=FG_PRIMARY,
            command=self._on_team3_selected,
        )
        self._team3_combo.grid(row=0, column=1, sticky="w", padx=(4, 6))

        self._roster3_btn = ctk.CTkButton(
            row_t3_team, text="Browse Roster", width=120, font=FONT_SMALL,
            fg_color=NAVY, hover_color=BG_HOVER, text_color=FG_DIM,
            command=lambda: self._show_roster_picker(team_var=self._team3_var, target_entry=self._entry_team3_receive),
        )
        self._roster3_btn.grid(row=0, column=2, sticky="w")

        # Team 3 sends to you
        row_t3_send = ctk.CTkFrame(self._team3_frame, fg_color="transparent")
        row_t3_send.pack(fill="x", pady=(0, 6))
        row_t3_send.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row_t3_send, text="They send YOU:", font=FONT_BODY,
            text_color=FG_PRIMARY, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_team3_send = AutocompleteEntry(
            row_t3_send, candidates=self._player_names, multi=True,
        )
        self._entry_team3_send.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._all_autocomplete_entries.append(self._entry_team3_send)

        # You send to team 3
        row_t3_recv = ctk.CTkFrame(self._team3_frame, fg_color="transparent")
        row_t3_recv.pack(fill="x", pady=(0, 6))
        row_t3_recv.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row_t3_recv, text="You send THEM:", font=FONT_BODY,
            text_color=FG_PRIMARY, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_team3_receive = AutocompleteEntry(
            row_t3_recv, candidates=self._player_names, multi=True,
        )
        self._entry_team3_receive.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._all_autocomplete_entries.append(self._entry_team3_receive)

        # ── Optional: follow-on moves ─────────────────────────────────
        ctk.CTkLabel(
            inputs,
            text="Optional follow-on moves (e.g. accept a player just to drop and add via FAAB):",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", pady=(4, 4))

        row_drop = ctk.CTkFrame(inputs, fg_color="transparent")
        row_drop.pack(fill="x", pady=(0, 6))
        row_drop.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row_drop, text="Also DROP:", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_also_drop = AutocompleteEntry(
            row_drop, candidates=self._player_names, multi=True,
            placeholder_text="comma-separated player names",
        )
        self._entry_also_drop.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._all_autocomplete_entries.append(self._entry_also_drop)

        row_add = ctk.CTkFrame(inputs, fg_color="transparent")
        row_add.pack(fill="x", pady=(0, 6))
        row_add.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row_add, text="Also ADD (FAAB):", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_also_add = AutocompleteEntry(
            row_add, candidates=self._player_names, multi=True,
            placeholder_text="comma-separated player names",
        )
        self._entry_also_add.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._all_autocomplete_entries.append(self._entry_also_add)

        # ── Also ACTIVATE from bench / IR ─────────────────────────────
        row_act = ctk.CTkFrame(inputs, fg_color="transparent")
        row_act.pack(fill="x", pady=(0, 4))
        row_act.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row_act, text="Also ACTIVATE:", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_also_activate = AutocompleteEntry(
            row_act, candidates=self._player_names, multi=True,
            placeholder_text="bench/IR player(s) to restore to active roster",
        )
        self._entry_also_activate.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._all_autocomplete_entries.append(self._entry_also_activate)

        # ── Year | Evaluate ───────────────────────────────────────────
        row3 = ctk.CTkFrame(inputs, fg_color="transparent")
        row3.pack(fill="x", pady=(4, 0))
        ctk.CTkLabel(
            row3, text="Year:", font=FONT_BODY, text_color=FG_PRIMARY,
        ).pack(side="left")
        self._entry_year_trade = ctk.CTkEntry(
            row3, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6, width=62,
        )
        self._entry_year_trade.insert(0, str(current_year()))
        self._entry_year_trade.pack(side="left", padx=(4, 20))

        self._btn_trade = ctk.CTkButton(
            row3,
            text="Evaluate Trade",
            font=FONT_BODY,
            fg_color=BLUE,
            hover_color="#1557B0",
            corner_radius=8,
            width=140,
            command=self._run_trade_eval,
        )
        self._btn_trade.pack(side="left")

        # ── Trade verdict banner ─────────────────────────────────────
        self._trade_verdict_label = ctk.CTkLabel(
            parent, text="", font=FONT_SUBHEADER, text_color=FG_DIM,
        )
        self._trade_verdict_label.pack(anchor="w", padx=20, pady=(10, 2))

        # ── Output textbox ────────────────────────────────────────────
        self._output_trade = ctk.CTkTextbox(
            parent,
            font=FONT_MONO,
            fg_color=BG_MAIN,
            text_color=FG_PRIMARY,
            corner_radius=8,
            state="disabled",
            wrap="word",
        )
        self._output_trade.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        # No Return-to-evaluate binding on trade fields.
        # Return is used by autocomplete to accept a suggestion.
        # User clicks "Evaluate Trade" button when ready.

    # ── Three-team toggle ─────────────────────────────────────────────

    def _toggle_three_team(self):
        if self._three_team_var.get():
            self._team3_frame.pack(fill="x", pady=(0, 4))
        else:
            self._team3_frame.pack_forget()

    # ── Team selection callbacks ──────────────────────────────────────

    def _on_team_selected(self, team_name: str):
        """Called when the 'Trading with' dropdown changes."""
        pass  # Roster loaded on demand via Browse Roster button

    def _on_team3_selected(self, team_name: str):
        """Called when third team dropdown changes."""
        pass

    # ── Roster picker popup ───────────────────────────────────────────

    def _show_roster_picker(self, team_var=None, target_entry=None):
        """
        Open a popup showing the selected team's roster.
        Double-click a player to append their name to the target entry.
        """
        if team_var is None:
            team_var = self._trade_with_var
        if target_entry is None:
            target_entry = self._entry_trade_in

        team_name = team_var.get().strip()
        if not team_name:
            return

        # Load roster in background, then show popup
        def worker():
            try:
                _ensure_move_eval_path()
                from roster import load_rosters
                from projections import get_player_projection
                from sgp_engine import compute_player_sgp, load_or_compute_denominators

                year_str = self._entry_year_trade.get().strip()
                year = int(year_str) if year_str else current_year()
                rosters = load_rosters(year)
                if not rosters:
                    self.after(0, lambda: self._set_output(
                        self._output_trade,
                        f"No roster data for {year}. Use Data Refresh first."
                    ))
                    return

                # Find the team (case-insensitive)
                team_roster = None
                for t, players in rosters.items():
                    if t.lower().strip() == team_name.lower().strip():
                        team_roster = players
                        break

                if not team_roster:
                    self.after(0, lambda: self._set_output(
                        self._output_trade,
                        f"'{team_name}' not found in roster data."
                    ))
                    return

                denoms = load_or_compute_denominators()
                enriched = []
                for p in team_roster:
                    name = p.get("player_name", "")
                    try:
                        proj = get_player_projection(name) or {}
                    except Exception:
                        proj = {}
                    sgp = compute_player_sgp(proj, denoms) if proj else {}
                    total_sgp = sgp.get("total_sgp", 0.0)
                    unit_val = max(0, round(total_sgp * 8))
                    enriched.append({
                        **p, "total_sgp": total_sgp, "unit_value": unit_val,
                    })

                # Sort by unit value descending
                enriched.sort(key=lambda x: x["unit_value"], reverse=True)

                self.after(0, lambda: self._open_roster_popup(
                    team_name, enriched, target_entry,
                ))

            except Exception as exc:
                self.after(0, lambda: self._set_output(
                    self._output_trade, f"Error loading roster: {exc}"
                ))

        threading.Thread(target=worker, daemon=True).start()

    def _open_roster_popup(self, team_name: str, roster: list[dict], target_entry):
        """Create a Toplevel popup with the team's roster for selection."""
        popup = tk.Toplevel(self.winfo_toplevel())
        popup.title(f"{team_name} Roster")
        popup.configure(bg=BG_PANEL)
        popup.geometry("500x420")
        popup.transient(self.winfo_toplevel())

        # Title
        title_frame = tk.Frame(popup, bg=BG_PANEL)
        title_frame.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(
            title_frame, text=f"{team_name} Roster",
            font=("SF Pro Text", 14, "bold"),
            fg=GOLD, bg=BG_PANEL,
        ).pack(side="left")
        tk.Label(
            title_frame, text="Double-click to add to trade",
            font=("SF Pro Text", 10),
            fg=FG_DIM, bg=BG_PANEL,
        ).pack(side="right")

        # Listbox with columns (using Treeview for clean display)
        from tkinter import ttk
        style = ttk.Style(popup)
        style.configure(
            "RosterPop.Treeview",
            background=BG_PANEL, foreground=FG_PRIMARY,
            fieldbackground=BG_PANEL, rowheight=24,
            font=("SF Pro Text", 11), borderwidth=0,
        )
        style.configure(
            "RosterPop.Treeview.Heading",
            background=BG_MAIN, foreground=FG_DIM,
            font=("SF Pro Text", 10, "bold"), borderwidth=0, relief="flat",
        )
        style.map(
            "RosterPop.Treeview",
            background=[("selected", BG_HOVER)],
            foreground=[("selected", "white")],
        )

        cols = ("name", "pos", "il", "val", "sgp")
        tree = ttk.Treeview(
            popup, columns=cols, show="headings",
            height=15, style="RosterPop.Treeview",
        )
        tree.heading("name", text="Player", anchor="w")
        tree.heading("pos",  text="Pos",    anchor="center")
        tree.heading("il",   text="IL",     anchor="center")
        tree.heading("val",  text="Val (u)", anchor="center")
        tree.heading("sgp",  text="SGP",    anchor="center")
        tree.column("name", width=200, anchor="w", stretch=True)
        tree.column("pos",  width=50,  anchor="center", stretch=False)
        tree.column("il",   width=30,  anchor="center", stretch=False)
        tree.column("val",  width=60,  anchor="center", stretch=False)
        tree.column("sgp",  width=60,  anchor="center", stretch=False)
        tree.tag_configure("il_row", foreground=RED)

        for p in roster:
            name = p.get("player_name", "?")
            pos = p.get("position", "")
            on_il = p.get("on_il", False)
            unit_val = p.get("unit_value", 0)
            total_sgp = p.get("total_sgp", 0.0)
            tag = ("il_row",) if on_il else ()
            tree.insert("", "end", values=(
                name, pos, "IL" if on_il else "",
                f"{unit_val}u", f"{total_sgp:.1f}",
            ), tags=tag)

        # Color key + column units (packed side=bottom before the tree so it
        # takes the full-width strip directly under the table)
        Legend(popup, [
            (RED, "On IL"),
            (None, "Val = unit value, SGP = standings gain pts"),
        ]).pack(side="bottom", fill="x", padx=12, pady=(0, 6))

        sb = ttk.Scrollbar(popup, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True, padx=8, pady=(0, 8))

        def on_double_click(event):
            item = tree.focus()
            if not item:
                return
            player_name = tree.item(item, "values")[0]
            # Append to target entry (comma-separated)
            current = target_entry.get().strip()
            if current and not current.endswith(","):
                target_entry.delete(0, tk.END)
                target_entry.insert(0, f"{current}, {player_name}")
            else:
                if current:
                    target_entry.delete(0, tk.END)
                    target_entry.insert(0, f"{current} {player_name}")
                else:
                    target_entry.delete(0, tk.END)
                    target_entry.insert(0, player_name)

        tree.bind("<Double-1>", on_double_click)

        # Close button
        close_btn = tk.Button(
            popup, text="Done", font=("SF Pro Text", 11),
            bg=BLUE, fg="white", relief="flat", padx=20, pady=4,
            command=popup.destroy,
        )
        close_btn.pack(pady=(0, 10))

    # ── Trade evaluation ──────────────────────────────────────────────

    def _run_trade_eval(self):
        out_str      = self._entry_trade_out.get().strip()
        in_str       = self._entry_trade_in.get().strip()
        year_str     = self._entry_year_trade.get().strip()
        other_team   = self._trade_with_var.get().strip() or None
        drop_str     = self._entry_also_drop.get().strip()
        add_str      = self._entry_also_add.get().strip()
        activate_str = self._entry_also_activate.get().strip()

        is_three_team = self._three_team_var.get()
        team3_name = self._team3_var.get().strip() if is_three_team else None
        team3_send_str = self._entry_team3_send.get().strip() if is_three_team else ""
        team3_recv_str = self._entry_team3_receive.get().strip() if is_three_team else ""

        if not out_str and not in_str and not (is_three_team and (team3_send_str or team3_recv_str)):
            self._set_output(self._output_trade, "Enter players for at least one side of the trade.")
            return

        try:
            year = int(year_str) if year_str else current_year()
        except ValueError:
            self._set_output(self._output_trade, "Year must be an integer.")
            return

        your_out       = [n.strip() for n in out_str.split(",")      if n.strip()]
        their_in       = [n.strip() for n in in_str.split(",")       if n.strip()]
        also_drops     = [n.strip() for n in drop_str.split(",")     if n.strip()]
        also_adds      = [n.strip() for n in add_str.split(",")      if n.strip()]
        also_activates = [n.strip() for n in activate_str.split(",") if n.strip()]

        # Three-team: additional players
        team3_send = [n.strip() for n in team3_send_str.split(",") if n.strip()] if is_three_team else []
        team3_recv = [n.strip() for n in team3_recv_str.split(",") if n.strip()] if is_three_team else []

        self._trade_verdict_label.configure(text="Evaluating...", text_color=FG_DIM)
        self._set_output(self._output_trade, "Running trade evaluation...")
        self._btn_trade.configure(state="disabled")
        use_ros = self._ros_var.get()

        def worker():
            try:
                _ensure_move_eval_path()
                from evaluator import evaluate_trade, evaluate_move

                # --- Primary trade: You SEND vs You RECEIVE from team 1 ---
                # In a three-team trade, combine:
                #   You send out: your_out + team3_recv (you also send to team 3)
                #   You receive:  their_in + team3_send (you receive from both)
                all_you_send    = your_out + team3_recv
                all_you_receive = their_in + team3_send

                result = evaluate_trade(
                    all_you_send, all_you_receive,
                    year=year, use_ros=use_ros, other_team=other_team,
                )

                # Build output text
                if is_three_team and (team3_send or team3_recv):
                    text = _three_team_trade_to_text(
                        result, other_team, team3_name,
                        your_out, their_in,
                        team3_recv, team3_send,
                    )
                else:
                    # Chained drop evaluations
                    drop_results = []
                    for drop_name in also_drops:
                        try:
                            dr = evaluate_move(
                                player_out_name=drop_name,
                                move_type="drop", year=year, use_ros=use_ros,
                            )
                            drop_results.append(dr)
                        except Exception:
                            pass

                    add_results = []
                    for add_name in also_adds:
                        try:
                            ar = evaluate_move(
                                player_in_name=add_name,
                                move_type="pickup", year=year, use_ros=use_ros,
                            )
                            add_results.append(ar)
                        except Exception:
                            pass

                    activate_results = []
                    for act_name in also_activates:
                        try:
                            ar = evaluate_move(
                                player_in_name=act_name,
                                move_type="pickup", year=year, use_ros=use_ros,
                            )
                            activate_results.append(ar)
                        except Exception:
                            pass

                    text = _trade_result_to_text(
                        result,
                        drop_results     or None,
                        add_results      or None,
                        activate_results or None,
                    )

                    # Verdict: use combined SGP if chained moves present
                    if drop_results or add_results or activate_results:
                        combined = (
                            result["sgp_delta"]
                            + sum(r.sgp_delta for r in drop_results)
                            + sum(r.sgp_delta for r in add_results)
                            + sum(r.sgp_delta for r in activate_results)
                        )
                        sgp_sign = "+" if combined >= 0 else ""
                        if combined > 0.5:
                            verdict = f"Chain Win  ({sgp_sign}{combined:.1f} SGP)"
                        elif combined < -0.5:
                            verdict = f"Chain Loss  ({sgp_sign}{combined:.1f} SGP)"
                        else:
                            verdict = f"Fair (chain net {sgp_sign}{combined:.1f} SGP)"
                        color = POSITIVE if "Win" in verdict else (RED if "Loss" in verdict else GOLD)
                        self.after(0, lambda: self._on_trade_done(
                            text, verdict, color, result.get("cat_leverage")))
                        return

                mm = result.get("my_marginal_pts")
                base = result["verdict"].split("(")[0].strip()
                if mm is not None:
                    pm = result.get("partner_marginal_pts")
                    partner_part = f" / partner {pm:+.1f}" if pm is not None else ""
                    verdict = f"{base}  ({mm:+.1f} standings pts{partner_part})"
                else:
                    sgp = result["sgp_delta"]
                    uv = result["unit_value_delta"]
                    sgp_sign = "+" if sgp >= 0 else ""
                    uv_sign = "+" if uv >= 0 else ""
                    verdict = f"{base}  ({sgp_sign}{sgp:.1f} SGP / {uv_sign}{uv:.0f} units)"
                color = _color_ev(result["verdict"])
                leverage = result.get("cat_leverage")
                self.after(0, lambda: self._on_trade_done(text, verdict, color, leverage))
            except Exception as exc:
                msg = f"Error: {exc}"
                self.after(0, lambda: self._on_trade_done(msg, "Error", RED))
            finally:
                self.after(0, lambda: self._btn_trade.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_trade_done(self, text: str, verdict: str, color: str,
                       cat_leverage: dict | None = None):
        self._trade_verdict_label.configure(text=verdict, text_color=color)
        self._set_output(self._output_trade, text, cat_leverage)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _set_output(self, widget: ctk.CTkTextbox, text: str, cat_leverage: dict | None = None):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("end", text)
        if cat_leverage:
            try:
                widget.tag_config("lev_gain", foreground=POSITIVE)
                widget.tag_config("lev_dead", foreground=FG_DIM)
                for ln, s, e, tag in _leverage_spans(text, cat_leverage):
                    widget.tag_add(tag, f"{ln}.{s}", f"{ln}.{e}")
            except Exception:
                pass  # tag support missing: plain text is still correct
        widget.configure(state="disabled")


# ---------------------------------------------------------------------------
# Three-team trade text formatter
# ---------------------------------------------------------------------------

def _three_team_trade_to_text(
    result: dict,
    team1_name: str | None,
    team3_name: str | None,
    you_send_team1: list[str],
    you_recv_team1: list[str],
    you_send_team3: list[str],
    you_recv_team3: list[str],
) -> str:
    """Format a three-team trade evaluation."""
    lines = ["═══ THREE-TEAM TRADE ═══", ""]

    t1 = team1_name or "Team 2"
    t3 = team3_name or "Team 3"

    # Leg 1: You <-> Team 1
    lines.append(f"── You ↔ {t1} ──")
    if you_send_team1:
        lines.append(f"  You send:    {', '.join(you_send_team1)}")
    if you_recv_team1:
        lines.append(f"  You receive: {', '.join(you_recv_team1)}")
    lines.append("")

    # Leg 2: You <-> Team 3
    lines.append(f"── You ↔ {t3} ──")
    if you_send_team3:
        lines.append(f"  You send:    {', '.join(you_send_team3)}")
    if you_recv_team3:
        lines.append(f"  You receive: {', '.join(you_recv_team3)}")
    lines.append("")

    # Net impact on your team
    lines.append("── NET IMPACT ON YOUR TEAM ──")
    lines.append("You send (total):")
    for p in result["your_side"]:
        lines.append(f"  {p.name:26s} SGP: {p.total_sgp:+.2f}  Value: {p.unit_value:.1f} units")
        detail = _player_phase2_line(p)
        if detail:
            lines.append(detail)
    lines.append(
        f"  {'TOTAL':26s} SGP: {result['your_total_sgp']:+.2f}"
        f"  Value: {result['your_unit_value']:.1f} units"
    )
    lines.append("")

    lines.append("You receive (total):")
    for p in result["their_side"]:
        lines.append(f"  {p.name:26s} SGP: {p.total_sgp:+.2f}  Value: {p.unit_value:.1f} units")
        detail = _player_phase2_line(p)
        if detail:
            lines.append(detail)
    lines.append(
        f"  {'TOTAL':26s} SGP: {result['their_total_sgp']:+.2f}"
        f"  Value: {result['their_unit_value']:.1f} units"
    )
    lines.append("")

    sign = "+" if result["sgp_delta"] >= 0 else ""
    lines.append(f"Net SGP delta:   {sign}{result['sgp_delta']:.2f} pts")
    sign = "+" if result["unit_value_delta"] >= 0 else ""
    lines.append(f"Net unit delta:  {sign}{result['unit_value_delta']:.1f} units")
    lines.extend(_marginal_lines(result))
    lines.append(f"Verdict:         {result['verdict']}")

    # Standings context
    ctx = result.get("standings_context")
    if ctx is not None:
        try:
            _ensure_move_eval_path()
            from standings_context import format_standings_context
            lines.extend(format_standings_context(ctx))
        except Exception:
            pass

    if result.get("projection_mode") == "ros":
        lines.append("")
        lines.append("  [Projection mode: ROS (Rest of Season)]")

    if result["warnings"]:
        lines.append("")
        for w in result["warnings"]:
            lines.append(f"[!] {w}")

    return "\n".join(lines)
