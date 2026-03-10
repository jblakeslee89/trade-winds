"""
moves_tab.py -- Move Evaluator tab (Phase 2).

Two sub-tabs via CTkTabview:
  - Pickup / Drop: evaluate a single add/drop with optional bid cost
  - Trade: comma-separated multi-player side-by-side evaluation

All evaluation logic lives in move_evaluator/evaluator.py unchanged.
Imports from that package are done lazily inside worker threads so the
app starts fast regardless of whether projections are loaded.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import customtkinter as ctk

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT,
    BLUE, GOLD, RED, WHITE,
    POSITIVE,
    FG_PRIMARY, FG_DIM,
    FONT_HEADER, FONT_SUBHEADER, FONT_BODY, FONT_SMALL, FONT_MONO,
)

# Path to move_evaluator package (set by app.py on startup, but we guard here too)
_MOVE_EVAL_DIR = Path(__file__).parent.parent.parent / "move_evaluator"


# ---------------------------------------------------------------------------
# Module-level formatting helpers (mirrors app_eval.py)
# ---------------------------------------------------------------------------

def _color_ev(verdict: str) -> str:
    """Map an EV verdict string to a theme color."""
    if "Positive" in verdict or "Win" in verdict:
        return POSITIVE
    if "Negative" in verdict or "Loss" in verdict:
        return RED
    if "Fair" in verdict:
        return GOLD
    return FG_DIM


def _result_to_text(result) -> str:
    """Format an EvalResult as plain text for the pickup output box."""
    lines = list(result.summary_lines)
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
        parts.append(f"Risk: {p.injury_risk_score:.1f}{lbl}{stints}")
    if p.pt_confidence_tier:
        parts.append(f"PT: {p.pt_confidence_tier} ({p.pt_confidence:.0f})")
    return "    " + "  |  ".join(parts) if parts else ""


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
# Tab widget
# ---------------------------------------------------------------------------

class MovesTab(ctk.CTkFrame):
    """Move Evaluator — Pickup/Drop and Trade sub-tabs."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        self._ros_var = ctk.BooleanVar(value=False)
        self._build()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build(self):
        # ── Header row ────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color=BG_MAIN, corner_radius=0)
        hdr.pack(fill="x", padx=30, pady=(24, 0))

        ctk.CTkLabel(
            hdr, text="Move Evaluator",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(side="left")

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
            text="AYRL 5x5 Roto decision support — SGP delta, unit value, injury risk, opponent impact.",
            font=FONT_SMALL,
            text_color=FG_DIM,
        ).pack(anchor="w", padx=30, pady=(4, 14))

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
        self._entry_in = ctk.CTkEntry(
            row1, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6,
        )
        self._entry_in.grid(row=0, column=1, sticky="ew", padx=(4, 18))

        ctk.CTkLabel(
            row1, text="Player Out (Drop):", font=FONT_BODY,
            text_color=FG_PRIMARY, width=155, anchor="w",
        ).grid(row=0, column=2, sticky="w")
        self._entry_out = ctk.CTkEntry(
            row1, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6,
        )
        self._entry_out.grid(row=0, column=3, sticky="ew", padx=(4, 0))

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
        self._entry_year_pickup.insert(0, "2026")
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

        # Enter key bindings
        for entry in (self._entry_in, self._entry_out, self._entry_bid):
            entry.bind("<Return>", lambda e: self._run_pickup_eval())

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
            year = int(year_str) if year_str else 2026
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
                verdict = result.ev_verdict
                color   = _color_ev(verdict)
                self.after(0, lambda: self._on_pickup_done(text, verdict, color))
            except Exception as exc:
                msg = f"Error: {exc}"
                self.after(0, lambda: self._on_pickup_done(msg, "Error", RED))
            finally:
                self.after(0, lambda: self._btn_evaluate.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_pickup_done(self, text: str, verdict: str, color: str):
        self._verdict_label.configure(text=verdict, text_color=color)
        self._set_output(self._output_pickup, text)

    # ------------------------------------------------------------------
    # Trade pane
    # ------------------------------------------------------------------

    def _build_trade_pane(self, parent: ctk.CTkFrame):
        _AYRL_TEAMS = [
            "", "Big Reds Roids", "Bombers", "Boulders", "Gems", "Globetrotters",
            "Hanover Shoes", "Lancers", "Legacy", "OGs", "Stompers",
            "Trade Winds", "White Knights", "Yankees",
        ]

        inputs = ctk.CTkFrame(parent, fg_color="transparent")
        inputs.pack(fill="x", padx=16, pady=(14, 0))

        ctk.CTkLabel(
            inputs,
            text="Enter comma-separated player names for each side of the trade.",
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
        self._entry_trade_out = ctk.CTkEntry(
            row1, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6,
        )
        self._entry_trade_out.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # ── You RECEIVE ───────────────────────────────────────────────
        row2 = ctk.CTkFrame(inputs, fg_color="transparent")
        row2.pack(fill="x", pady=(0, 8))
        row2.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row2, text="You RECEIVE:", font=FONT_BODY,
            text_color=FG_PRIMARY, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_trade_in = ctk.CTkEntry(
            row2, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6,
        )
        self._entry_trade_in.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # ── Trading with (for league ripple effects) ───────────────────
        row_tw = ctk.CTkFrame(inputs, fg_color="transparent")
        row_tw.pack(fill="x", pady=(0, 8))
        row_tw.columnconfigure(1, weight=0)
        ctk.CTkLabel(
            row_tw, text="Trading with:", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._trade_with_var = ctk.StringVar(value="")
        ctk.CTkComboBox(
            row_tw, variable=self._trade_with_var,
            values=_AYRL_TEAMS, width=230, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_INPUT, text_color=FG_PRIMARY,
            button_color=BG_INPUT, dropdown_fg_color=BG_PANEL,
            dropdown_text_color=FG_PRIMARY,
        ).grid(row=0, column=1, sticky="w", padx=(4, 0))
        ctk.CTkLabel(
            row_tw, text="(optional — shows their standings impact too)",
            font=FONT_SMALL, text_color=FG_DIM,
        ).grid(row=0, column=2, sticky="w", padx=(10, 0))

        # ── Optional: follow-on moves ─────────────────────────────────
        ctk.CTkLabel(
            inputs,
            text="Optional follow-on moves (e.g. you accept a player just to drop and add via FAAB):",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", pady=(4, 4))

        row_drop = ctk.CTkFrame(inputs, fg_color="transparent")
        row_drop.pack(fill="x", pady=(0, 6))
        row_drop.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row_drop, text="Also DROP:", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_also_drop = ctk.CTkEntry(
            row_drop, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6,
            placeholder_text="comma-separated player names",
        )
        self._entry_also_drop.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        row_add = ctk.CTkFrame(inputs, fg_color="transparent")
        row_add.pack(fill="x", pady=(0, 6))
        row_add.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row_add, text="Also ADD (FAAB):", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_also_add = ctk.CTkEntry(
            row_add, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6,
            placeholder_text="comma-separated player names",
        )
        self._entry_also_add.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # ── Also ACTIVATE from bench / IR ─────────────────────────────
        row_act = ctk.CTkFrame(inputs, fg_color="transparent")
        row_act.pack(fill="x", pady=(0, 4))
        row_act.columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row_act, text="Also ACTIVATE:", font=FONT_BODY,
            text_color=FG_DIM, width=130, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._entry_also_activate = ctk.CTkEntry(
            row_act, font=FONT_BODY, fg_color=BG_INPUT,
            text_color=FG_PRIMARY, border_width=0, corner_radius=6,
            placeholder_text="bench/IR player(s) you will restore to active roster",
        )
        self._entry_also_activate.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        ctk.CTkLabel(
            row_act,
            text="(bench/IR — models their SGP contribution coming off inactive roster)",
            font=FONT_SMALL, text_color=FG_DIM,
        ).grid(row=1, column=1, sticky="w", padx=(4, 0))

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
        self._entry_year_trade.insert(0, "2026")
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

        # ── Trade verdict banner ───────────────────────────────────────
        self._trade_verdict_label = ctk.CTkLabel(
            parent, text="", font=FONT_SUBHEADER, text_color=FG_DIM,
        )
        self._trade_verdict_label.pack(anchor="w", padx=20, pady=(10, 2))

        # ── Output textbox ─────────────────────────────────────────────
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

        self._entry_trade_out.bind("<Return>", lambda e: self._run_trade_eval())
        self._entry_trade_in.bind("<Return>",  lambda e: self._run_trade_eval())

    def _run_trade_eval(self):
        out_str      = self._entry_trade_out.get().strip()
        in_str       = self._entry_trade_in.get().strip()
        year_str     = self._entry_year_trade.get().strip()
        other_team   = self._trade_with_var.get().strip() or None
        drop_str     = self._entry_also_drop.get().strip()
        add_str      = self._entry_also_add.get().strip()
        activate_str = self._entry_also_activate.get().strip()

        if not out_str and not in_str:
            self._set_output(self._output_trade, "Enter players for at least one side of the trade.")
            return

        try:
            year = int(year_str) if year_str else 2026
        except ValueError:
            self._set_output(self._output_trade, "Year must be an integer.")
            return

        your_out       = [n.strip() for n in out_str.split(",")      if n.strip()]
        their_in       = [n.strip() for n in in_str.split(",")       if n.strip()]
        also_drops     = [n.strip() for n in drop_str.split(",")     if n.strip()]
        also_adds      = [n.strip() for n in add_str.split(",")      if n.strip()]
        also_activates = [n.strip() for n in activate_str.split(",") if n.strip()]

        self._trade_verdict_label.configure(text="Evaluating...", text_color=FG_DIM)
        self._set_output(self._output_trade, "Running trade evaluation...")
        self._btn_trade.configure(state="disabled")
        use_ros = self._ros_var.get()

        def worker():
            try:
                _ensure_move_eval_path()
                from evaluator import evaluate_trade, evaluate_move

                result = evaluate_trade(
                    your_out, their_in,
                    year=year, use_ros=use_ros, other_team=other_team,
                )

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

                # Chained FAAB add evaluations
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

                # Chained activate-from-bench/IR evaluations
                # Functionally identical to a player_in_name add but labeled "ACTIVATE"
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
                    if combined > 0.5:
                        verdict = "Chain Win (net positive)"
                    elif combined < -0.5:
                        verdict = "Chain Loss (net negative)"
                    else:
                        verdict = "Fair (chain net)"
                else:
                    verdict = result["verdict"]

                color = POSITIVE if "Win" in verdict else (RED if "Loss" in verdict else GOLD)
                self.after(0, lambda: self._on_trade_done(text, verdict, color))
            except Exception as exc:
                msg = f"Error: {exc}"
                self.after(0, lambda: self._on_trade_done(msg, "Error", RED))
            finally:
                self.after(0, lambda: self._btn_trade.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_trade_done(self, text: str, verdict: str, color: str):
        self._trade_verdict_label.configure(text=verdict, text_color=color)
        self._set_output(self._output_trade, text)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _set_output(self, widget: ctk.CTkTextbox, text: str):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("end", text)
        widget.configure(state="disabled")
