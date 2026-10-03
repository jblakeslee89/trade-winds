"""
app_draft.py -- Standalone AYRL Draft Tracker.

A Tkinter app for the live revolving auction on draft day. Tracks all 12
teams' picks, budgets, and roster composition. Shows best available players
sorted by auction dollar value.

Run with:  python3 app_draft.py
"""

from __future__ import annotations

import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from draft_tracker import (
    AYRL_TEAMS,
    AmbiguousSideError,
    DRAFT_BUDGET,
    DraftTracker,
    ROSTER_SIZE,
)
from projections import _normalize_input_name
from league_config import current_year, get_league_config

DRAFT_YEAR = current_year()

# ---------------------------------------------------------------------------
# Style constants (shared with app_eval.py aesthetic)
# ---------------------------------------------------------------------------

BG          = "#1e2230"
BG_PANEL    = "#252a3a"
BG_INPUT    = "#2f3548"
FG          = "#e8eaf0"
FG_DIM      = "#8892aa"
ACCENT      = "#4fc3f7"
ACCENT_DARK = "#0288d1"
GREEN       = "#66bb6a"
RED         = "#ef5350"
YELLOW      = "#ffa726"
ORANGE      = "#ff9800"
FONT_BODY   = ("SF Pro Text", 12)
FONT_MONO   = ("SF Mono", 11)
FONT_HEAD   = ("SF Pro Display", 14, "bold")
FONT_SMALL  = ("SF Pro Text", 10)
FONT_TITLE  = ("SF Pro Display", 18, "bold")
FONT_BIG    = ("SF Pro Display", 24, "bold")

PAD = {"padx": 10, "pady": 6}


# ---------------------------------------------------------------------------
# Main app
# ---------------------------------------------------------------------------

class DraftApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()

        self.title(f"AYRL {DRAFT_YEAR} Draft Tracker")
        self.configure(bg=BG)
        self.geometry("1280x820")
        self.minsize(1100, 700)

        # Apply ttk styles BEFORE building widgets
        _configure_styles(self)

        # Load values in background, show loading state
        self._tracker: DraftTracker | None = None
        self._values_loaded = False
        self._il_names: set[str] = set()  # normalized names of players on the IL
        self._closer_roles: dict = {}     # normalized name -> CloserRole

        self._build_ui()
        self._load_data_async()

        # Keyboard shortcuts
        self.bind_all("<Command-z>", lambda _: self._do_undo())
        self.bind_all("<Control-z>", lambda _: self._do_undo())

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    def _load_data_async(self) -> None:
        """Load projection values and saved state in a background thread."""
        self._set_status("Loading projections...")

        def worker():
            try:
                from draft_values import compute_draft_values
                values_df = compute_draft_values(year=DRAFT_YEAR)
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.after(0, lambda err=e: self._set_status(
                    f"⚠ Projections failed: {err}. Import from Fangraphs first."
                ))
                import pandas as pd
                values_df = pd.DataFrame()

            # Fetch current IL list from MLB Stats API
            il_names: set[str] = set()
            try:
                from data_fetcher import fetch_current_il_list
                il_names = fetch_current_il_list(year=DRAFT_YEAR)
            except Exception:
                pass

            # Fetch Closer Monkey data (filtered to AYRL-eligible teams)
            closer_roles: dict = {}
            try:
                from closer_monkey import get_all_closer_roles
                from league_config import get_league_config
                eligible = get_league_config(DRAFT_YEAR).eligible_mlb_teams
                closer_roles = get_all_closer_roles(eligible_teams=eligible)
            except Exception:
                pass

            tracker = DraftTracker(year=DRAFT_YEAR, values_df=values_df)
            tracker.load_state()  # load any saved picks

            # Pass everything to the main thread for assignment
            def _apply(t=tracker, il=il_names, cl=closer_roles):
                self._tracker = t
                self._il_names = il
                self._closer_roles = cl
                self._values_loaded = True
                self._on_data_loaded()

            self.after(0, _apply)

        threading.Thread(target=worker, daemon=True).start()

    def _on_data_loaded(self) -> None:
        if self._tracker and not self._tracker._values_df.empty:
            n_bat = (self._tracker._values_df["side"] == "batting").sum()
            n_pit = (self._tracker._values_df["side"] == "pitching").sum()
            picks = self._tracker.pick_count
            status = f"Ready. {n_bat} hitters, {n_pit} pitchers"
            if picks > 0:
                status += f", {picks} picks loaded"
            self._set_status(status)
        elif self._tracker:
            # Values are empty but no error was set yet
            current = self._status_lbl.cget("text")
            if "failed" not in current.lower() and "error" not in current.lower():
                self._set_status("⚠ No projection data. Import from Fangraphs first.")
        self._refresh_all()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        # Title bar
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(
            top, text=f"AYRL {DRAFT_YEAR} Draft", font=FONT_TITLE, bg=BG, fg=ACCENT,
        ).pack(side="left")

        # Recording progress: every lot must be entered (the 2026 log caught 12 of 276).
        self._progress_lbl = tk.Label(top, text="", font=FONT_BODY, bg=BG, fg=FG)
        self._progress_lbl.pack(side="left", padx=(16, 0))

        btn_frame = tk.Frame(top, bg=BG)
        btn_frame.pack(side="right")

        self._inflation_lbl = tk.Label(top, text="", font=FONT_BODY, bg=BG, fg=YELLOW)
        self._inflation_lbl.pack(side="right", padx=(0, 16))

        self._status_lbl = tk.Label(top, text="Loading...", font=FONT_SMALL, bg=BG, fg=FG_DIM)
        self._status_lbl.pack(side="right", padx=(0, 16))

        ttk.Button(
            btn_frame, text="Refresh Projections",
            style="Export.TButton",
            command=self._refresh_projections,
        ).pack(side="left", padx=4)

        ttk.Button(
            btn_frame, text="Export Cheat Sheet",
            style="Export.TButton",
            command=self._export_cheat_sheet,
        ).pack(side="left", padx=4)

        ttk.Button(
            btn_frame, text="Check & Export Log",
            style="Export.TButton",
            command=self._check_and_export,
        ).pack(side="left", padx=4)

        ttk.Button(
            btn_frame, text="Reset Draft",
            style="Reset.TButton",
            command=self._reset_draft,
        ).pack(side="left", padx=4)

        # Tabbed notebook
        self._notebook = ttk.Notebook(self)
        self._notebook.pack(fill="both", expand=True, padx=8, pady=4)

        # Tab 1: Draft Board (existing layout)
        draft_board_frame = tk.Frame(self._notebook, bg=BG)
        self._notebook.add(draft_board_frame, text="  Draft Board  ")

        content = tk.PanedWindow(
            draft_board_frame, orient="horizontal", bg=BG, sashwidth=4, sashrelief="flat",
        )
        content.pack(fill="both", expand=True)

        left = tk.Frame(content, bg=BG)
        right = tk.Frame(content, bg=BG)
        content.add(left, width=720, stretch="always")
        content.add(right, width=460, stretch="always")

        self._build_left_panel(left)
        self._build_right_panel(right)

        # Tab 2: My Team
        my_team_frame = tk.Frame(self._notebook, bg=BG)
        self._notebook.add(my_team_frame, text="  My Team  ")
        self._build_my_team_tab(my_team_frame)

        # Tab 3: Standings Forecast
        forecast_frame = tk.Frame(self._notebook, bg=BG)
        self._notebook.add(forecast_frame, text="  Standings Forecast  ")
        self._build_forecast_tab(forecast_frame)

    def _build_left_panel(self, parent: tk.Frame) -> None:
        """Best Available table + Draft Input form."""

        # Search / filter bar
        bar = tk.Frame(parent, bg=BG_PANEL)
        bar.pack(fill="x", padx=4, pady=(4, 2))

        tk.Label(bar, text="Search:", font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM).pack(
            side="left", padx=(8, 4),
        )
        self._search_var = tk.StringVar()
        self._search_debounce_id: str | None = None
        def _on_search_change(*_):
            if self._search_debounce_id:
                self.after_cancel(self._search_debounce_id)
            self._search_debounce_id = self.after(150, self._refresh_available)
        self._search_var.trace_add("write", _on_search_change)
        search_entry = tk.Entry(
            bar, textvariable=self._search_var, font=FONT_BODY,
            bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat", width=20,
        )
        search_entry.pack(side="left", padx=4, pady=6)

        tk.Label(bar, text="Position:", font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM).pack(
            side="left", padx=(12, 4),
        )
        self._pos_filter = tk.StringVar(value="All")
        positions = ["All", "C", "1B", "2B", "SS", "3B", "OF", "DH", "SP", "RP", "CL"]
        pos_menu = ttk.Combobox(
            bar, textvariable=self._pos_filter, values=positions,
            state="readonly", width=6, font=FONT_SMALL,
        )
        pos_menu.pack(side="left", padx=4, pady=6)
        pos_menu.bind("<<ComboboxSelected>>", lambda _: self._refresh_available())

        tk.Label(bar, text="Show:", font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM).pack(
            side="left", padx=(12, 4),
        )
        self._side_filter = tk.StringVar(value="All")
        side_menu = ttk.Combobox(
            bar, textvariable=self._side_filter, values=["All", "Hitters", "Pitchers"],
            state="readonly", width=8, font=FONT_SMALL,
        )
        side_menu.pack(side="left", padx=4, pady=6)
        side_menu.bind("<<ComboboxSelected>>", lambda _: self._refresh_available())

        # Grade legend info button
        info_btn = tk.Label(
            bar, text=" ⓘ Grades ", font=("SF Pro Text", 10),
            bg=BG_PANEL, fg=ACCENT, cursor="hand2",
        )
        info_btn.pack(side="right", padx=(4, 8), pady=6)
        info_btn.bind("<Button-1>", lambda _: self._show_grade_legend())

        # Best Available treeview
        tree_frame = tk.Frame(parent, bg=BG)
        tree_frame.pack(fill="both", expand=True, padx=4, pady=2)

        cols = ("player", "il", "pos", "team", "value", "mkt", "adj", "stat1", "stat2", "stat3", "stat4", "stat5", "sgp")
        self._avail_tree = ttk.Treeview(
            tree_frame, columns=cols, show="headings", height=18,
        )
        tree = self._avail_tree

        tree.heading("player", text="Player")
        tree.heading("il", text="Role")
        tree.heading("pos", text="Pos")
        tree.heading("team", text="Team")
        tree.heading("value", text="$Val")
        tree.heading("mkt", text="Mkt $")
        tree.heading("adj", text="$Fcst")
        tree.heading("stat1", text="")
        tree.heading("stat2", text="")
        tree.heading("stat3", text="")
        tree.heading("stat4", text="")
        tree.heading("stat5", text="")
        tree.heading("sgp", text="SGP")

        tree.column("player", width=185, anchor="w")
        tree.column("il", width=48, anchor="center")
        tree.column("pos", width=50, anchor="center")
        tree.column("team", width=45, anchor="center")
        tree.column("value", width=50, anchor="center")
        tree.column("mkt", width=50, anchor="center")
        tree.column("adj", width=50, anchor="center")
        tree.column("stat1", width=50, anchor="center")
        tree.column("stat2", width=50, anchor="center")
        tree.column("stat3", width=50, anchor="center")
        tree.column("stat4", width=50, anchor="center")
        tree.column("stat5", width=50, anchor="center")
        tree.column("sgp", width=45, anchor="center")

        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # Column header click to sort
        self._sort_col: str = "value"
        self._sort_reverse: bool = True  # default: highest $Val first
        for col_id in cols:
            tree.heading(col_id, command=lambda c=col_id: self._sort_by_column(c))

        # Double-click to populate draft input
        tree.bind("<Double-1>", self._on_tree_double_click)

        # Draft input form
        form = tk.Frame(parent, bg=BG_PANEL)
        form.pack(fill="x", padx=4, pady=(4, 8))

        tk.Label(form, text="DRAFT A PLAYER", font=FONT_HEAD, bg=BG_PANEL, fg=ACCENT).pack(
            anchor="w", padx=10, pady=(8, 4),
        )

        input_row = tk.Frame(form, bg=BG_PANEL)
        input_row.pack(fill="x", padx=10, pady=4)

        # Player name
        tk.Label(input_row, text="Player:", font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM).pack(
            side="left",
        )
        self._draft_player_var = tk.StringVar()
        self._draft_player_entry = tk.Entry(
            input_row, textvariable=self._draft_player_var, font=FONT_BODY,
            bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat", width=22,
        )
        self._draft_player_entry.pack(side="left", padx=(4, 12))

        # Team dropdown
        tk.Label(input_row, text="Team:", font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM).pack(
            side="left",
        )
        self._draft_team_var = tk.StringVar()
        team_menu = ttk.Combobox(
            input_row, textvariable=self._draft_team_var, values=AYRL_TEAMS,
            state="readonly", width=16, font=FONT_SMALL,
        )
        team_menu.pack(side="left", padx=(4, 12))

        # Price
        tk.Label(input_row, text="$", font=FONT_HEAD, bg=BG_PANEL, fg=GREEN).pack(side="left")
        self._draft_price_var = tk.StringVar()
        price_entry = tk.Entry(
            input_row, textvariable=self._draft_price_var, font=FONT_BODY,
            bg=BG_INPUT, fg=FG, insertbackground=FG, relief="flat", width=5,
        )
        price_entry.pack(side="left", padx=(2, 12))

        # Buttons
        ttk.Button(
            input_row, text="Draft",
            style="Draft.TButton",
            command=self._do_draft,
        ).pack(side="left", padx=4)

        ttk.Button(
            input_row, text="Undo",
            style="Undo.TButton",
            command=self._do_undo,
        ).pack(side="left", padx=4)

        # Bind Enter key to draft
        price_entry.bind("<Return>", lambda _: self._do_draft())
        self._draft_player_entry.bind("<Return>", lambda _: self._do_draft())

    def _build_right_panel(self, parent: tk.Frame) -> None:
        """Team budgets + Draft log."""

        # Team budgets section
        budget_label = tk.Label(
            parent, text="TEAM BUDGETS", font=FONT_HEAD, bg=BG, fg=ACCENT,
        )
        budget_label.pack(anchor="w", padx=8, pady=(4, 2))

        budget_frame = tk.Frame(parent, bg=BG)
        budget_frame.pack(fill="x", padx=4, pady=2)

        budget_cols = ("team", "budget", "filled", "max_bid")
        self._budget_tree = ttk.Treeview(
            budget_frame, columns=budget_cols, show="headings", height=13,
        )
        bt = self._budget_tree
        bt.heading("team", text="Team")
        bt.heading("budget", text="Budget")
        bt.heading("filled", text="Roster")
        bt.heading("max_bid", text="Max Bid")
        bt.column("team", width=140, anchor="w")
        bt.column("budget", width=65, anchor="center")
        bt.column("filled", width=60, anchor="center")
        bt.column("max_bid", width=70, anchor="center")
        bt.pack(fill="x")

        # Draft log section
        log_label = tk.Label(
            parent, text="DRAFT LOG", font=FONT_HEAD, bg=BG, fg=ACCENT,
        )
        log_label.pack(anchor="w", padx=8, pady=(10, 2))

        log_frame = tk.Frame(parent, bg=BG)
        log_frame.pack(fill="both", expand=True, padx=4, pady=2)

        log_cols = ("pick", "player", "team", "price", "value", "ov")
        self._log_tree = ttk.Treeview(
            log_frame, columns=log_cols, show="headings", height=10,
        )
        lt = self._log_tree
        lt.heading("pick", text="#")
        lt.heading("player", text="Player")
        lt.heading("team", text="Team")
        lt.heading("price", text="Price")
        lt.heading("value", text="Value")
        lt.heading("ov", text="+/-")
        lt.column("pick", width=30, anchor="center")
        lt.column("player", width=130, anchor="w")
        lt.column("team", width=100, anchor="w")
        lt.column("price", width=50, anchor="center")
        lt.column("value", width=50, anchor="center")
        lt.column("ov", width=50, anchor="center")

        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=lt.yview)
        lt.configure(yscrollcommand=log_scroll.set)
        lt.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

    def _build_my_team_tab(self, parent: tk.Frame) -> None:
        """Tab 2: Live view of Trade Winds roster + projected stats."""

        # Summary bar
        summary = tk.Frame(parent, bg=BG_PANEL)
        summary.pack(fill="x", padx=8, pady=(8, 4))

        self._mt_budget_lbl = tk.Label(
            summary, text="Budget: $260", font=FONT_HEAD, bg=BG_PANEL, fg=GREEN,
        )
        self._mt_budget_lbl.pack(side="left", padx=12, pady=8)

        self._mt_spots_lbl = tk.Label(
            summary, text="Roster: 0/23", font=FONT_BODY, bg=BG_PANEL, fg=FG,
        )
        self._mt_spots_lbl.pack(side="left", padx=12)

        self._mt_surplus_lbl = tk.Label(
            summary, text="Surplus: $0.0", font=FONT_BODY, bg=BG_PANEL, fg=FG_DIM,
        )
        self._mt_surplus_lbl.pack(side="left", padx=12)

        self._mt_sgp_lbl = tk.Label(
            summary, text="Total SGP: 0.0", font=FONT_HEAD, bg=BG_PANEL, fg=ACCENT,
        )
        self._mt_sgp_lbl.pack(side="right", padx=12, pady=8)

        # Hitters roster treeview
        tk.Label(
            parent, text="HITTERS", font=FONT_HEAD, bg=BG, fg=ACCENT,
        ).pack(anchor="w", padx=12, pady=(8, 2))

        bat_frame = tk.Frame(parent, bg=BG)
        bat_frame.pack(fill="both", expand=True, padx=8, pady=2)

        bat_cols = ("player", "pos", "price", "value", "ov", "hr", "r", "rbi", "sb", "avg", "sgp")
        self._mt_bat_tree = ttk.Treeview(
            bat_frame, columns=bat_cols, show="headings", height=8,
        )
        bt = self._mt_bat_tree
        for col, label in [("player", "Player"), ("pos", "Pos"), ("price", "Price"),
                           ("value", "Value"), ("ov", "+/-"), ("hr", "HR"), ("r", "R"),
                           ("rbi", "RBI"), ("sb", "SB"), ("avg", "AVG"), ("sgp", "SGP")]:
            bt.heading(col, text=label)
        bt.column("player", width=170, anchor="w")
        bt.column("pos", width=50, anchor="center")
        for col in ("price", "value", "ov"):
            bt.column(col, width=55, anchor="center")
        for col in ("hr", "r", "rbi", "sb"):
            bt.column(col, width=50, anchor="center")
        bt.column("avg", width=55, anchor="center")
        bt.column("sgp", width=50, anchor="center")

        bt_scroll = ttk.Scrollbar(bat_frame, orient="vertical", command=bt.yview)
        bt.configure(yscrollcommand=bt_scroll.set)
        bt.pack(side="left", fill="both", expand=True)
        bt_scroll.pack(side="right", fill="y")

        # Pitchers roster treeview
        tk.Label(
            parent, text="PITCHERS", font=FONT_HEAD, bg=BG, fg=ACCENT,
        ).pack(anchor="w", padx=12, pady=(8, 2))

        pit_frame = tk.Frame(parent, bg=BG)
        pit_frame.pack(fill="both", expand=True, padx=8, pady=2)

        pit_cols = ("player", "pos", "price", "value", "ov", "w", "k", "sv", "era", "whip", "sgp")
        self._mt_pit_tree = ttk.Treeview(
            pit_frame, columns=pit_cols, show="headings", height=6,
        )
        pt = self._mt_pit_tree
        for col, label in [("player", "Player"), ("pos", "Pos"), ("price", "Price"),
                           ("value", "Value"), ("ov", "+/-"), ("w", "W"), ("k", "K"),
                           ("sv", "SV"), ("era", "ERA"), ("whip", "WHIP"), ("sgp", "SGP")]:
            pt.heading(col, text=label)
        pt.column("player", width=170, anchor="w")
        pt.column("pos", width=50, anchor="center")
        for col in ("price", "value", "ov"):
            pt.column(col, width=55, anchor="center")
        for col in ("w", "k", "sv"):
            pt.column(col, width=50, anchor="center")
        pt.column("era", width=55, anchor="center")
        pt.column("whip", width=60, anchor="center")
        pt.column("sgp", width=50, anchor="center")

        pt_scroll = ttk.Scrollbar(pit_frame, orient="vertical", command=pt.yview)
        pt.configure(yscrollcommand=pt_scroll.set)
        pt.pack(side="left", fill="both", expand=True)
        pt_scroll.pack(side="right", fill="y")

        # Projected team totals bar
        totals_frame = tk.Frame(parent, bg=BG_PANEL)
        totals_frame.pack(fill="x", padx=8, pady=(4, 8))

        tk.Label(
            totals_frame, text="PROJECTED TEAM TOTALS", font=("SF Pro Text", 10, "bold"),
            bg=BG_PANEL, fg=ACCENT,
        ).pack(anchor="w", padx=12, pady=(6, 2))

        self._mt_totals_lbl = tk.Label(
            totals_frame, text="", font=FONT_MONO, bg=BG_PANEL, fg=FG, justify="left",
        )
        self._mt_totals_lbl.pack(anchor="w", padx=12, pady=(2, 4))

        self._mt_sgp_detail_lbl = tk.Label(
            totals_frame, text="", font=FONT_MONO, bg=BG_PANEL, fg=FG_DIM, justify="left",
        )
        self._mt_sgp_detail_lbl.pack(anchor="w", padx=12, pady=(0, 6))

    def _build_forecast_tab(self, parent: tk.Frame) -> None:
        """Tab 3: Projected roto standings for all teams."""

        tk.Label(
            parent, text="PROJECTED STANDINGS", font=FONT_HEAD, bg=BG, fg=ACCENT,
        ).pack(anchor="w", padx=12, pady=(8, 2))

        # Standings treeview (ranks)
        stand_frame = tk.Frame(parent, bg=BG)
        stand_frame.pack(fill="both", expand=True, padx=8, pady=2)

        scols = ("rank", "team", "pts", "hr", "r", "rbi", "sb", "avg", "w", "k", "sv", "era", "whip")
        self._forecast_tree = ttk.Treeview(
            stand_frame, columns=scols, show="headings", height=13,
        )
        ft = self._forecast_tree
        ft.heading("rank", text="#")
        ft.heading("team", text="Team")
        ft.heading("pts", text="Pts")
        ft.heading("hr", text="HR")
        ft.heading("r", text="R")
        ft.heading("rbi", text="RBI")
        ft.heading("sb", text="SB")
        ft.heading("avg", text="AVG")
        ft.heading("w", text="W")
        ft.heading("k", text="K")
        ft.heading("sv", text="SV")
        ft.heading("era", text="ERA")
        ft.heading("whip", text="WHIP")

        ft.column("rank", width=30, anchor="center")
        ft.column("team", width=140, anchor="w")
        ft.column("pts", width=40, anchor="center")
        for c in ("hr", "r", "rbi", "sb", "avg", "w", "k", "sv", "era", "whip"):
            ft.column(c, width=45, anchor="center")

        ft_scroll = ttk.Scrollbar(stand_frame, orient="vertical", command=ft.yview)
        ft.configure(yscrollcommand=ft_scroll.set)
        ft.pack(side="left", fill="both", expand=True)
        ft_scroll.pack(side="right", fill="y")

        # Raw stats treeview
        tk.Label(
            parent, text="RAW STAT PROJECTIONS", font=FONT_HEAD, bg=BG, fg=ACCENT,
        ).pack(anchor="w", padx=12, pady=(8, 2))

        raw_frame = tk.Frame(parent, bg=BG)
        raw_frame.pack(fill="both", expand=True, padx=8, pady=(2, 8))

        raw_cols = ("team", "hr", "r", "rbi", "sb", "avg", "w", "k", "sv", "era", "whip", "sgp")
        self._raw_stats_tree = ttk.Treeview(
            raw_frame, columns=raw_cols, show="headings", height=13,
        )
        rs = self._raw_stats_tree
        rs.heading("team", text="Team")
        rs.heading("hr", text="HR")
        rs.heading("r", text="R")
        rs.heading("rbi", text="RBI")
        rs.heading("sb", text="SB")
        rs.heading("avg", text="AVG")
        rs.heading("w", text="W")
        rs.heading("k", text="K")
        rs.heading("sv", text="SV")
        rs.heading("era", text="ERA")
        rs.heading("whip", text="WHIP")
        rs.heading("sgp", text="SGP")

        rs.column("team", width=140, anchor="w")
        for c in ("hr", "r", "rbi", "sb", "w", "k", "sv"):
            rs.column(c, width=50, anchor="center")
        rs.column("avg", width=55, anchor="center")
        rs.column("era", width=55, anchor="center")
        rs.column("whip", width=60, anchor="center")
        rs.column("sgp", width=55, anchor="center")

        rs_scroll = ttk.Scrollbar(raw_frame, orient="vertical", command=rs.yview)
        rs.configure(yscrollcommand=rs_scroll.set)
        rs.pack(side="left", fill="both", expand=True)
        rs_scroll.pack(side="right", fill="y")

    # ------------------------------------------------------------------
    # Refresh UI
    # ------------------------------------------------------------------

    def _refresh_all(self) -> None:
        if self._tracker:
            self._progress_lbl.config(text=self._tracker.progress())
        self._refresh_available()
        self._refresh_budgets()
        self._refresh_log()
        self._refresh_my_team()
        self._refresh_forecast()

    def _sort_by_column(self, col: str) -> None:
        """Sort the Best Available treeview by a column header click."""
        if col == self._sort_col:
            self._sort_reverse = not self._sort_reverse
        else:
            # Numeric columns default to descending; text columns ascending
            self._sort_col = col
            self._sort_reverse = col not in ("player", "pos", "team")
        self._refresh_available()

    def _refresh_available(self) -> None:
        """Update the Best Available treeview."""
        tree = self._avail_tree
        tree.delete(*tree.get_children())

        if not self._tracker or not self._values_loaded:
            return

        # Compute inflation factor
        infl = self._tracker.get_inflation_factor()
        self._update_inflation_display(infl)

        # Determine filters
        pos = self._pos_filter.get()
        side_choice = self._side_filter.get()
        search = self._search_var.get().strip().lower()

        pos_filter = None if pos == "All" else pos
        side_filter = None
        if side_choice == "Hitters":
            side_filter = "batting"
        elif side_choice == "Pitchers":
            side_filter = "pitching"

        # Load the full pool so any player called during the draft can be found
        df = self._tracker.get_best_available(
            position=pos_filter, side=side_filter, limit=9999,
        )

        if df.empty:
            return

        # Search narrows the full pool; browsing caps at 500 for performance
        if search:
            df = df[df["player_name"].str.lower().str.contains(search, na=False)]
        else:
            df = df.head(500)

        # Sort by selected column
        _COL_MAP = {
            "player": "player_name", "il": None, "pos": "position", "team": "team",
            "value": "dollar_value", "mkt": "market_value", "adj": "forecast_value",
            "sgp": "total_sgp",
            "stat1": None, "stat2": None, "stat3": None, "stat4": None, "stat5": None,
        }
        _STAT_COLS_BAT = ["hr", "r", "rbi", "sb", "avg"]
        _STAT_COLS_PIT = ["w", "k", "sv", "era", "whip"]
        sort_key = self._sort_col
        df_col = _COL_MAP.get(sort_key)
        if df_col is None and sort_key.startswith("stat"):
            idx = int(sort_key[-1]) - 1
            has_h = (df["side"] == "batting").any()
            has_p = (df["side"] == "pitching").any()
            if has_h and not has_p:
                df_col = _STAT_COLS_BAT[idx] if idx < 5 else None
            elif has_p and not has_h:
                df_col = _STAT_COLS_PIT[idx] if idx < 5 else None
        if df_col and df_col in df.columns:
            df = df.sort_values(df_col, ascending=not self._sort_reverse, na_position="last")

        # Update column headers based on what we're showing
        has_hitters = (df["side"] == "batting").any()
        has_pitchers = (df["side"] == "pitching").any()

        if has_hitters and not has_pitchers:
            headers = ["HR", "R", "RBI", "SB", "AVG"]
        elif has_pitchers and not has_hitters:
            headers = ["W", "K", "SV", "ERA", "WHIP"]
        else:
            headers = ["S1", "S2", "S3", "S4", "S5"]

        for i, h in enumerate(headers):
            tree.heading(f"stat{i+1}", text=h)

        # Update sort indicator on column headers (after stat headers are set)
        for cid in ("player", "il", "pos", "team", "value", "mkt", "adj",
                     "stat1", "stat2", "stat3", "stat4", "stat5", "sgp"):
            base = tree.heading(cid, "text").rstrip(" \u25b2\u25bc")
            if cid == sort_key:
                arrow = " \u25bc" if self._sort_reverse else " \u25b2"
                tree.heading(cid, text=base + arrow)
            else:
                tree.heading(cid, text=base)

        for _, row in df.iterrows():
            name = row.get("player_name", "")
            pos_str = row.get("position", "")
            team = row.get("team", "")
            val = int(row.get("dollar_value", 0))
            fcst_base = float(row.get("forecast_value", val))
            side = row.get("side", "")
            # Live forecast: blends historical calibration + live recalibration + inflation
            live_fcst = self._tracker.get_live_forecast(
                dollar_value=float(val),
                side=side,
                base_forecast=fcst_base,
                inflation=infl,
            )
            fcst = int(round(live_fcst))
            sgp = round(float(row.get("total_sgp", 0)), 1)

            # Prepend consensus grade + positive skew flag
            grade = str(row.get("consensus_grade", ""))
            skew = row.get("_positive_skew_flag", False)
            if grade:
                suffix = "+" if skew else ""
                name = f"[{grade}{suffix}] {name}"

            if side == "batting":
                stats = (
                    _fmt(row, "hr", 0), _fmt(row, "r", 0), _fmt(row, "rbi", 0),
                    _fmt(row, "sb", 0), _fmt(row, "avg", 3),
                )
            elif side == "pitching":
                stats = (
                    _fmt(row, "w", 0), _fmt(row, "k", 0), _fmt(row, "sv", 0),
                    _fmt(row, "era", 2), _fmt(row, "whip", 2),
                )
            else:
                stats = ("", "", "", "", "")

            mkt = int(row.get("market_value", 0))

            # IL + Closer role status
            raw_name = row.get("player_name", "")
            norm_name = _normalize_input_name(raw_name)
            is_il = norm_name in self._il_names

            # Build status text: IL status and/or closer role
            status_parts = []
            if is_il:
                status_parts.append("IL")
            closer_role = self._closer_roles.get(norm_name)
            if closer_role:
                role_abbrev = {
                    "Closer": "CL",
                    "1st in Line": "CL2",
                    "2nd in Line": "CL3",
                    "Sleeper": "SLP",
                    "IL Stash": "ILS",
                    "Ranked": f"#{closer_role.rank}" if closer_role.rank else "",
                }.get(closer_role.role, "")
                # Mark committee situations with * suffix
                if role_abbrev and closer_role.committee:
                    role_abbrev += "*"
                if role_abbrev:
                    status_parts.append(role_abbrev)
            status_text = " ".join(status_parts)

            # Tag for row color
            if is_il:
                tag = "il"
            elif side == "batting":
                tag = "bat"
            else:
                tag = "pit"

            tree.insert("", "end", values=(
                name, status_text, pos_str, team, f"${val}", f"${mkt}", f"${fcst}", *stats, sgp,
            ), tags=(tag,))

        tree.tag_configure("bat", foreground=FG)
        tree.tag_configure("pit", foreground="#b0c4de")
        tree.tag_configure("il", foreground=RED)

    def _update_inflation_display(self, infl: float) -> None:
        """Update the inflation label in the title bar."""
        if not self._tracker or not self._tracker.picks:
            self._inflation_lbl.config(text="")
            return
        pct = (infl - 1.0) * 100
        if pct > 0:
            text = f"Inflation: +{pct:.1f}%"
            color = GREEN  # bargains happening, your money is worth more
        elif pct < 0:
            text = f"Inflation: {pct:.1f}%"
            color = RED  # overpays happening, money is tight
        else:
            text = "Inflation: 0%"
            color = FG_DIM

        # Show live calibration status
        live_cal = self._tracker.compute_live_calibration()
        if live_cal is not None:
            n = len(self._tracker.picks)
            text += f"  |  $Live recal. ({n} picks)"
        else:
            remaining = 15 - len(self._tracker.picks)
            if remaining > 0:
                text += f"  |  $Live in {remaining} picks"

        self._inflation_lbl.config(text=text, fg=color)

    def _refresh_budgets(self) -> None:
        """Update the team budgets treeview."""
        tree = self._budget_tree
        tree.delete(*tree.get_children())

        if not self._tracker:
            return

        for s in self._tracker.get_team_summary():
            tag = ""
            if s["budget"] < 50:
                tag = "low"
            elif s["spots_filled"] >= 20:
                tag = "almost_done"

            tree.insert("", "end", values=(
                s["team"],
                f"${s['budget']}",
                f"{s['spots_filled']}/{ROSTER_SIZE}",
                f"${s['max_bid']}",
            ), tags=(tag,))

        tree.tag_configure("low", foreground=ORANGE)
        tree.tag_configure("almost_done", foreground=FG_DIM)

    def _refresh_log(self) -> None:
        """Update the draft log treeview (most recent first)."""
        tree = self._log_tree
        tree.delete(*tree.get_children())

        if not self._tracker:
            return

        for pick in reversed(self._tracker.picks):
            ov = pick.over_under
            ov_str = f"+{ov:.0f}" if ov > 0 else f"{ov:.0f}"
            tag = "overpay" if ov > 3 else ("bargain" if ov < -3 else "fair")

            tree.insert("", "end", values=(
                pick.pick_number,
                pick.player_name,
                pick.team,
                f"${pick.price}",
                f"${pick.dollar_value:.0f}",
                ov_str,
            ), tags=(tag,))

        tree.tag_configure("overpay", foreground=RED)
        tree.tag_configure("bargain", foreground=GREEN)
        tree.tag_configure("fair", foreground=FG)

    def _refresh_my_team(self) -> None:
        """Update the My Team tab with Trade Winds roster + stats."""
        bat_tree = self._mt_bat_tree
        pit_tree = self._mt_pit_tree
        bat_tree.delete(*bat_tree.get_children())
        pit_tree.delete(*pit_tree.get_children())

        if not self._tracker or not self._values_loaded:
            return

        tw = "Trade Winds"
        ts = self._tracker.teams.get(tw)
        if not ts:
            return

        # Summary bar
        self._mt_budget_lbl.config(text=f"Budget: ${ts.budget_remaining}")
        budget_color = GREEN if ts.budget_remaining > 50 else (YELLOW if ts.budget_remaining > 20 else RED)
        self._mt_budget_lbl.config(fg=budget_color)
        self._mt_spots_lbl.config(text=f"Roster: {ts.spots_filled}/{ROSTER_SIZE}")

        vdf = self._tracker._values_df

        # Build roster rows into the correct treeview
        for pick in ts.roster:
            match = vdf[vdf["player_name"].apply(_normalize_input_name) == _normalize_input_name(pick.player_name)]
            # Two-way players have two rows: narrow to the drafted side
            if pick.side and not match.empty and "side" in match.columns:
                side_match = match[match["side"].astype(str) == pick.side]
                if not side_match.empty:
                    match = side_match
            ov = pick.over_under
            ov_str = f"+{ov:.0f}" if ov > 0 else f"{ov:.0f}"

            grade = ""
            skew = False
            side = pick.side or ""
            sgp = 0.0

            if not match.empty:
                row = match.iloc[0]
                side = row.get("side", "") or side
                sgp = round(float(row.get("total_sgp", 0) or 0), 1)
                grade = str(row.get("consensus_grade", ""))
                skew = row.get("_positive_skew_flag", False)

            display_name = pick.player_name
            if grade:
                suffix = "+" if skew else ""
                display_name = f"[{grade}{suffix}] {pick.player_name}"

            tag = "overpay" if ov > 3 else ("bargain" if ov < -3 else "fair")

            if side == "pitching":
                # Pitcher row
                if not match.empty:
                    row = match.iloc[0]
                    stats = (
                        _fmt(row, "w", 0), _fmt(row, "k", 0), _fmt(row, "sv", 0),
                        _fmt(row, "era", 2), _fmt(row, "whip", 2),
                    )
                else:
                    stats = ("", "", "", "", "")
                pit_tree.insert("", "end", values=(
                    display_name, pick.position, f"${pick.price}",
                    f"${pick.dollar_value:.0f}", ov_str, *stats, sgp,
                ), tags=(tag,))
            else:
                # Hitter row (default)
                if not match.empty:
                    row = match.iloc[0]
                    stats = (
                        _fmt(row, "hr", 0), _fmt(row, "r", 0), _fmt(row, "rbi", 0),
                        _fmt(row, "sb", 0), _fmt(row, "avg", 3),
                    )
                else:
                    stats = ("", "", "", "", "")
                bat_tree.insert("", "end", values=(
                    display_name, pick.position, f"${pick.price}",
                    f"${pick.dollar_value:.0f}", ov_str, *stats, sgp,
                ), tags=(tag,))

        for tree in (bat_tree, pit_tree):
            tree.tag_configure("overpay", foreground=RED)
            tree.tag_configure("bargain", foreground=GREEN)
            tree.tag_configure("fair", foreground=FG)

        # Aggregate team stats
        stats = self._tracker.get_team_stats(tw)
        if stats:
            self._mt_surplus_lbl.config(
                text=f"Surplus: ${stats['surplus']:+.1f}",
                fg=GREEN if stats["surplus"] >= 0 else RED,
            )
            total_sgp = stats.get("total_sgp", 0)
            self._mt_sgp_lbl.config(text=f"Total SGP: {total_sgp:.1f}")

            # Totals line
            bat_line = (
                f"HR {stats['hr']}  R {stats['r']}  "
                f"RBI {stats['rbi']}  SB {stats['sb']}  "
                f"AVG {stats['avg']:.3f}   "
                f"({stats.get('total_pa', 0)} PA)"
            )
            pit_line = (
                f"W {stats['w']}  K {stats['k']}  "
                f"SV {stats['sv']}  ERA {stats['era']:.2f}  "
                f"WHIP {stats['whip']:.3f}   "
                f"({stats.get('total_ip', 0)} IP)"
            )
            self._mt_totals_lbl.config(text=f"BAT:  {bat_line}\nPIT:  {pit_line}")

            # SGP detail
            sgp_parts = []
            for cat in ("hr", "r", "rbi", "sb", "avg", "w", "k", "sv", "era", "whip"):
                v = stats.get(f"sgp_{cat}", 0)
                sgp_parts.append(f"{cat.upper()} {v:.1f}")
            self._mt_sgp_detail_lbl.config(text="SGP:  " + "  ".join(sgp_parts))
        else:
            self._mt_surplus_lbl.config(text="Surplus: $0.0", fg=FG_DIM)
            self._mt_sgp_lbl.config(text="Total SGP: 0.0")
            self._mt_totals_lbl.config(text="No players drafted yet")
            self._mt_sgp_detail_lbl.config(text="")

    def _refresh_forecast(self) -> None:
        """Update the Standings Forecast tab."""
        ft = self._forecast_tree
        rs = self._raw_stats_tree
        ft.delete(*ft.get_children())
        rs.delete(*rs.get_children())

        if not self._tracker or not self._values_loaded:
            return

        standings = self._tracker.compute_draft_standings()
        if not standings:
            return

        for place, ts in enumerate(standings, 1):
            team = ts.get("team", "")
            pts = ts.get("total_pts", 0)
            ranks = tuple(ts.get(f"rank_{c}", 0) for c in (
                "hr", "r", "rbi", "sb", "avg", "w", "k", "sv", "era", "whip",
            ))

            # Color coding
            if team == "Trade Winds":
                tag = "tw"
            elif place <= 3:
                tag = "top3"
            elif place >= len(standings) - 2:
                tag = "bottom3"
            else:
                tag = "mid"

            ft.insert("", "end", values=(place, team, pts, *ranks), tags=(tag,))

            # Raw stats row
            raw_vals = (
                team,
                ts.get("hr", 0),
                ts.get("r", 0),
                ts.get("rbi", 0),
                ts.get("sb", 0),
                f"{ts.get('avg', 0):.3f}",
                ts.get("w", 0),
                ts.get("k", 0),
                ts.get("sv", 0),
                f"{ts.get('era', 0):.2f}",
                f"{ts.get('whip', 0):.3f}",
                f"{ts.get('total_sgp', 0):.1f}",
            )
            rs.insert("", "end", values=raw_vals, tags=(tag,))

        # Apply tag colors to both trees
        for tree in (ft, rs):
            tree.tag_configure("tw", foreground="#ffd700")       # gold
            tree.tag_configure("top3", foreground=GREEN)
            tree.tag_configure("bottom3", foreground=RED)
            tree.tag_configure("mid", foreground=FG)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _do_draft(self) -> None:
        if not self._tracker:
            return

        player = self._draft_player_var.get().strip()
        team = self._draft_team_var.get().strip()
        price_str = self._draft_price_var.get().strip()

        if not player or not team or not price_str:
            self._set_status("Fill in player, team, and price.")
            return

        try:
            price = int(price_str)
        except ValueError:
            self._set_status("Price must be a number.")
            return

        try:
            pick = self._tracker.draft_player(player, team, price)
        except AmbiguousSideError as e:
            # Two-way player (e.g. Ohtani): ask which side is being drafted
            side = self._prompt_side(e.player_name, e.sides)
            if side is None:
                self._set_status("Draft cancelled: no side chosen.")
                return
            try:
                pick = self._tracker.draft_player(player, team, price, side=side)
            except ValueError as e2:
                self._set_status(str(e2))
                return
        except ValueError as e:
            self._set_status(str(e))
            return

        self._set_status(
            f"#{pick.pick_number}: {pick.player_name} to {pick.team} for ${pick.price}"
        )

        # Clear inputs
        self._draft_player_var.set("")
        self._draft_price_var.set("")
        self._draft_player_entry.focus_set()

        self._refresh_all()

    def _do_undo(self) -> None:
        if not self._tracker:
            return

        pick = self._tracker.undo_last_pick()
        if pick:
            self._set_status(f"Undone: {pick.player_name} (${pick.price}) from {pick.team}")
            self._refresh_all()
        else:
            self._set_status("Nothing to undo.")

    def _prompt_side(self, player_name: str, sides: list[str]) -> str | None:
        """
        Ask which side of a two-way player is being drafted.
        Returns "batting", "pitching", or None if cancelled.
        """
        if len(sides) == 1:
            return sides[0]
        answer = messagebox.askyesnocancel(
            "Two-Way Player",
            f"{player_name} has separate hitter and pitcher entries.\n\n"
            "Draft the HITTER side?\n\n"
            "Yes = Hitter    No = Pitcher    Cancel = abort",
        )
        if answer is None:
            return None
        return "batting" if answer else "pitching"

    def _on_tree_double_click(self, event) -> None:
        """Double-click on best available to populate draft input."""
        tree = self._avail_tree
        sel = tree.selection()
        if not sel:
            return
        values = tree.item(sel[0], "values")
        if values:
            player_name = values[0]
            # Strip consensus grade prefix: "[A] Name" or "[B+] Name" -> "Name"
            if player_name.startswith("[") and "] " in player_name:
                player_name = player_name.split("] ", 1)[1]
            self._draft_player_var.set(player_name)
            self._draft_player_entry.focus_set()

    def _refresh_projections(self) -> None:
        """Re-import projections and recompute values without losing draft state."""
        if not self._tracker:
            self._set_status("Draft tracker not loaded yet.")
            return

        self._set_status("Refreshing projections...")

        def worker():
            try:
                from sgp_engine import invalidate_rate_baseline_cache
                invalidate_rate_baseline_cache()
            except Exception:
                pass

            try:
                from draft_values import compute_draft_values
                new_values = compute_draft_values(year=DRAFT_YEAR)
            except Exception as e:
                self.after(0, lambda: self._set_status(f"Refresh failed: {e}"))
                return

            # Also refresh IL list + Closer Monkey
            il_names = self._il_names  # keep existing on failure
            closer_roles = self._closer_roles
            try:
                from data_fetcher import fetch_current_il_list
                il_names = fetch_current_il_list(year=DRAFT_YEAR)
            except Exception:
                pass
            try:
                from closer_monkey import get_all_closer_roles, invalidate_closer_cache
                from league_config import get_league_config
                invalidate_closer_cache()
                eligible = get_league_config(DRAFT_YEAR).eligible_mlb_teams
                closer_roles = get_all_closer_roles(eligible_teams=eligible)
            except Exception:
                pass

            def _apply(nv=new_values, il=il_names, cl=closer_roles):
                self._tracker.update_values(nv)
                self._il_names = il
                self._closer_roles = cl
                self._on_projections_refreshed()

            self.after(0, _apply)

        threading.Thread(target=worker, daemon=True).start()

    def _on_projections_refreshed(self) -> None:
        self._set_status("Projections refreshed. Values updated.")
        self._refresh_all()

    def _export_cheat_sheet(self) -> None:
        if not self._tracker or self._tracker._values_df.empty:
            self._set_status("No projection data to export.")
            return

        try:
            from draft_values import export_cheat_sheet
            path = export_cheat_sheet(self._tracker._values_df, year=self._tracker.year)
            self._set_status(f"Cheat sheet exported: {path.name}")
            # Reveal in Finder on macOS
            import subprocess
            subprocess.Popen(["open", "-R", str(path)])
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._set_status(f"Export failed: {e}")

    def _check_and_export(self) -> None:
        """Reconcile the log (23 players and <= budget per team) and write the CSV."""
        if not self._tracker:
            return
        problems = self._tracker.reconcile()
        path = self._tracker.export_csv()
        if problems:
            messagebox.showwarning(
                "Draft log needs attention",
                f"{self._tracker.progress()}. Saved {path.name} anyway.\n\n"
                "Resolve these against the commissioner's sheet:\n\n"
                + "\n".join(f"- {p}" for p in problems[:20]),
            )
        else:
            messagebox.showinfo(
                "Draft log complete",
                f"All {self._tracker.total_slots} picks recorded and every team "
                f"is within budget.\n\nSaved {path.name}.",
            )
        self._set_status(f"Draft log exported: {path.name}")

    def _reset_draft(self) -> None:
        if not self._tracker:
            return
        budget = get_league_config(DRAFT_YEAR).draft_budget
        if messagebox.askyesno("Reset Draft", f"Clear ALL picks and reset to ${budget} per team?"):
            self._tracker.reset()
            self._set_status("Draft reset.")
            self._refresh_all()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _show_grade_legend(self) -> None:
        """Show a popup explaining the consensus grade letters."""
        popup = tk.Toplevel(self)
        popup.title("Consensus Grade Legend")
        popup.configure(bg=BG_PANEL)
        popup.resizable(False, False)

        # Position near center of main window
        x = self.winfo_x() + self.winfo_width() // 2 - 240
        y = self.winfo_y() + 80
        popup.geometry(f"+{x}+{y}")

        # Title
        tk.Label(
            popup, text="Consensus Grades",
            font=FONT_HEAD, bg=BG_PANEL, fg=ACCENT,
        ).pack(anchor="w", padx=16, pady=(12, 4))

        tk.Label(
            popup,
            text="The letter is how much you should trust the dollar amount.",
            font=FONT_SMALL, bg=BG_PANEL, fg=FG_DIM,
        ).pack(anchor="w", padx=16, pady=(0, 8))

        grades = [
            ("A", "Systems agree on this player. You're getting what you pay for."),
            ("B", "Modest disagreement. Fair price, normal risk."),
            ("C", "Notable disagreement. Price may be slightly generous."),
            ("D", "Systems meaningfully disagree. Price carries real downside risk."),
        ]

        for letter, desc in grades:
            row = tk.Frame(popup, bg=BG_PANEL)
            row.pack(fill="x", padx=16, pady=2)
            tk.Label(
                row, text=letter, font=("SF Pro Display", 14, "bold"),
                bg=BG_PANEL, fg=ACCENT, width=2, anchor="e",
            ).pack(side="left", padx=(0, 8))
            tk.Label(
                row, text=desc, font=FONT_BODY, bg=BG_PANEL, fg=FG,
                anchor="w", wraplength=400,
            ).pack(side="left", fill="x")

        # Separator
        tk.Frame(popup, bg=FG_DIM, height=1).pack(fill="x", padx=16, pady=(10, 8))

        # Plus suffix explanation
        tk.Label(
            popup, text="The + tells you which direction the doubt leans.",
            font=("SF Pro Text", 11, "bold"), bg=BG_PANEL, fg=YELLOW,
        ).pack(anchor="w", padx=16, pady=(0, 4))

        plus_grades = [
            ("A+", "Systems agree, and the outlier system sees more upside."),
            ("B+", "Modest disagreement, but the optimistic case is plausible."),
            ("C+", "Notable disagreement, but one system sees a breakout."),
            ("D+", "Wide disagreement, but someone sees something the others don't."),
        ]

        for letter, desc in plus_grades:
            row = tk.Frame(popup, bg=BG_PANEL)
            row.pack(fill="x", padx=16, pady=2)
            tk.Label(
                row, text=letter, font=("SF Pro Display", 14, "bold"),
                bg=BG_PANEL, fg=YELLOW, width=2, anchor="e",
            ).pack(side="left", padx=(0, 8))
            tk.Label(
                row, text=desc, font=FONT_BODY, bg=BG_PANEL, fg=FG,
                anchor="w", wraplength=400,
            ).pack(side="left", fill="x")

        # Close button
        ttk.Button(
            popup, text="Got it", style="Undo.TButton",
            command=popup.destroy,
        ).pack(pady=(12, 12))

        # Click outside or Escape to close
        popup.bind("<Escape>", lambda _: popup.destroy())
        popup.focus_set()
        popup.grab_set()

    def _set_status(self, text: str) -> None:
        self._status_lbl.config(text=text)


