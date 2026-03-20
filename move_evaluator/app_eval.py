"""
app_eval.py — macOS Tkinter UI for Trade Winds Move Evaluator.

Mirrors the style of the existing ayrl_tool/app.py. Four tabs:
  1. Pickup / Drop  — evaluate a single add/drop with bid cost
  2. Trade          — side-by-side trade evaluation
  3. Data Refresh   — on-demand data pull + projection import status
  4. Roster Audit   — my roster vs. category standings (read from cache)

Run with:  python3 app_eval.py
"""

from __future__ import annotations

import json
import sys
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, simpledialog, ttk
from pathlib import Path

# Add parent dir to path so sibling imports work when run directly
sys.path.insert(0, str(Path(__file__).parent))

from data_fetcher import (
    refresh_all, list_missing_projections, list_missing_ros_projections, PROJ_DIR,
)
from fangraphs_importer import (
    PROJECTION_TARGETS,
    ROS_PROJECTION_TARGETS,
    describe_targets,
    describe_ros_targets,
    fetch_js_for,
    process_fetch_result,
    format_results_summary,
    check_login_status_js,
    ImportResult,
)
from evaluator import (
    evaluate_move,
    evaluate_trade,
    print_result,
    EvalResult,
)

# ---------------------------------------------------------------------------
# Colour / style constants (match ayrl_tool aesthetic)
# ---------------------------------------------------------------------------

BG          = "#1e2230"
BG_PANEL    = "#252a3a"
FG          = "#e8eaf0"
FG_DIM      = "#8892aa"
ACCENT      = "#4fc3f7"
ACCENT_DARK = "#0288d1"
GREEN       = "#66bb6a"
RED         = "#ef5350"
YELLOW      = "#ffa726"
FONT_BODY   = ("SF Pro Text", 12)
FONT_MONO   = ("SF Mono", 11)
FONT_HEAD   = ("SF Pro Display", 14, "bold")
FONT_SMALL  = ("SF Pro Text", 10)

PAD = {"padx": 10, "pady": 6}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _color_ev(verdict: str) -> str:
    if "Positive" in verdict:
        return GREEN
    if "Negative" in verdict:
        return RED
    if "Fair" in verdict:
        return YELLOW
    return FG


def _result_to_text(result: EvalResult) -> str:
    """Format an EvalResult as plain text for the output box."""
    lines = list(result.summary_lines)
    if result.warnings:
        lines.append("")
        for w in result.warnings:
            lines.append(f"[!] {w}")
    return "\n".join(lines)


def _player_phase2_line(p) -> str:
    """
    Return a compact Phase 2 annotation line for a player in the trade view.
    Format:  "  -> PA: 540->498adj  Injury: 4.2 [Moderate]  PT: Moderate (58)"
    """
    parts = []
    if p.side == "batting" and p.projected_pa:
        adj = f"->{p.adjusted_pa}adj" if p.adjusted_pa and p.adjusted_pa != p.projected_pa else ""
        parts.append(f"PA: {p.projected_pa}{adj}")
    elif p.side == "pitching" and p.projected_ip:
        adj = f"->{p.adjusted_ip:.0f}adj" if p.adjusted_ip and abs(p.adjusted_ip - p.projected_ip) > 0.5 else ""
        parts.append(f"IP: {p.projected_ip:.0f}{adj}")
    if p.injury_risk_score is not None:
        lbl = f" [{p.injury_risk_label}]" if p.injury_risk_label else ""
        stints = f" ({p.il_stints}IL)" if p.il_stints else ""
        parts.append(f"Risk: {p.injury_risk_score:.1f}{lbl}{stints}")
    if p.pt_confidence_tier:
        parts.append(f"PT: {p.pt_confidence_tier} ({p.pt_confidence:.0f})")
    return "    " + "  |  ".join(parts) if parts else ""