def _fmt(row, col: str, decimals: int) -> str:
    """Format a stat value for display."""
    val = row.get(col)
    if val is None or (isinstance(val, float) and val != val):  # NaN check
        return ""
    if decimals == 0:
        return str(int(round(float(val))))
    return f"{float(val):.{decimals}f}"


# ---------------------------------------------------------------------------
# Treeview styling (must happen after Tk root exists)
# ---------------------------------------------------------------------------

def _configure_styles(root: tk.Tk) -> None:
    style = ttk.Style(root)

    # Use clam theme as base (most customizable on macOS)
    style.theme_use("clam")

    # ── Treeview ──────────────────────────────────────────────────────
    style.configure(
        "Treeview",
        background=BG_PANEL,
        foreground=FG,
        fieldbackground=BG_PANEL,
        font=FONT_MONO,
        rowheight=24,
        borderwidth=0,
    )
    style.configure(
        "Treeview.Heading",
        background=BG_INPUT,
        foreground=ACCENT,
        font=("SF Pro Text", 10, "bold"),
        borderwidth=0,
        relief="flat",
    )
    style.map(
        "Treeview",
        background=[("selected", ACCENT_DARK)],
        foreground=[("selected", "white")],
    )
    style.map(
        "Treeview.Heading",
        background=[("active", ACCENT_DARK)],
    )

    # ── Combobox ──────────────────────────────────────────────────────
    style.configure(
        "TCombobox",
        fieldbackground=BG_INPUT,
        background=BG_INPUT,
        foreground=FG,
        arrowcolor=FG_DIM,
        selectbackground=BG_INPUT,
        selectforeground=FG,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", BG_INPUT), ("disabled", BG_PANEL)],
        foreground=[("readonly", FG), ("disabled", FG_DIM)],
        selectbackground=[("readonly", BG_INPUT)],
        selectforeground=[("readonly", FG)],
        background=[("readonly", BG_INPUT)],
    )
    # Dropdown listbox colors
    root.option_add("*TCombobox*Listbox.background", BG_INPUT)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_DARK)
    root.option_add("*TCombobox*Listbox.selectForeground", "white")

    # ── Notebook tabs ────────────────────────────────────────────────
    style.configure(
        "TNotebook",
        background=BG,
        borderwidth=0,
    )
    style.configure(
        "TNotebook.Tab",
        background=BG_INPUT,
        foreground=FG_DIM,
        font=("SF Pro Text", 11, "bold"),
        padding=(16, 6),
        borderwidth=0,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", BG_PANEL), ("active", "#3a4060")],
        foreground=[("selected", ACCENT), ("active", FG)],
    )

    # ── Buttons ───────────────────────────────────────────────────────
    style.configure(
        "Draft.TButton",
        background=GREEN, foreground="white",
        font=FONT_HEAD, padding=(16, 4),
        borderwidth=0, relief="flat",
    )
    style.map("Draft.TButton",
              background=[("active", "#4caf50"), ("pressed", "#388e3c")])

    style.configure(
        "Undo.TButton",
        background="#636366", foreground="white",
        font=FONT_BODY, padding=(12, 4),
        borderwidth=0, relief="flat",
    )
    style.map("Undo.TButton",
              background=[("active", "#7a7a7e"), ("pressed", "#515154")])

    style.configure(
        "Export.TButton",
        background=ACCENT_DARK, foreground="white",
        font=FONT_SMALL, padding=(10, 4),
        borderwidth=0, relief="flat",
    )
    style.map("Export.TButton",
              background=[("active", "#0277bd"), ("pressed", "#01579b")])

    style.configure(
        "Reset.TButton",
        background="#5c1a1a", foreground="white",
        font=FONT_SMALL, padding=(10, 4),
        borderwidth=0, relief="flat",
    )
    style.map("Reset.TButton",
              background=[("active", "#7a2020"), ("pressed", "#4a1010")])

    # ── Scrollbar ─────────────────────────────────────────────────────
    style.configure(
        "Vertical.TScrollbar",
        background=BG_PANEL,
        troughcolor=BG,
        borderwidth=0,
        arrowcolor=FG_DIM,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app = DraftApp()
    app.mainloop()