def _trade_result_to_text(trade: dict) -> str:
    """Format a trade evaluation result as plain text."""
    lines = ["You send:"]
    for p in trade["your_side"]:
        lines.append(f"  {p.name:26s} SGP: {p.total_sgp:+.2f}  Value: {p.unit_value:.1f} units")
        detail = _player_phase2_line(p)
        if detail:
            lines.append(detail)
    lines.append(
        f"  {'TOTAL':26s} SGP: {trade['your_total_sgp']:+.2f}  Value: {trade['your_unit_value']:.1f} units"
    )
    lines.append("")
    lines.append("You receive:")
    for p in trade["their_side"]:
        lines.append(f"  {p.name:26s} SGP: {p.total_sgp:+.2f}  Value: {p.unit_value:.1f} units")
        detail = _player_phase2_line(p)
        if detail:
            lines.append(detail)
    lines.append(
        f"  {'TOTAL':26s} SGP: {trade['their_total_sgp']:+.2f}  Value: {trade['their_unit_value']:.1f} units"
    )
    lines.append("")
    sign = "+" if trade["sgp_delta"] >= 0 else ""
    lines.append(f"Net SGP delta:   {sign}{trade['sgp_delta']:.2f} pts")
    sign = "+" if trade["unit_value_delta"] >= 0 else ""
    lines.append(f"Net unit delta:  {sign}{trade['unit_value_delta']:.1f} units")
    lines.append(f"Verdict:         {trade['verdict']}")

    # Standings context block
    ctx = trade.get("standings_context")
    if ctx is not None:
        try:
            from standings_context import format_standings_context
            ctx_lines = format_standings_context(ctx)
            lines.extend(ctx_lines)
        except Exception:
            pass

    if trade.get("projection_mode") == "ros":
        lines.append("")
        lines.append("  [Projection mode: ROS (Rest of Season)]")

    if trade["warnings"]:
        lines.append("")
        for w in trade["warnings"]:
            lines.append(f"[!] {w}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main application window
# ---------------------------------------------------------------------------

_CONFIG_PATH = Path.home() / ".move_evaluator_config.json"


class MoveEvaluatorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Trade Winds Move Evaluator")
        self.configure(bg=BG)
        self.resizable(True, True)
        self.geometry("900x920")
        self.minsize(720, 780)

        self._config: dict = self._load_config()

        self._build_header()
        self._build_tabs()
        self._build_status_bar()

        self._check_projections_on_start()

    def _load_config(self) -> dict:
        if _CONFIG_PATH.exists():
            try:
                with open(_CONFIG_PATH) as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _save_config(self):
        try:
            with open(_CONFIG_PATH, "w") as f:
                json.dump(self._config, f, indent=2)
        except Exception:
            pass

    # ── Header ──────────────────────────────────────────────────────────────

    def _build_header(self):
        hdr = tk.Frame(self, bg=BG_PANEL, pady=10)
        hdr.pack(fill=tk.X)
        tk.Label(
            hdr, text="Trade Winds  |  Move Evaluator",
            font=FONT_HEAD, bg=BG_PANEL, fg=ACCENT,
        ).pack(side=tk.LEFT, padx=16)
        tk.Label(
            hdr, text="AYRL 5x5 Roto Decision Support",
            font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM,
        ).pack(side=tk.LEFT, padx=4)

        # Global ROS mode toggle (right side of header)
        self._ros_mode_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            hdr,
            text="ROS Mode",
            variable=self._ros_mode_var,
            style="Header.TCheckbutton",
        ).pack(side=tk.RIGHT, padx=16)
        tk.Label(
            hdr, text="Projection mode:",
            font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM,
        ).pack(side=tk.RIGHT, padx=(0, 4))

    # ── Tabs ────────────────────────────────────────────────────────────────

    def _build_tabs(self):
        style = ttk.Style(self)
        style.theme_use("default")
        style.configure(
            "TNotebook",
            background=BG, borderwidth=0,
        )
        style.configure(
            "TNotebook.Tab",
            background=BG_PANEL, foreground=FG_DIM,
            font=FONT_BODY, padding=(14, 6),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", BG), ("active", BG)],
            foreground=[("selected", ACCENT), ("active", FG)],
        )

        nb = ttk.Notebook(self)
        nb.pack(fill=tk.BOTH, expand=True, padx=0, pady=0)

        self._tab_pickup = tk.Frame(nb, bg=BG)
        self._tab_trade  = tk.Frame(nb, bg=BG)
        self._tab_data   = tk.Frame(nb, bg=BG)
        self._tab_audit  = tk.Frame(nb, bg=BG)

        nb.add(self._tab_pickup, text="  Pickup / Drop  ")
        nb.add(self._tab_trade,  text="  Trade          ")
        nb.add(self._tab_data,   text="  Data Refresh   ")
        nb.add(self._tab_audit,  text="  Roster Audit   ")

        self._build_pickup_tab()
        self._build_trade_tab()
        self._build_data_tab()
        self._build_audit_tab()

    # ── Pickup / Drop tab ───────────────────────────────────────────────────

    def _build_pickup_tab(self):
        f = self._tab_pickup
        inputs = tk.Frame(f, bg=BG, padx=16, pady=12)
        inputs.pack(fill=tk.X)

        # Row 1: player in / player out
        row1 = tk.Frame(inputs, bg=BG)
        row1.pack(fill=tk.X, pady=(0, 6))

        tk.Label(row1, text="Player In (Add):", font=FONT_BODY, bg=BG, fg=FG, width=20, anchor="w").grid(row=0, column=0, sticky="w")
        self._entry_in = tk.Entry(row1, font=FONT_BODY, bg=BG_PANEL, fg=FG, insertbackground=FG, relief=tk.FLAT, width=28)
        self._entry_in.grid(row=0, column=1, padx=(0, 20), sticky="w")

        tk.Label(row1, text="Player Out (Drop):", font=FONT_BODY, bg=BG, fg=FG, width=20, anchor="w").grid(row=0, column=2, sticky="w")
        self._entry_out = tk.Entry(row1, font=FONT_BODY, bg=BG_PANEL, fg=FG, insertbackground=FG, relief=tk.FLAT, width=28)
        self._entry_out.grid(row=0, column=3, sticky="w")

        # Row 2: bid + evaluate button
        row2 = tk.Frame(inputs, bg=BG)
        row2.pack(fill=tk.X, pady=(0, 2))

        tk.Label(row2, text="Your bid (units):", font=FONT_BODY, bg=BG, fg=FG, width=20, anchor="w").grid(row=0, column=0, sticky="w")
        self._entry_bid = tk.Entry(row2, font=FONT_BODY, bg=BG_PANEL, fg=FG, insertbackground=FG, relief=tk.FLAT, width=8)
        self._entry_bid.grid(row=0, column=1, sticky="w", padx=(0, 20))

        tk.Label(row2, text="Season year:", font=FONT_BODY, bg=BG, fg=FG, width=14, anchor="w").grid(row=0, column=2, sticky="w")
        self._entry_year_pickup = tk.Entry(row2, font=FONT_BODY, bg=BG_PANEL, fg=FG, insertbackground=FG, relief=tk.FLAT, width=6)
        self._entry_year_pickup.insert(0, "2025")
        self._entry_year_pickup.grid(row=0, column=3, sticky="w", padx=(0, 20))

        self._btn_evaluate = tk.Button(
            row2, text="Evaluate",
            font=FONT_BODY, bg=ACCENT_DARK, fg="white",
            activebackground=ACCENT, activeforeground="white",
            relief=tk.FLAT, padx=18, pady=4,
            command=self._run_pickup_eval,
        )
        self._btn_evaluate.grid(row=0, column=4, padx=(10, 0))

        # Verdict banner
        self._verdict_var = tk.StringVar(value="")
        self._verdict_label = tk.Label(
            f, textvariable=self._verdict_var,
            font=("SF Pro Display", 13, "bold"),
            bg=BG, fg=FG, pady=4,
        )
        self._verdict_label.pack(fill=tk.X, padx=16)

        # Output box
        self._output_pickup = scrolledtext.ScrolledText(
            f, font=FONT_MONO, bg=BG_PANEL, fg=FG,
            insertbackground=FG, relief=tk.FLAT,
            wrap=tk.WORD, state=tk.DISABLED,
        )
        self._output_pickup.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 12))

        # Bind Enter key
        self._entry_in.bind("<Return>",  lambda e: self._run_pickup_eval())
        self._entry_out.bind("<Return>", lambda e: self._run_pickup_eval())
        self._entry_bid.bind("<Return>", lambda e: self._run_pickup_eval())

    def _run_pickup_eval(self):
        player_in  = self._entry_in.get().strip() or None
        player_out = self._entry_out.get().strip() or None
        bid_str    = self._entry_bid.get().strip()
        year_str   = self._entry_year_pickup.get().strip()

        if not player_in and not player_out:
            messagebox.showwarning("Input required", "Enter at least one player name.")
            return

        try:
            bid  = int(bid_str)  if bid_str  else None
            year = int(year_str) if year_str else 2025
        except ValueError:
            messagebox.showerror("Invalid input", "Bid and year must be integers.")
            return

        self._verdict_var.set("Evaluating...")
        self._verdict_label.config(fg=FG_DIM)
        self._set_output(self._output_pickup, "Running evaluation...")
        self._btn_evaluate.config(state=tk.DISABLED)

        use_ros = self._ros_mode_var.get()

        def worker():
            try:
                result = evaluate_move(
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
                self.after(0, lambda: self._btn_evaluate.config(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    def _on_pickup_done(self, text: str, verdict: str, color: str):
        self._verdict_var.set(verdict)
        self._verdict_label.config(fg=color)
        self._set_output(self._output_pickup, text)

    # ── Trade tab ───────────────────────────────────────────────────────────

    def _build_trade_tab(self):
        f = self._tab_trade
        inputs = tk.Frame(f, bg=BG, padx=16, pady=12)
        inputs.pack(fill=tk.X)

        tk.Label(
            inputs, text="Enter comma-separated player names for each side of the trade.",
            font=FONT_SMALL, bg=BG, fg=FG_DIM,
        ).pack(anchor="w", pady=(0, 8))

        row1 = tk.Frame(inputs, bg=BG)
        row1.pack(fill=tk.X, pady=(0, 6))
        tk.Label(row1, text="You SEND:", font=FONT_BODY, bg=BG, fg=FG, width=18, anchor="w").grid(row=0, column=0, sticky="w")
        self._entry_trade_out = tk.Entry(row1, font=FONT_BODY, bg=BG_PANEL, fg=FG, insertbackground=FG, relief=tk.FLAT, width=55)
        self._entry_trade_out.grid(row=0, column=1, sticky="ew")
        row1.columnconfigure(1, weight=1)

        row2 = tk.Frame(inputs, bg=BG)
        row2.pack(fill=tk.X, pady=(0, 6))
        tk.Label(row2, text="You RECEIVE:", font=FONT_BODY, bg=BG, fg=FG, width=18, anchor="w").grid(row=0, column=0, sticky="w")
        self._entry_trade_in = tk.Entry(row2, font=FONT_BODY, bg=BG_PANEL, fg=FG, insertbackground=FG, relief=tk.FLAT, width=55)
        self._entry_trade_in.grid(row=0, column=1, sticky="ew")
        row2.columnconfigure(1, weight=1)

        row3 = tk.Frame(inputs, bg=BG)
        row3.pack(fill=tk.X)
        tk.Label(row3, text="Season year:", font=FONT_BODY, bg=BG, fg=FG, width=18, anchor="w").grid(row=0, column=0, sticky="w")
        self._entry_year_trade = tk.Entry(row3, font=FONT_BODY, bg=BG_PANEL, fg=FG, insertbackground=FG, relief=tk.FLAT, width=6)
        self._entry_year_trade.insert(0, "2025")
        self._entry_year_trade.grid(row=0, column=1, sticky="w", padx=(0, 20))

        self._btn_trade = tk.Button(
            row3, text="Evaluate Trade",
            font=FONT_BODY, bg=ACCENT_DARK, fg="white",
            activebackground=ACCENT, activeforeground="white",
            relief=tk.FLAT, padx=18, pady=4,
            command=self._run_trade_eval,
        )
        self._btn_trade.grid(row=0, column=2, padx=(10, 0))

        # Trade verdict
        self._trade_verdict_var = tk.StringVar(value="")
        self._trade_verdict_label = tk.Label(
            f, textvariable=self._trade_verdict_var,
            font=("SF Pro Display", 13, "bold"),
            bg=BG, fg=FG, pady=4,
        )
        self._trade_verdict_label.pack(fill=tk.X, padx=16)

        self._output_trade = scrolledtext.ScrolledText(
            f, font=FONT_MONO, bg=BG_PANEL, fg=FG,
            insertbackground=FG, relief=tk.FLAT,
            wrap=tk.WORD, state=tk.DISABLED,
        )
        self._output_trade.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 12))

        self._entry_trade_out.bind("<Return>", lambda e: self._run_trade_eval())
        self._entry_trade_in.bind("<Return>",  lambda e: self._run_trade_eval())

    def _run_trade_eval(self):
        out_str  = self._entry_trade_out.get().strip()
        in_str   = self._entry_trade_in.get().strip()
        year_str = self._entry_year_trade.get().strip()

        if not out_str and not in_str:
            messagebox.showwarning("Input required", "Enter players for at least one side of the trade.")
            return

        try:
            year = int(year_str) if year_str else 2025
        except ValueError:
            messagebox.showerror("Invalid input", "Year must be an integer.")
            return

        your_out = [n.strip() for n in out_str.split(",") if n.strip()]
        their_in = [n.strip() for n in in_str.split(",")  if n.strip()]

        self._trade_verdict_var.set("Evaluating...")
        self._trade_verdict_label.config(fg=FG_DIM)
        self._set_output(self._output_trade, "Running trade evaluation...")
        self._btn_trade.config(state=tk.DISABLED)

        use_ros = self._ros_mode_var.get()

        def worker():
            try:
                result = evaluate_trade(your_out, their_in, year=year, use_ros=use_ros)
                text   = _trade_result_to_text(result)
                verdict = result["verdict"]
                color = GREEN if "Win" in verdict else (RED if "Loss" in verdict else YELLOW)
                self.after(0, lambda: self._on_trade_done(text, verdict, color))
            except Exception as exc:
                msg = f"Error: {exc}"
                self.after(0, lambda: self._on_trade_done(msg, "Error", RED))
            finally:
                self.after(0, lambda: self._btn_trade.config(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    def _on_trade_done(self, text: str, verdict: str, color: str):
        self._trade_verdict_var.set(verdict)
        self._trade_verdict_label.config(fg=color)
        self._set_output(self._output_trade, text)

    # ── Data Refresh tab ────────────────────────────────────────────────────

    def _build_data_tab(self):
        f = self._tab_data
        inputs = tk.Frame(f, bg=BG, padx=16, pady=12)
        inputs.pack(fill=tk.X)

        # Row: year + force + refresh button
        top = tk.Frame(inputs, bg=BG)
        top.pack(fill=tk.X, pady=(0, 8))

        tk.Label(top, text="Season year:", font=FONT_BODY, bg=BG, fg=FG, width=16, anchor="w").grid(row=0, column=0, sticky="w")
        self._entry_year_data = tk.Entry(top, font=FONT_BODY, bg=BG_PANEL, fg=FG, insertbackground=FG, relief=tk.FLAT, width=6)
        self._entry_year_data.insert(0, "2025")
        self._entry_year_data.grid(row=0, column=1, sticky="w", padx=(0, 20))

        self._force_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            top, text="Force re-download (ignore cache)",
            variable=self._force_var,
            font=FONT_SMALL, bg=BG, fg=FG_DIM,
            selectcolor=BG_PANEL, activebackground=BG, activeforeground=FG,
        ).grid(row=0, column=2, sticky="w", padx=(0, 20))

        self._btn_refresh = tk.Button(
            top, text="Refresh Stats Data",
            font=FONT_BODY, bg=ACCENT_DARK, fg="white",
            activebackground=ACCENT, activeforeground="white",
            relief=tk.FLAT, padx=14, pady=4,
            command=self._run_refresh,
        )
        self._btn_refresh.grid(row=0, column=3)

        # ── Fangraphs projection import section ──────────────────────────
        proj_frame = tk.LabelFrame(
            inputs, text="  Fangraphs Projection Files  ",
            font=FONT_SMALL, bg=BG, fg=FG_DIM,
            relief=tk.FLAT, bd=1,
        )
        proj_frame.pack(fill=tk.X, pady=(8, 0))

        # Import button + status
        btn_row = tk.Frame(proj_frame, bg=BG)
        btn_row.pack(fill=tk.X, padx=8, pady=(8, 4))

        self._btn_fg_import = tk.Button(
            btn_row,
            text="Import from Fangraphs  (Chrome must be open + logged in)",
            font=FONT_BODY, bg="#2e7d32", fg="white",
            activebackground="#388e3c", activeforeground="white",
            relief=tk.FLAT, padx=14, pady=4,
            command=self._run_fg_import,
        )
        self._btn_fg_import.pack(side=tk.LEFT)

        self._proj_status_var = tk.StringVar(value="")
        tk.Label(
            proj_frame, textvariable=self._proj_status_var,
            font=("SF Pro Text", 11, "bold"), bg=BG, fg=YELLOW,
            justify=tk.LEFT, pady=2, padx=8,
        ).pack(anchor="w")

        # Per-file progress grid (2 columns of 4)
        grid_frame = tk.Frame(proj_frame, bg=BG, padx=8, pady=4)
        grid_frame.pack(fill=tk.X)

        self._file_status_vars: dict[str, tk.StringVar] = {}
        self._file_status_labels: dict[str, tk.Label] = {}

        targets = describe_targets()
        for i, t in enumerate(targets):
            col = i % 2
            row = i // 2
            sv = tk.StringVar(value=self._file_icon(t["exists"]) + " " + t["filename"])
            lbl = tk.Label(
                grid_frame, textvariable=sv,
                font=FONT_SMALL, bg=BG,
                fg=GREEN if t["exists"] else FG_DIM,
                anchor="w", width=38,
            )
            lbl.grid(row=row, column=col, sticky="w", padx=(0, 12), pady=1)
            self._file_status_vars[t["filename"]]  = sv
            self._file_status_labels[t["filename"]] = lbl

        # ── ROS projection import section ─────────────────────────────────
        ros_frame = tk.LabelFrame(
            inputs, text="  Fangraphs ROS Projection Files  ",
            font=FONT_SMALL, bg=BG, fg=FG_DIM,
            relief=tk.FLAT, bd=1,
        )
        ros_frame.pack(fill=tk.X, pady=(8, 0))

        ros_btn_row = tk.Frame(ros_frame, bg=BG)
        ros_btn_row.pack(fill=tk.X, padx=8, pady=(8, 4))

        self._btn_ros_import = tk.Button(
            ros_btn_row,
            text="Import ROS from Fangraphs  (Chrome must be open + logged in)",
            font=FONT_BODY, bg="#1565c0", fg="white",
            activebackground="#1976d2", activeforeground="white",
            relief=tk.FLAT, padx=14, pady=4,
            command=self._run_ros_fg_import,
        )
        self._btn_ros_import.pack(side=tk.LEFT)

        self._ros_status_var = tk.StringVar(value="")
        tk.Label(
            ros_frame, textvariable=self._ros_status_var,
            font=("SF Pro Text", 11, "bold"), bg=BG, fg=YELLOW,
            justify=tk.LEFT, pady=2, padx=8,
        ).pack(anchor="w")

        ros_grid = tk.Frame(ros_frame, bg=BG, padx=8, pady=4)
        ros_grid.pack(fill=tk.X)

        self._ros_file_status_vars: dict[str, tk.StringVar] = {}
        self._ros_file_status_labels: dict[str, tk.Label] = {}

        ros_targets = describe_ros_targets()
        for i, t in enumerate(ros_targets):
            col = i % 2
            row_i = i // 2
            sv = tk.StringVar(value=self._file_icon(t["exists"]) + " " + t["filename"])
            lbl = tk.Label(
                ros_grid, textvariable=sv,
                font=FONT_SMALL, bg=BG,
                fg=GREEN if t["exists"] else FG_DIM,
                anchor="w", width=42,
            )
            lbl.grid(row=row_i, column=col, sticky="w", padx=(0, 12), pady=1)
            self._ros_file_status_vars[t["filename"]]   = sv
            self._ros_file_status_labels[t["filename"]] = lbl

        self._refresh_ros_proj_status()

        # ── CBS Transaction History (Phase 3 bid model training data) ─────────
        cbs_frame = tk.LabelFrame(
            inputs, text="  CBS Transaction History (Bid Model)  ",
            font=FONT_SMALL, bg=BG, fg=FG_DIM,
            relief=tk.FLAT, bd=1,
        )
        cbs_frame.pack(fill=tk.X, pady=(8, 0))

        cbs_btn_row = tk.Frame(cbs_frame, bg=BG)
        cbs_btn_row.pack(fill=tk.X, padx=8, pady=(8, 4))

        self._btn_cbs_fetch = tk.Button(
            cbs_btn_row,
            text="Fetch All History + Retrain Bid Model",
            font=FONT_BODY, bg="#6a1b9a", fg="white",
            activebackground="#7b1fa2", activeforeground="white",
            relief=tk.FLAT, padx=14, pady=4,
            command=self._run_cbs_history_fetch_all,
        )
        self._btn_cbs_fetch.pack(side=tk.LEFT)

        self._cbs_status_var = tk.StringVar(value=self._cbs_model_status())
        tk.Label(
            cbs_frame, textvariable=self._cbs_status_var,
            font=("SF Pro Text", 11, "bold"), bg=BG, fg=YELLOW,
            justify=tk.LEFT, pady=2, padx=8,
        ).pack(anchor="w")

        tk.Label(
            cbs_frame,
            text=(
                "Fetches Add transactions for 2021-2025 from ayrl.baseball.cbssports.com\n"
                "(skips years already on disk) and retrains the bid model on all history."
            ),
            font=FONT_SMALL, bg=BG, fg=FG_DIM,
            justify=tk.LEFT, padx=8, pady=(0, 6),
        ).pack(anchor="w")

        # ── CBS Roster Fetch (Phase 4A: opponent roster need) ─────────────────
        roster_frame = tk.LabelFrame(
            inputs, text="  CBS Rosters (Opponent Weakness Profiles)  ",
            font=FONT_SMALL, bg=BG, fg=FG_DIM,
            relief=tk.FLAT, bd=1,
        )
        roster_frame.pack(fill=tk.X, pady=(8, 0))

        roster_btn_row = tk.Frame(roster_frame, bg=BG)
        roster_btn_row.pack(fill=tk.X, padx=8, pady=(8, 4))

        self._btn_roster_fetch = tk.Button(
            roster_btn_row,
            text="Refresh Rosters + Build Team Profiles",
            font=FONT_BODY, bg="#00695c", fg="white",
            activebackground="#00796b", activeforeground="white",
            relief=tk.FLAT, padx=14, pady=4,
            command=self._run_roster_fetch,
        )
        self._btn_roster_fetch.pack(side=tk.LEFT)

        self._roster_status_var = tk.StringVar(value=self._roster_status())
        tk.Label(
            roster_frame, textvariable=self._roster_status_var,
            font=("SF Pro Text", 11, "bold"), bg=BG, fg=YELLOW,
            justify=tk.LEFT, pady=2, padx=8,
        ).pack(anchor="w")

        tk.Label(
            roster_frame,
            text=(
                "Scrapes active rosters from ayrl.baseball.cbssports.com\n"
                "and builds per-team SGP weakness profiles used in opponent analysis."
            ),
            font=FONT_SMALL, bg=BG, fg=FG_DIM,
            justify=tk.LEFT, padx=8, pady=(0, 6),
        ).pack(anchor="w")

        # Output log
        self._output_data = scrolledtext.ScrolledText(
            f, font=FONT_MONO, bg=BG_PANEL, fg=FG,
            insertbackground=FG, relief=tk.FLAT,
            wrap=tk.WORD, state=tk.DISABLED,
        )
        self._output_data.pack(fill=tk.BOTH, expand=True, padx=16, pady=(12, 12))

        self._refresh_proj_status()

    @staticmethod
    def _file_icon(exists: bool) -> str:
        return "OK" if exists else "--"

    def _refresh_proj_status(self):
        missing = list_missing_projections()
        if missing:
            self._proj_status_var.set(f"{len(missing)} file(s) missing")
        else:
            self._proj_status_var.set("All 8 projection files present.")

        # Refresh per-file labels
        targets = describe_targets()
        for t in targets:
            sv  = self._file_status_vars.get(t["filename"])
            lbl = self._file_status_labels.get(t["filename"])
            if sv and lbl:
                sv.set(self._file_icon(t["exists"]) + " " + t["filename"])
                lbl.config(fg=GREEN if t["exists"] else FG_DIM)

    def _set_file_status(self, filename: str, text: str, color: str):
        """Update a single full-season file's status label (called from worker thread via after())."""
        sv  = self._file_status_vars.get(filename)
        lbl = self._file_status_labels.get(filename)
        if sv:
            sv.set(text)
        if lbl:
            lbl.config(fg=color)

    def _set_ros_file_status(self, filename: str, text: str, color: str):
        """Update a single ROS file's status label (called from worker thread via after())."""
        sv  = self._ros_file_status_vars.get(filename)
        lbl = self._ros_file_status_labels.get(filename)
        if sv:
            sv.set(text)
        if lbl:
            lbl.config(fg=color)

    def _refresh_ros_proj_status(self):
        missing = list_missing_ros_projections()
        n_total = len(ROS_PROJECTION_TARGETS)
        if missing:
            self._ros_status_var.set(f"{len(missing)}/{n_total} ROS file(s) missing")
        else:
            self._ros_status_var.set(f"All {n_total} ROS projection files present.")

        targets = describe_ros_targets()
        for t in targets:
            sv  = self._ros_file_status_vars.get(t["filename"])
            lbl = self._ros_file_status_labels.get(t["filename"])
            if sv and lbl:
                sv.set(self._file_icon(t["exists"]) + " " + t["filename"])
                lbl.config(fg=GREEN if t["exists"] else FG_DIM)

    # ── Fangraphs import ────────────────────────────────────────────────────

    def _run_fg_import(self):
        """
        Triggered by the 'Import from Fangraphs' button.

        Reads the fg_uuid cookie from the saved config (or prompts the user
        once to paste it), then fetches all 8 projection files directly from
        the Fangraphs API using Python requests in a background thread.

        To get your fg_uuid: open Chrome on fangraphs.com, open DevTools (F12),
        Application > Cookies > fangraphs.com, copy the fg_uuid value.
        """
        # Read cached fg_uuid from config
        fg_uuid = self._config.get("fg_uuid", "")

        if not fg_uuid:
            fg_uuid = simpledialog.askstring(
                "Fangraphs Cookie",
                "Paste your fg_uuid cookie value from Chrome:\n\n"
                "(Chrome DevTools > Application > Cookies > fangraphs.com > fg_uuid)",
                parent=self,
            )
            if not fg_uuid:
                return
            fg_uuid = fg_uuid.strip()
            self._config["fg_uuid"] = fg_uuid
            self._save_config()

        self._btn_fg_import.config(state=tk.DISABLED)
        self._proj_status_var.set("Importing from Fangraphs...")

        for fg_type, stats, filename in PROJECTION_TARGETS:
            self._set_file_status(filename, ".. " + filename, YELLOW)

        self._set_output(self._output_data, "Connecting to Fangraphs API...\n")

        cookies = {"fg_uuid": fg_uuid, "fg_is_member": "true"}

        def worker():
            try:
                import requests
                from fangraphs_importer import (
                    build_api_url, json_to_csv, save_csv_text,
                    ImportResult, PROJ_DIR, PROJECTION_TARGETS as TARGETS,
                )

                session = requests.Session()
                session.cookies.update(cookies)
                session.headers.update({
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/122.0.0.0 Safari/537.36"
                    ),
                    "Referer": "https://www.fangraphs.com/",
                    "Accept":  "application/json",
                })

                import time as _time
                results = []
                for fg_type, stats, filename in TARGETS:
                    dest = PROJ_DIR / filename
                    url  = build_api_url(fg_type, stats)
                    try:
                        resp = session.get(url, timeout=30)
                        resp.raise_for_status()
                        data = resp.json()
                        if not isinstance(data, list) or not data:
                            raise ValueError("Unexpected response format")
                        if isinstance(data[0], dict):
                            csv_text = json_to_csv(data)
                        else:
                            csv_text = resp.text
                        n_rows = save_csv_text(csv_text, dest)
                        r = ImportResult(filename, fg_type, stats, True, n_rows, "", dest)
                    except Exception as exc:
                        r = ImportResult(filename, fg_type, stats, False, 0, str(exc), dest)

                    results.append(r)
                    _r = r
                    self.after(0, lambda res=_r: self._on_fg_file_done(res))
                    _time.sleep(0.3)

                self.after(0, lambda: self._on_fg_import_complete(results))

            except Exception as e:
                err = str(e)
                self.after(0, lambda: self._set_output(self._output_data, f"Import error: {err}"))
                self.after(0, lambda: self._btn_fg_import.config(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    def _on_fg_file_done(self, result: ImportResult):
        """
        Called by Claude after each file is imported.
        Updates the per-file status label and appends to the log.
        """
        if result.success:
            self._set_file_status(result.filename, "OK " + result.filename, GREEN)
            self._append_output(self._output_data, f"[OK] {result.filename} ({result.rows} players)\n")
        else:
            self._set_file_status(result.filename, "!! " + result.filename, RED)
            self._append_output(self._output_data, f"[!!] {result.filename} FAILED: {result.error}\n")

    def _on_fg_import_complete(self, results: list[ImportResult]):
        """Called when all full-season files have been attempted."""
        summary = format_results_summary(results)
        self._append_output(self._output_data, "\n" + summary)
        self._btn_fg_import.config(state=tk.NORMAL)
        self._refresh_proj_status()
        # Invalidate rate-baseline cache so next evaluation uses fresh projections
        try:
            from sgp_engine import invalidate_rate_baseline_cache
            invalidate_rate_baseline_cache()
        except Exception:
            pass

    # ── ROS Fangraphs import ─────────────────────────────────────────────────

    def _run_ros_fg_import(self):
        """
        Triggered by the 'Import ROS from Fangraphs' button.

        Mirrors _run_fg_import() but fetches the 6 ROS projection files
        (steamerr, zipsdc, fangraphsdc) instead of the 8 full-season files.
        """
        fg_uuid = self._config.get("fg_uuid", "")

        if not fg_uuid:
            fg_uuid = simpledialog.askstring(
                "Fangraphs Cookie",
                "Paste your fg_uuid cookie value from Chrome:\n\n"
                "(Chrome DevTools > Application > Cookies > fangraphs.com > fg_uuid)",
                parent=self,
            )
            if not fg_uuid:
                return
            fg_uuid = fg_uuid.strip()
            self._config["fg_uuid"] = fg_uuid
            self._save_config()

        self._btn_ros_import.config(state=tk.DISABLED)
        self._ros_status_var.set("Importing ROS from Fangraphs...")

        for fg_type, stats, filename in ROS_PROJECTION_TARGETS:
            self._set_ros_file_status(filename, ".. " + filename, YELLOW)

        self._set_output(self._output_data, "Connecting to Fangraphs API (ROS projections)...\n")

        cookies = {"fg_uuid": fg_uuid, "fg_is_member": "true"}

        def worker():
            try:
                import requests
                from fangraphs_importer import (
                    build_api_url, json_to_csv, save_csv_text,
                    ImportResult, PROJ_DIR,
                    ROS_PROJECTION_TARGETS as ROS_TARGETS,
                )

                session = requests.Session()
                session.cookies.update(cookies)
                session.headers.update({
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/122.0.0.0 Safari/537.36"
                    ),
                    "Referer": "https://www.fangraphs.com/",
                    "Accept":  "application/json",
                })

                import time as _time
                results = []
                for fg_type, stats, filename in ROS_TARGETS:
                    dest = PROJ_DIR / filename
                    url  = build_api_url(fg_type, stats)
                    try:
                        resp = session.get(url, timeout=30)
                        resp.raise_for_status()
                        data = resp.json()
                        if not isinstance(data, list) or not data:
                            raise ValueError("Unexpected response format")
                        if isinstance(data[0], dict):
                            csv_text = json_to_csv(data)
                        else:
                            csv_text = resp.text
                        n_rows = save_csv_text(csv_text, dest)
                        r = ImportResult(filename, fg_type, stats, True, n_rows, "", dest)
                    except Exception as exc:
                        r = ImportResult(filename, fg_type, stats, False, 0, str(exc), dest)

                    results.append(r)
                    _r = r
                    self.after(0, lambda res=_r: self._on_ros_fg_file_done(res))
                    _time.sleep(0.3)

                self.after(0, lambda: self._on_ros_fg_import_complete(results))

            except Exception as e:
                err = str(e)
                self.after(0, lambda: self._set_output(self._output_data, f"ROS import error: {err}"))
                self.after(0, lambda: self._btn_ros_import.config(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    def _on_ros_fg_file_done(self, result: ImportResult):
        """Called after each ROS file is imported; updates the per-file status label."""
        if result.success:
            self._set_ros_file_status(result.filename, "OK " + result.filename, GREEN)
            self._append_output(self._output_data, f"[OK] {result.filename} ({result.rows} players)\n")
        else:
            self._set_ros_file_status(result.filename, "!! " + result.filename, RED)
            self._append_output(self._output_data, f"[!!] {result.filename} FAILED: {result.error}\n")

    def _on_ros_fg_import_complete(self, results: list[ImportResult]):
        """Called when all ROS files have been attempted."""
        summary = format_results_summary(results)
        self._append_output(self._output_data, "\n" + summary)
        self._btn_ros_import.config(state=tk.NORMAL)
        self._refresh_ros_proj_status()
        # Invalidate rate-baseline cache so next evaluation uses fresh projections
        try:
            from sgp_engine import invalidate_rate_baseline_cache
            invalidate_rate_baseline_cache()
        except Exception:
            pass

    # ── CBS Transaction History fetch + bid model retrain ───────────────────

    @staticmethod
    def _cbs_model_status() -> str:
        """Return a one-line status string for the bid model pickle."""
        try:
            from bid_model import MODEL_PATH
            if MODEL_PATH.exists():
                import os, time as _time
                mtime = MODEL_PATH.stat().st_mtime
                age   = _time.time() - mtime
                days  = int(age // 86400)
                return f"Bid model: present (updated {days}d ago)"
            return "Bid model: not trained yet"
        except Exception:
            return "Bid model: status unknown"

    def _run_cbs_history_fetch_all(self):
        """
        Fetch CBS transaction history for all years 2021-2025, skipping years
        where data already exists on disk. Then retrain the bid model on the
        full dataset.
        """
        from bid_history import HISTORY_DIR

        all_years = [2021, 2022, 2023, 2024, 2025]
        missing = [y for y in all_years if not (HISTORY_DIR / f"transactions_{y}.json").exists()]

        # Read CBS credentials
        ayrl_config_path = Path.home() / ".ayrl_tool_config.json"
        cbs_user = ""
        cbs_pass = ""
        if ayrl_config_path.exists():
            try:
                with open(ayrl_config_path) as f:
                    cfg = json.load(f)
                cbs_user = cfg.get("username", "")
                cbs_pass = cfg.get("password", "")
            except Exception:
                pass

        # Only prompt for credentials if we actually need to fetch
        if missing:
            if not cbs_user:
                cbs_user = simpledialog.askstring(
                    "CBS Sports Login", "CBS Sports username (email):", parent=self,
                )
                if not cbs_user:
                    return
            if not cbs_pass:
                cbs_pass = simpledialog.askstring(
                    "CBS Sports Login", "CBS Sports password:", show="*", parent=self,
                )
                if not cbs_pass:
                    return

        self._btn_cbs_fetch.config(state=tk.DISABLED)

        if not missing:
            self._set_output(
                self._output_data,
                "All transaction files (2021-2025) already on disk.\n"
                "Retraining bid model from all available history...\n",
            )
        else:
            self._cbs_status_var.set(f"Fetching {len(missing)} years...")
            self._set_output(
                self._output_data,
                f"Fetching CBS transaction history for years: {missing}\n"
                f"(Skipping years with existing data on disk)\n\n",
            )

        def worker():
            try:
                total_txns = 0

                # Fetch any missing years
                if missing:
                    import sys as _sys
                    ayrl_tool_dir = str(Path(__file__).parent.parent / "ayrl_tool")
                    if ayrl_tool_dir not in _sys.path:
                        _sys.path.insert(0, ayrl_tool_dir)
                    from scraper import login as cbs_login, fetch_transactions, parse_transactions
                    from bid_history import save_transactions

                    session = cbs_login(cbs_user, cbs_pass)
                    self.after(0, lambda: self._append_output(
                        self._output_data, "Logged in to CBS Sports.\n\n",
                    ))

                    for year in missing:
                        self.after(0, lambda y=year: self._cbs_status_var.set(
                            f"Fetching {y}...",
                        ))
                        self.after(0, lambda y=year: self._append_output(
                            self._output_data, f"Fetching {y}... ",
                        ))

                        try:
                            html = fetch_transactions(session, year=year)
                            txns = parse_transactions(html)
                            if txns:
                                save_transactions(txns, year)
                                total_txns += len(txns)
                                self.after(0, lambda n=len(txns): self._append_output(
                                    self._output_data, f"{n} transactions saved.\n",
                                ))
                            else:
                                self.after(0, lambda: self._append_output(
                                    self._output_data, "no transactions found.\n",
                                ))
                        except Exception as e:
                            self.after(0, lambda err=str(e): self._append_output(
                                self._output_data, f"error: {err}\n",
                            ))

                    msg = f"\nDone. {total_txns} total transactions across {len(missing)} years.\n"
                    self.after(0, lambda: self._append_output(self._output_data, msg))

                # Retrain bid model on all available history
                self.after(0, lambda: self._cbs_status_var.set("Retraining bid model..."))
                self.after(0, lambda: self._append_output(
                    self._output_data, "Retraining bid model from all available history...\n",
                ))

                from bid_history import build_bid_training_frame
                from bid_model import BidModel, invalidate_bid_model_cache

                df = build_bid_training_frame()
                if df.empty or len(df) < 30:
                    msg = (
                        f"Only {len(df)} bid rows (need 30+). "
                        "Using heuristic fallback until more history is available.\n"
                    )
                    self.after(0, lambda: self._append_output(self._output_data, msg))
                    self.after(0, lambda: self._cbs_status_var.set(
                        "Bid model: insufficient data (<30 rows).",
                    ))
                else:
                    BidModel.train_and_save(df)
                    invalidate_bid_model_cache()
                    n = len(df)
                    years_seen = sorted(df["year"].dropna().astype(int).unique().tolist())
                    msg = (
                        f"Bid model retrained on {n} rows "
                        f"({', '.join(str(y) for y in years_seen)}).\n"
                    )
                    self.after(0, lambda: self._append_output(self._output_data, msg))
                    self.after(0, lambda: self._cbs_status_var.set(self._cbs_model_status()))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._append_output(
                    self._output_data, f"CBS fetch error: {err}\n",
                ))
                self.after(0, lambda: self._cbs_status_var.set("CBS fetch failed."))
            finally:
                self.after(0, lambda: self._btn_cbs_fetch.config(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    # ── Roster fetch (Phase 4A) ──────────────────────────────────────────────

    @staticmethod
    def _roster_status() -> str:
        """
        Return a one-line status string for the most recently fetched rosters.

        Scans data/rosters/ for all rosters_{year}.json files and reports on
        the newest one, regardless of the year currently typed in the year field.
        This avoids the bug where fetching 2025 data in 2026 would show
        'not fetched yet' because datetime.now().year returns 2026.
        """
        try:
            from roster import ROSTER_DIR
            import time as _time
            import re as _re
            roster_files = sorted(ROSTER_DIR.glob("rosters_*.json"), reverse=True)
            if not roster_files:
                return "Rosters: not fetched yet"
            newest = roster_files[0]
            # Extract year from filename
            m = _re.search(r"rosters_(\d{4})\.json", newest.name)
            year_tag = m.group(1) if m else "?"
            age_days = int((_time.time() - newest.stat().st_mtime) // 86400)
            profile_path = ROSTER_DIR / f"profiles_{year_tag}.json"
            profile_note = " + profiles" if profile_path.exists() else " (profiles not built)"
            return f"Rosters {year_tag}: fetched {age_days}d ago{profile_note}"
        except Exception:
            return "Rosters: status unknown"

    def _run_roster_fetch(self):
        """
        Fetch live rosters from CBS Sports for all AYRL teams, save them,
        then build and cache team SGP profiles for the opponent-need feature.

        Reads CBS credentials from ~/.ayrl_tool_config.json (same source as
        the CBS history fetch). Prompts once if credentials are missing.
        """
        year_str = self._entry_year_data.get().strip()
        try:
            year = int(year_str) if year_str else 2025
        except ValueError:
            messagebox.showerror("Invalid input", "Year must be an integer.")
            return

        ayrl_config_path = Path.home() / ".ayrl_tool_config.json"
        cbs_user = ""
        cbs_pass = ""
        if ayrl_config_path.exists():
            try:
                with open(ayrl_config_path) as f:
                    cfg = json.load(f)
                cbs_user = cfg.get("username", "")
                cbs_pass = cfg.get("password", "")
            except Exception:
                pass

        if not cbs_user:
            cbs_user = simpledialog.askstring(
                "CBS Sports Login", "CBS Sports username (email):", parent=self,
            )
            if not cbs_user:
                return
        if not cbs_pass:
            cbs_pass = simpledialog.askstring(
                "CBS Sports Login", "CBS Sports password:", show="*", parent=self,
            )
            if not cbs_pass:
                return

        self._btn_roster_fetch.config(state=tk.DISABLED)
        self._roster_status_var.set("Fetching rosters...")
        self._set_output(self._output_data, f"Logging into CBS Sports (year {year})...\n")

        def worker():
            try:
                import sys as _sys
                ayrl_tool_dir = str(Path(__file__).parent.parent / "ayrl_tool")
                if ayrl_tool_dir not in _sys.path:
                    _sys.path.insert(0, ayrl_tool_dir)
                from scraper import login as cbs_login

                session = cbs_login(cbs_user, cbs_pass)
                self.after(0, lambda: self._append_output(
                    self._output_data, "Logged in. Fetching team rosters...\n"
                ))

                from roster import fetch_all_rosters, save_rosters
                rosters = fetch_all_rosters(session, year)

                if not rosters:
                    self.after(0, lambda: self._on_roster_fetch_error(
                        "No roster data returned. CBS page format may have changed."
                    ))
                    return

                out_path = save_rosters(rosters, year)
                n_teams   = len(rosters)
                n_players = sum(len(p) for p in rosters.values())
                msg = (
                    f"Saved {n_teams} team rosters ({n_players} players total) "
                    f"to {out_path.name}\n"
                    f"Building team SGP profiles...\n"
                )
                self.after(0, lambda: self._append_output(self._output_data, msg))

                # Build and save team profiles
                from standings_context import load_current_standings
                standings = load_current_standings(year)
                from team_profile import build_all_profiles, save_profiles
                profiles = build_all_profiles(year, rosters, standings)
                profiles_path = save_profiles(profiles, year)

                # Invalidate the in-process cache so evaluator picks up fresh data
                try:
                    from evaluator import invalidate_roster_profile_cache
                    invalidate_roster_profile_cache()
                except Exception:
                    pass

                n_with_proj = sum(
                    p.n_players for p in profiles.values()
                )
                done_msg = (
                    f"Team profiles built for {len(profiles)} teams "
                    f"({n_with_proj} players with projections).\n"
                    f"Profiles saved to {profiles_path.name}\n"
                )
                self.after(0, lambda: self._append_output(self._output_data, done_msg))
                self.after(0, lambda: self._roster_status_var.set(self._roster_status()))
                self.after(0, lambda: self._btn_roster_fetch.config(state=tk.NORMAL))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_roster_fetch_error(err))

        threading.Thread(target=worker, daemon=True).start()

    def _on_roster_fetch_error(self, error: str):
        self._append_output(self._output_data, f"Roster fetch error: {error}\n")
        self._roster_status_var.set("Roster fetch failed.")
        self._btn_roster_fetch.config(state=tk.NORMAL)

    # ── Stats data refresh (pybaseball / MLB API / NFBC) ────────────────────

    def _run_refresh(self):
        year_str = self._entry_year_data.get().strip()
        try:
            year = int(year_str) if year_str else 2025
        except ValueError:
            messagebox.showerror("Invalid input", "Year must be an integer.")
            return

        force = self._force_var.get()
        self._btn_refresh.config(state=tk.DISABLED)
        self._set_output(self._output_data, "Starting stats data refresh...\n")

        def worker():
            import io
            import contextlib

            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    status = refresh_all(year=year, force=force)
                log = buf.getvalue()
                lines = [log, "\n--- Summary ---"]
                for src, result in status.items():
                    icon = "OK" if result.startswith("ok") else ("!!" if "MISSING" in result else "XX")
                    lines.append(f"  [{icon}] {src}: {result}")
                self.after(0, lambda: self._set_output(self._output_data, "\n".join(lines)))
                self.after(0, self._refresh_proj_status)
            except Exception as exc:
                self.after(0, lambda: self._set_output(self._output_data, f"Refresh error: {exc}"))
            finally:
                self.after(0, lambda: self._btn_refresh.config(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    # ── Status bar ──────────────────────────────────────────────────────────

    def _build_status_bar(self):
        bar = tk.Frame(self, bg=BG_PANEL, pady=4)
        bar.pack(fill=tk.X, side=tk.BOTTOM)
        self._status_var = tk.StringVar(value="Ready")
        tk.Label(
            bar, textvariable=self._status_var,
            font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM,
        ).pack(side=tk.LEFT, padx=12)

    # ── Roster Audit tab ────────────────────────────────────────────────────

    def _build_audit_tab(self):
        f = self._tab_audit

        # Dark-theme Treeview style (scoped to "Audit.Treeview" so it
        # doesn't bleed into other ttk widgets in the app).
        style = ttk.Style(self)
        style.configure(
            "Audit.Treeview",
            background=BG_PANEL, foreground=FG,
            fieldbackground=BG_PANEL, rowheight=22,
            font=FONT_SMALL, borderwidth=0,
        )
        style.configure(
            "Audit.Treeview.Heading",
            background=BG, foreground=FG_DIM,
            font=("SF Pro Text", 10, "bold"),
            borderwidth=0, relief="flat",
        )
        style.map(
            "Audit.Treeview",
            background=[("selected", ACCENT_DARK)],
            foreground=[("selected", "white")],
        )

        # ── Top control row ────────────────────────────────────────────────
        top = tk.Frame(f, bg=BG, padx=16, pady=10)
        top.pack(fill=tk.X)

        tk.Label(top, text="Season year:", font=FONT_BODY, bg=BG, fg=FG, anchor="w").pack(side=tk.LEFT)
        self._entry_year_audit = tk.Entry(
            top, font=FONT_BODY, bg=BG_PANEL, fg=FG,
            insertbackground=FG, relief=tk.FLAT, width=6,
        )
        self._entry_year_audit.insert(0, "2026")
        self._entry_year_audit.pack(side=tk.LEFT, padx=(6, 20))

        self._btn_load_audit = tk.Button(
            top, text="Load Audit",
            font=FONT_BODY, bg=ACCENT_DARK, fg="white",
            activebackground=ACCENT, activeforeground="white",
            relief=tk.FLAT, padx=14, pady=4,
            command=self._run_audit_load,
        )
        self._btn_load_audit.pack(side=tk.LEFT)

        self._audit_status_var = tk.StringVar(value="Click 'Load Audit' to display roster data.")
        tk.Label(
            top, textvariable=self._audit_status_var,
            font=FONT_SMALL, bg=BG, fg=FG_DIM, anchor="w",
        ).pack(side=tk.LEFT, padx=(16, 0))

        # ── Two-pane body ──────────────────────────────────────────────────
        body = tk.Frame(f, bg=BG)
        body.pack(fill=tk.BOTH, expand=True)

        # Left pane: category standings (fixed width)
        left = tk.Frame(body, bg=BG, width=270)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(12, 6), pady=(4, 8))
        left.pack_propagate(False)

        tk.Label(
            left, text="STANDINGS  (Trade Winds)",
            font=("SF Pro Text", 11, "bold"), bg=BG, fg=ACCENT, anchor="w",
        ).pack(anchor="w", pady=(0, 4))

        cols_cat = ("cat", "rank", "sgp", "status")
        self._audit_cat_tree = ttk.Treeview(
            left, columns=cols_cat, show="headings",
            height=12, selectmode="none", style="Audit.Treeview",
        )
        self._audit_cat_tree.heading("cat",    text="Cat",    anchor="w")
        self._audit_cat_tree.heading("rank",   text="Rank",   anchor="center")
        self._audit_cat_tree.heading("sgp",    text="SGP",    anchor="center")
        self._audit_cat_tree.heading("status", text="Status", anchor="center")
        self._audit_cat_tree.column("cat",    width=48,  anchor="w",      stretch=False)
        self._audit_cat_tree.column("rank",   width=65,  anchor="center", stretch=False)
        self._audit_cat_tree.column("sgp",    width=62,  anchor="center", stretch=False)
        self._audit_cat_tree.column("status", width=75,  anchor="center", stretch=True)
        self._audit_cat_tree.tag_configure("weak",   foreground=RED)
        self._audit_cat_tree.tag_configure("strong", foreground=GREEN)
        self._audit_cat_tree.tag_configure("dim",    foreground=FG_DIM)
        self._audit_cat_tree.pack(fill=tk.Y, expand=True)

        # Right pane: hitters + pitchers (expands)
        right = tk.Frame(body, bg=BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 12), pady=(4, 8))

        tk.Label(
            right, text="HITTERS",
            font=("SF Pro Text", 11, "bold"), bg=BG, fg=ACCENT, anchor="w",
        ).pack(anchor="w", pady=(0, 4))

        bat_cols = ("name", "pos", "status", "pa", "hr", "rbi", "r", "sb", "avg")
        self._audit_bat_tree = ttk.Treeview(
            right, columns=bat_cols, show="headings",
            height=8, selectmode="none", style="Audit.Treeview",
        )
        bat_hdrs = [
            ("name",   "Player", 190, "w"),
            ("pos",    "Pos",     38, "center"),
            ("status", "",        46, "center"),
            ("pa",     "PA",      44, "center"),
            ("hr",     "HR",      38, "center"),
            ("rbi",    "RBI",     40, "center"),
            ("r",      "R",       38, "center"),
            ("sb",     "SB",      38, "center"),
            ("avg",    "AVG",     52, "center"),
        ]
        for c, h, w, anc in bat_hdrs:
            self._audit_bat_tree.heading(c, text=h, anchor="w" if c == "name" else "center")
            self._audit_bat_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._audit_bat_tree.tag_configure("il", foreground=YELLOW)
        self._audit_bat_tree.pack(fill=tk.X, pady=(0, 10))

        tk.Label(
            right, text="PITCHERS",
            font=("SF Pro Text", 11, "bold"), bg=BG, fg=ACCENT, anchor="w",
        ).pack(anchor="w", pady=(0, 4))

        pit_cols = ("name", "pos", "status", "ip", "era", "whip", "w", "k", "sv")
        self._audit_pit_tree = ttk.Treeview(
            right, columns=pit_cols, show="headings",
            height=7, selectmode="none", style="Audit.Treeview",
        )
        pit_hdrs = [
            ("name",   "Player", 190, "w"),
            ("pos",    "Pos",     38, "center"),
            ("status", "",        46, "center"),
            ("ip",     "IP",      44, "center"),
            ("era",    "ERA",     50, "center"),
            ("whip",   "WHIP",    52, "center"),
            ("w",      "W",       36, "center"),
            ("k",      "K",       38, "center"),
            ("sv",     "SV",      38, "center"),
        ]
        for c, h, w, anc in pit_hdrs:
            self._audit_pit_tree.heading(c, text=h, anchor="w" if c == "name" else "center")
            self._audit_pit_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._audit_pit_tree.tag_configure("il", foreground=YELLOW)
        self._audit_pit_tree.pack(fill=tk.X)

        # Status log (compact)
        self._output_audit = scrolledtext.ScrolledText(
            f, font=FONT_MONO, bg=BG_PANEL, fg=FG,
            insertbackground=FG, relief=tk.FLAT,
            wrap=tk.WORD, state=tk.DISABLED, height=4,
        )
        self._output_audit.pack(fill=tk.X, padx=16, pady=(8, 12))

    def _run_audit_load(self):
        """Load cached roster + profile data and populate the audit tables."""
        try:
            year = int(self._entry_year_audit.get().strip())
        except ValueError:
            self._audit_status_var.set("Invalid year.")
            return

        self._btn_load_audit.config(state=tk.DISABLED)
        self._audit_status_var.set(f"Loading {year} data...")
        self._set_output(self._output_audit, "")

        def worker():
            try:
                from roster import load_rosters
                from team_profile import load_profiles
                from projections import get_player_projection
                from standings_context import MY_TEAM as _MY_TEAM

                rosters  = load_rosters(year)
                profiles = load_profiles(year)

                if not rosters:
                    self.after(0, lambda: self._on_audit_load_error(
                        f"No roster data for {year}. "
                        "Use the Data Refresh tab to fetch rosters from CBS."
                    ))
                    return

                # Locate my team's roster (case-insensitive)
                my_roster = None
                for team_name, players in rosters.items():
                    if team_name.lower().strip() == _MY_TEAM.lower().strip():
                        my_roster = players
                        break

                if my_roster is None:
                    self.after(0, lambda: self._on_audit_load_error(
                        f"'{_MY_TEAM}' not found in {year} roster data. "
                        f"Teams found: {', '.join(rosters.keys())}"
                    ))
                    return

                # Locate my team's profile (optional)
                my_profile = None
                if profiles:
                    for team_name, profile in profiles.items():
                        if team_name.lower().strip() == _MY_TEAM.lower().strip():
                            my_profile = profile
                            break

                # Attach projections to each rostered player
                enriched = []
                for p in my_roster:
                    name = p.get("player_name", "")
                    try:
                        proj = get_player_projection(name) or {}
                    except Exception:
                        proj = {}
                    enriched.append({**p, "proj": proj})

                n_il  = sum(1 for p in my_roster if p.get("on_il"))
                n_proj = sum(1 for p in enriched if p["proj"])
                msg   = (
                    f"Loaded {year} roster: {len(my_roster)} players "
                    f"({n_il} on IL, {n_proj} with projections)."
                )
                if my_profile is None:
                    msg += "  No category profile found; use Data Refresh to rebuild."

                self.after(0, lambda: self._on_audit_load_done(year, enriched, my_profile, msg))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_audit_load_error(f"Error: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_audit_load_error(self, msg: str):
        self._btn_load_audit.config(state=tk.NORMAL)
        self._audit_status_var.set(msg)
        self._set_output(self._output_audit, f"[!!] {msg}\n")

    def _on_audit_load_done(
        self,
        year:     int,
        enriched: list,
        profile,
        msg:      str,
    ):
        """Populate the audit display. Must be called on the main thread."""
        self._btn_load_audit.config(state=tk.NORMAL)
        self._audit_status_var.set(msg)
        self._set_output(self._output_audit, msg + "\n")
        self._populate_audit_categories(profile)
        self._populate_audit_roster(enriched)

    def _populate_audit_categories(self, profile):
        """Fill the category standings treeview from a TeamProfile (or empty it)."""
        tree = self._audit_cat_tree
        for row in tree.get_children():
            tree.delete(row)

        _CAT_LABEL = {
            "avg": "AVG", "hr": "HR", "rbi": "RBI", "r": "R", "sb": "SB",
            "era": "ERA", "whip": "WHIP", "w": "W", "k": "K", "sv": "SV",
        }

        if profile is None:
            tree.insert("", "end", values=("—", "—", "—", "no profile data"), tags=("dim",))
            return

        from sgp_engine import BATTING_CATS, PITCHING_CATS
        for cat in BATTING_CATS + PITCHING_CATS:
            cs = profile.categories.get(cat)
            if cs is None:
                rank_str = "—"
                sgp_str  = "—"
                status   = ""
                tag      = ()
            else:
                rank_str = f"{cs.rank}/{cs.n_teams}" if cs.rank > 0 else "—"
                sgp_str  = f"{cs.sgp_total:+.1f}"
                if cs.is_weak:
                    status = "WEAK"
                    tag    = ("weak",)
                elif cs.is_strong:
                    status = "STRONG"
                    tag    = ("strong",)
                else:
                    status = ""
                    tag    = ()
            label = _CAT_LABEL.get(cat, cat.upper())
            tree.insert("", "end", values=(label, rank_str, sgp_str, status), tags=tag)

    def _populate_audit_roster(self, enriched: list):
        """Fill the hitter and pitcher treeviews from enriched player dicts."""
        for row in self._audit_bat_tree.get_children():
            self._audit_bat_tree.delete(row)
        for row in self._audit_pit_tree.get_children():
            self._audit_pit_tree.delete(row)

        # Sort: active players first (alphabetical within), then IL
        players = sorted(
            enriched,
            key=lambda p: (p.get("on_il", False), p.get("player_name", "").lower()),
        )

        for p in players:
            name   = p.get("player_name", "?")
            pos    = p.get("position", "")
            on_il  = p.get("on_il", False)
            proj   = p.get("proj") or {}
            status = "IL" if on_il else ""
            tag    = ("il",) if on_il else ()

            has_batting  = any(k in proj for k in ("hr", "rbi", "r", "sb", "avg", "pa"))
            has_pitching = any(k in proj for k in ("era", "whip", "w", "k", "sv", "ip"))
            is_pitcher   = has_pitching and not has_batting

            if is_pitcher:
                ip   = proj.get("ip")
                era  = proj.get("era")
                whip = proj.get("whip")
                w    = proj.get("w")
                k    = proj.get("k")
                sv   = proj.get("sv")
                vals = (
                    name, pos, status,
                    f"{ip:.0f}"   if ip   is not None else "—",
                    f"{era:.2f}"  if era  is not None else "—",
                    f"{whip:.2f}" if whip is not None else "—",
                    f"{w:.0f}"    if w    is not None else "—",
                    f"{k:.0f}"    if k    is not None else "—",
                    f"{sv:.0f}"   if sv   is not None else "—",
                )
                self._audit_pit_tree.insert("", "end", values=vals, tags=tag)
            else:
                pa  = proj.get("pa")
                hr  = proj.get("hr")
                rbi = proj.get("rbi")
                r   = proj.get("r")
                sb  = proj.get("sb")
                avg = proj.get("avg")
                vals = (
                    name, pos, status,
                    f"{pa:.0f}"  if pa  is not None else "—",
                    f"{hr:.0f}"  if hr  is not None else "—",
                    f"{rbi:.0f}" if rbi is not None else "—",
                    f"{r:.0f}"   if r   is not None else "—",
                    f"{sb:.0f}"  if sb  is not None else "—",
                    f"{avg:.3f}" if avg is not None else "—",
                )
                self._audit_bat_tree.insert("", "end", values=vals, tags=tag)

    # ── Utilities ───────────────────────────────────────────────────────────

    def _set_output(self, widget: scrolledtext.ScrolledText, text: str):
        widget.config(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert(tk.END, text)
        widget.config(state=tk.DISABLED)

    def _append_output(self, widget: scrolledtext.ScrolledText, text: str):
        widget.config(state=tk.NORMAL)
        widget.insert(tk.END, text)
        widget.see(tk.END)
        widget.config(state=tk.DISABLED)

    def _check_projections_on_start(self):
        missing     = list_missing_projections()
        missing_ros = list_missing_ros_projections()
        parts = []
        if missing:
            parts.append(f"{len(missing)} full-season file(s) missing")
        if missing_ros:
            parts.append(f"{len(missing_ros)} ROS file(s) missing")
        if parts:
            self._status_var.set("[!] " + ", ".join(parts) + ". See Data Refresh tab.")
        else:
            self._status_var.set("All projection files present.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    app = MoveEvaluatorApp()
    app.mainloop()


if __name__ == "__main__":
    main()
