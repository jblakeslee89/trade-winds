"""
draft_tab.py -- Draft Tool tab (Phase 5).

Pre-draft player rankings list for Ken to use at the auction.
Features:
  - Players sorted by blended unit value (SGP engine)
  - Position filter chips + sort selector + name search
  - Click a player to populate the bid recorder
  - Record each pick: team + bid amount; budget tracker updates live
  - Drafted players shown in a bottom panel
  - Export draft log to CSV / JSON saved to data/draft_log/draft_{year}.json
"""

from __future__ import annotations

import csv
import json
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from tkinter import ttk, filedialog, messagebox

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT, BG_HOVER,
    BLUE, GOLD, RED, NAVY,
    FG_PRIMARY, FG_DIM,
    POSITIVE, NEGATIVE,
    FONT_HEADER, FONT_BODY, FONT_SMALL, FONT_MONO, FONT_SUBHEADER,
)
from dashboard.widgets.explainers import Legend, InfoButton

# ── Project paths ─────────────────────────────────────────────────────────────

_ROOT = Path(__file__).parent.parent.parent
_ME_DIR = _ROOT / "move_evaluator"
_DRAFT_LOG_DIR = _ME_DIR / "data" / "draft_log"


def _ensure_me_path():
    p = str(_ME_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)

# ── Teams ─────────────────────────────────────────────────────────────────────

TEAMS = [
    "Big Reds Roids", "Bombers", "Boulders", "Gems", "Globetrotters",
    "Hanover Shoes", "Lancers", "Legacy", "OGs", "Stompers",
    "Trade Winds", "Yankees",
]
UNITS_PER_TEAM = 100

# ── Position groupings ────────────────────────────────────────────────────────

_POS_FILTERS = ["ALL", "C", "1B", "2B", "3B", "SS", "OF", "SP", "RP"]
_PIT_POSITIONS = {"SP", "RP", "P"}

# ── Explainer copy ────────────────────────────────────────────────────────────

_DRAFT_INFO = """\
UV (Unit Value)

• The model's auction price for a player, in draft units. Each team has a 100-unit budget in this tracker, so the 12-team league has 1,200 units to spend.
• Built from SGP (standings gain points): projected stats are converted into expected roto standings points using category spreads calibrated to AYRL history, then priced against replacement level. Any rosterable player is floored at 1 unit.
• Projections are a blend of ATC (45%), Steamer (35%), and ZiPS (20%).

Mkt and vs Mkt

• Mkt: the same projections priced with generic 12-team market category spreads instead of AYRL's own.
• vs Mkt: UV minus Mkt. Positive means the player is worth more in AYRL than in a standard league (a target); negative means the open market likely pays more than his AYRL value.

Row colors (rankings table)

• Gold: UV of 20 or more (top values).
• Light blue: pitchers.  White: batters.

Budget tracker

• Spent and Left track each team against the 100-unit budget. Trade Winds (your team) is gold.

Drafted panel

• +/- is bid minus UV. Red: paid more than 3 units over the model price. Green: more than 3 units under (a bargain). Gray: within 3 units of the model price.
• Each pick's UV and SGP are saved in the draft log and included in the CSV export.
"""

# ── Treeview style ────────────────────────────────────────────────────────────

def _style_draft_treeview(style: ttk.Style):
    style.configure(
        "Draft.Treeview",
        background=BG_PANEL, foreground=FG_PRIMARY,
        fieldbackground=BG_PANEL, rowheight=22,
        font=("SF Pro Text", 11), borderwidth=0,
    )
    style.configure(
        "Draft.Treeview.Heading",
        background=BG_MAIN, foreground=FG_DIM,
        font=("SF Pro Text", 10, "bold"),
        borderwidth=0, relief="flat",
    )
    style.map(
        "Draft.Treeview",
        background=[("selected", BG_HOVER)],
        foreground=[("selected", GOLD)],
    )


# ── Draft log I/O ─────────────────────────────────────────────────────────────

def _log_path(year: int) -> Path:
    _DRAFT_LOG_DIR.mkdir(parents=True, exist_ok=True)
    return _DRAFT_LOG_DIR / f"draft_{year}.json"


def _load_draft_log(year: int) -> dict:
    p = _log_path(year)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except Exception:
            pass
    return {"year": year, "picks": [], "budget": {}}


def _save_draft_log(year: int, log: dict):
    _log_path(year).write_text(json.dumps(log, indent=2))


# ── Position helpers ──────────────────────────────────────────────────────────

def _is_pitcher(pos: str) -> bool:
    """Return True if the position string indicates a pitcher."""
    if not pos:
        return False
    primary = pos.split("/")[0].strip().upper()
    return primary in _PIT_POSITIONS


def _pos_matches(pos: str, filt: str) -> bool:
    """Return True if player position matches the active filter chip."""
    if filt == "ALL":
        return True
    parts = [p.strip().upper() for p in pos.replace(",", "/").split("/")]
    return filt.upper() in parts


# ─────────────────────────────────────────────────────────────────────────────

class DraftTab(ctk.CTkFrame):
    """Draft Tool — player rankings, bid recorder, budget tracker."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        _ensure_me_path()
        self._year: int = 2026
        self._all_players: list[dict] = []   # full ranked list (loaded once)
        self._visible: list[dict] = []        # current filtered+sorted subset
        self._log: dict = {}                   # draft_YYYY.json in memory
        self._selected_player: Optional[dict] = None
        self._pos_filter: str = "ALL"
        self._sort_col: str = "uv"    # active sort column key
        self._sort_asc: bool = False   # False = high→low (default for most stats)
        self._search_str: str = ""
        self._build()

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build(self):
        style = ttk.Style(self)
        _style_draft_treeview(style)

        # ── Header row ────────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=30, pady=(22, 0))

        ctk.CTkLabel(
            hdr, text="Draft Tool",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(side="left")

        InfoButton(hdr, "Draft Tool", _DRAFT_INFO).pack(side="left", padx=(12, 0))

        ctrl = ctk.CTkFrame(hdr, fg_color="transparent")
        ctrl.pack(side="right")

        ctk.CTkLabel(ctrl, text="Season:", font=FONT_BODY, text_color=FG_DIM).pack(side="left", padx=(0, 6))
        self._year_var = ctk.StringVar(value="2026")
        ctk.CTkEntry(
            ctrl, textvariable=self._year_var, width=60, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
        ).pack(side="left", padx=(0, 10))

        self._load_btn = ctk.CTkButton(
            ctrl, text="Load Rankings",
            width=130, font=FONT_BODY,
            fg_color=BLUE, hover_color=BG_HOVER, text_color="white",
            command=self._run_load,
        )
        self._load_btn.pack(side="left")

        # ── Status label ──────────────────────────────────────────────────
        self._status_var = ctk.StringVar(value="Click 'Load Rankings' to compute unit values.")
        ctk.CTkLabel(
            self, textvariable=self._status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(anchor="w", padx=30, pady=(4, 2))

        # ── UV explanation ────────────────────────────────────────────────
        ctk.CTkLabel(
            self,
            text=(
                "UV (Unit Value) = what a player is projected to be worth at auction, "
                "out of each team's 100-unit draft budget.  "
                "Separate from in-season FAAB (also 100 units/team) "
                "and transaction deposit fees ($25 adds, $5 IL, etc.)."
            ),
            font=FONT_SMALL, text_color=FG_DIM, anchor="w", wraplength=900,
        ).pack(anchor="w", padx=30, pady=(0, 6))

        # ── Filter / sort / search bar ────────────────────────────────────
        filter_bar = ctk.CTkFrame(self, fg_color="transparent")
        filter_bar.pack(fill="x", padx=30, pady=(0, 8))

        self._pos_btns: dict[str, ctk.CTkButton] = {}
        for pos in _POS_FILTERS:
            btn = ctk.CTkButton(
                filter_bar, text=pos,
                width=44, height=26, font=FONT_SMALL,
                corner_radius=6,
                fg_color=BLUE if pos == "ALL" else BG_PANEL,
                hover_color=BG_HOVER,
                text_color=FG_PRIMARY,
                command=lambda p=pos: self._set_pos_filter(p),
            )
            btn.pack(side="left", padx=(0, 4))
            self._pos_btns[pos] = btn

        ctk.CTkLabel(filter_bar, text="Search:", font=FONT_SMALL, text_color=FG_DIM).pack(side="left", padx=(16, 6))
        self._search_var = ctk.StringVar()
        self._search_var.trace_add("write", lambda *_: self._apply_filter())
        ctk.CTkEntry(
            filter_bar, textvariable=self._search_var,
            width=180, font=FONT_SMALL,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
            placeholder_text="player name...",
        ).pack(side="left")

        # ── Main treeview (available players) ────────────────────────────
        tv_frame = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=10)
        tv_frame.pack(fill="both", expand=True, padx=30, pady=(0, 8))

        main_cols = (
            "rank", "name", "pos", "team",
            "uv", "mkt_uv", "gap",
            "hr", "rbi", "r", "sb", "avg",
            "era", "whip", "w", "k", "sv",
        )
        self._main_tree = ttk.Treeview(
            tv_frame, columns=main_cols, show="headings",
            selectmode="browse", style="Draft.Treeview",
        )
        main_hdrs = [
            ("rank",   "#",       30, "center"),
            ("name",   "Player", 165, "w"),
            ("pos",    "Pos",     42, "center"),
            ("team",   "Team",    48, "center"),
            ("uv",     "UV",      44, "center"),
            ("mkt_uv", "Mkt",     44, "center"),
            ("gap",    "vs Mkt",  54, "center"),
            ("hr",     "HR",      38, "center"),
            ("rbi",    "RBI",     40, "center"),
            ("r",      "R",       36, "center"),
            ("sb",     "SB",      38, "center"),
            ("avg",    "AVG",     52, "center"),
            ("era",    "ERA",     48, "center"),
            ("whip",   "WHIP",    54, "center"),
            ("w",      "W",       34, "center"),
            ("k",      "K",       40, "center"),
            ("sv",     "SV",      38, "center"),
        ]
        _sortable_cols = {
            "uv", "mkt_uv", "gap",
            "hr", "rbi", "r", "sb", "avg",
            "era", "whip", "w", "k", "sv",
        }
        for c, h, w, anc in main_hdrs:
            if c in _sortable_cols:
                self._main_tree.heading(
                    c, text=h,
                    anchor="w" if c == "name" else "center",
                    command=lambda col=c: self._col_sort(col),
                )
            else:
                self._main_tree.heading(c, text=h, anchor="w" if c == "name" else "center")
            self._main_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._update_sort_headings()  # show initial ▼ on UV

        self._main_tree.tag_configure("bat",      foreground=FG_PRIMARY)
        self._main_tree.tag_configure("pit",      foreground="#A8C4FF")
        self._main_tree.tag_configure("topvalue", foreground=GOLD)

        vsb = ttk.Scrollbar(tv_frame, orient="vertical", command=self._main_tree.yview)
        self._main_tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        Legend(tv_frame, [
            (GOLD, "UV 20+ (top value)"),
            ("#A8C4FF", "Pitcher"),
            (None, "White: batter"),
        ]).pack(side="bottom", anchor="w", padx=8, pady=(0, 6))
        self._main_tree.pack(fill="both", expand=True, padx=4, pady=4)
        self._main_tree.bind("<<TreeviewSelect>>", self._on_player_select)

        # ── Bottom section: bid recorder + budget tracker ─────────────────
        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.pack(fill="x", padx=30, pady=(0, 4))
        bottom.columnconfigure(0, weight=0, minsize=310)
        bottom.columnconfigure(1, weight=1)

        self._build_bid_recorder(bottom)
        self._build_budget_tracker(bottom)

        # ── Drafted players strip ─────────────────────────────────────────
        self._build_drafted_panel()

    def _build_bid_recorder(self, parent):
        card = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=10)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 10), pady=0)

        ctk.CTkLabel(
            card, text="RECORD BID",
            font=FONT_SMALL, text_color=BLUE, anchor="w",
        ).pack(anchor="w", padx=12, pady=(10, 2))

        self._selected_label = ctk.CTkLabel(
            card, text="— select a player —",
            font=FONT_BODY, text_color=FG_DIM, anchor="w",
        )
        self._selected_label.pack(anchor="w", padx=12, pady=(0, 8))

        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="x", padx=12, pady=(0, 10))

        ctk.CTkLabel(
            form, text="Team:", font=FONT_SMALL, text_color=FG_DIM,
            width=44, anchor="w",
        ).grid(row=0, column=0, sticky="w", pady=4)
        self._bid_team_var = ctk.StringVar(value=TEAMS[0])
        ctk.CTkComboBox(
            form, variable=self._bid_team_var,
            values=TEAMS, width=180, font=FONT_SMALL,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
            button_color=BG_HOVER, dropdown_fg_color=BG_PANEL, dropdown_text_color=FG_PRIMARY,
        ).grid(row=0, column=1, sticky="w", padx=(0, 8), pady=4)

        ctk.CTkLabel(
            form, text="Bid:", font=FONT_SMALL, text_color=FG_DIM,
            width=44, anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=4)
        self._bid_amount_var = ctk.StringVar()
        bid_entry = ctk.CTkEntry(
            form, textvariable=self._bid_amount_var,
            width=70, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
            placeholder_text="units",
        )
        bid_entry.grid(row=1, column=1, sticky="w", padx=(0, 8), pady=4)
        bid_entry.bind("<Return>", lambda _e: self._draft_player())

        self._draft_btn = ctk.CTkButton(
            card, text="Draft Player",
            width=200, height=34, font=FONT_BODY,
            fg_color=GOLD, hover_color=BG_HOVER, text_color=NAVY,
            command=self._draft_player,
        )
        self._draft_btn.pack(padx=12, pady=(0, 12))

    def _build_budget_tracker(self, parent):
        card = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=10)
        card.grid(row=0, column=1, sticky="nsew", pady=0)

        ctk.CTkLabel(
            card, text="BUDGET TRACKER",
            font=FONT_SMALL, text_color=BLUE, anchor="w",
        ).pack(anchor="w", padx=12, pady=(10, 4))

        budget_cols = ("team_name", "spent", "left", "picks")
        self._budget_tree = ttk.Treeview(
            card, columns=budget_cols, show="headings",
            height=min(len(TEAMS), 7), selectmode="none", style="Draft.Treeview",
        )
        self._budget_tree.heading("team_name", text="Team",  anchor="w")
        self._budget_tree.heading("spent",     text="Spent", anchor="center")
        self._budget_tree.heading("left",      text="Left",  anchor="center")
        self._budget_tree.heading("picks",     text="Picks", anchor="center")
        self._budget_tree.column("team_name", width=160, anchor="w",      stretch=True)
        self._budget_tree.column("spent",     width=55,  anchor="center", stretch=False)
        self._budget_tree.column("left",      width=55,  anchor="center", stretch=False)
        self._budget_tree.column("picks",     width=48,  anchor="center", stretch=False)
        self._budget_tree.tag_configure("mytm", foreground=GOLD)
        Legend(card, [
            (GOLD, "Trade Winds (my team)"),
        ]).pack(side="bottom", anchor="w", padx=12, pady=(0, 8))
        self._budget_tree.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self._refresh_budget_tree()

    def _build_drafted_panel(self):
        dp = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=10)
        dp.pack(fill="x", padx=30, pady=(0, 12))

        hdr_row = ctk.CTkFrame(dp, fg_color="transparent")
        hdr_row.pack(fill="x", padx=12, pady=(8, 4))
        self._drafted_label = ctk.CTkLabel(
            hdr_row, text="DRAFTED  (0 picks)",
            font=FONT_SMALL, text_color=BLUE, anchor="w",
        )
        self._drafted_label.pack(side="left")

        ctk.CTkButton(
            hdr_row, text="Export CSV",
            width=100, height=24, font=FONT_SMALL,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_DIM,
            command=self._export_csv,
        ).pack(side="right")

        ctk.CTkButton(
            hdr_row, text="Undo Selected",
            width=110, height=24, font=FONT_SMALL,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_DIM,
            command=self._undo_selected,
        ).pack(side="right", padx=(0, 6))

        dcols = ("pick", "name", "pos", "by", "bid", "uv", "diff")
        self._drafted_tree = ttk.Treeview(
            dp, columns=dcols, show="headings",
            height=5, selectmode="browse", style="Draft.Treeview",
        )
        drafted_hdrs = [
            ("pick", "#",          32, "center"),
            ("name", "Player",    165, "w"),
            ("pos",  "Pos",        44, "center"),
            ("by",   "Drafted By", 130, "w"),
            ("bid",  "Bid",        46, "center"),
            ("uv",   "UV",         46, "center"),
            ("diff", "+/−",        52, "center"),
        ]
        for c, h, w, anc in drafted_hdrs:
            self._drafted_tree.heading(c, text=h, anchor="w" if c in ("name", "by") else "center")
            self._drafted_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._drafted_tree.tag_configure("over",  foreground=NEGATIVE)
        self._drafted_tree.tag_configure("under", foreground=POSITIVE)
        self._drafted_tree.tag_configure("fair",  foreground=FG_DIM)
        self._drafted_tree.pack(fill="x", padx=8, pady=(0, 4))
        Legend(dp, [
            (NEGATIVE, "Bid >3 over UV"),
            (POSITIVE, "Bid >3 under UV"),
            (None, "Gray: within 3 of UV"),
        ]).pack(anchor="w", padx=12, pady=(0, 8))

    # ── Load rankings ─────────────────────────────────────────────────────────

    def _run_load(self):
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            self._status_var.set("Invalid year.")
            return
        self._year = year
        self._load_btn.configure(state="disabled")
        self._status_var.set("Loading projections and computing unit values...")

        def worker():
            try:
                from projections import get_blended_batting, get_blended_pitching
                from sgp_engine import (
                    compute_all_unit_values, load_or_compute_denominators,
                    GENERIC_MARKET_DENOMINATORS,
                )

                batting  = get_blended_batting()
                pitching = get_blended_pitching()
                if batting.empty and pitching.empty:
                    self.after(0, lambda: self._on_load_error(
                        "No projection data found. Import CSVs via Data Refresh first."
                    ))
                    return

                # AYRL-calibrated unit values
                denoms = load_or_compute_denominators()
                uv_df  = compute_all_unit_values(batting, pitching, denoms, year=year)

                # Generic market unit values (same projections, different denominators)
                mkt_df = compute_all_unit_values(batting, pitching, GENERIC_MARKET_DENOMINATORS, year=year)
                mkt_uv_lookup: dict[str, float] = {}
                for _, row in mkt_df.iterrows():
                    mkt_uv_lookup[str(row.get("player_name", ""))] = round(float(row.get("unit_value", 0.0)), 1)

                # Build per-player stat lookup from original projections
                bat_stats: dict[str, dict] = {}
                if not batting.empty:
                    for _, row in batting.iterrows():
                        name = row.get("player_name", "")
                        if name:
                            bat_stats[name] = row.to_dict()

                pit_stats: dict[str, dict] = {}
                if not pitching.empty:
                    for _, row in pitching.iterrows():
                        name = row.get("player_name", "")
                        if name:
                            pit_stats[name] = row.to_dict()

                # Combine uv_df rows with stat lines
                players = []
                for _, row in uv_df.iterrows():
                    name     = row.get("player_name", "?")
                    side     = row.get("side", "batting")
                    uv       = row.get("unit_value", 0.0)
                    sgp      = row.get("total_sgp",  0.0)
                    mkt_uv   = mkt_uv_lookup.get(name, 0.0)

                    stats = bat_stats.get(name, {}) if side == "batting" else pit_stats.get(name, {})
                    pos   = str(stats.get("position", ""))
                    team  = str(stats.get("team", ""))

                    ayrl_uv = round(float(uv), 1)
                    p: dict = {
                        "player_name": name,
                        "side":        side,
                        "pos":         pos,
                        "team":        team,
                        "uv":          ayrl_uv,
                        "mkt_uv":      mkt_uv,
                        "gap":         round(ayrl_uv - mkt_uv, 1),
                        "total_sgp":   round(float(sgp), 2),
                    }
                    if side == "batting":
                        for k in ("pa", "hr", "rbi", "r", "sb", "avg"):
                            p[k] = stats.get(k)
                    else:
                        for k in ("ip", "era", "whip", "w", "k", "sv"):
                            p[k] = stats.get(k)
                    players.append(p)

                # Load any existing draft log
                log = _load_draft_log(year)
                self.after(0, lambda: self._on_load_done(players, log))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_load_error(f"Error: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_load_error(self, msg: str):
        self._load_btn.configure(state="normal")
        self._status_var.set(msg)

    def _on_load_done(self, players: list[dict], log: dict):
        self._log = log
        self._load_btn.configure(state="normal")

        # Remove already-drafted players from available list, keyed on
        # (name, side) so the undrafted half of a two-way player (e.g.
        # Ohtani) stays available. Legacy picks without a side claim
        # every side of that name (falling back to the position string).
        drafted_pairs: set[tuple[str, str]] = set()
        drafted_all_sides: set[str] = set()
        for pk in log.get("picks", []):
            side = pk.get("side") or ""
            if not side and _is_pitcher(pk.get("position", "")):
                side = "pitching"
            elif not side and pk.get("position"):
                side = "batting"
            if side:
                drafted_pairs.add((pk["player_name"], side))
            else:
                drafted_all_sides.add(pk["player_name"])
        self._all_players = [
            p for p in players
            if p["player_name"] not in drafted_all_sides
            and (p["player_name"], p.get("side", "batting")) not in drafted_pairs
        ]

        # Rebuild drafted list in UI
        for row in self._drafted_tree.get_children():
            self._drafted_tree.delete(row)
        for i, pick in enumerate(log.get("picks", []), 1):
            self._insert_drafted_row(i, pick)
        self._refresh_budget_from_log()
        self._apply_filter()

        n  = len(players)
        nd = len(log.get("picks", []))
        uv_hi = players[0]["uv"] if players else 0
        uv_lo = players[-1]["uv"] if players else 0
        self._status_var.set(
            f"Loaded {n} players  (UV range: {uv_lo:.0f}–{uv_hi:.0f} units)"
            + (f"  |  {nd} picks already recorded." if nd else ".")
        )
        pick_num = len(log.get("picks", []))
        self._drafted_label.configure(text=f"DRAFTED  ({pick_num} picks)")

    # ── Filtering / sorting ───────────────────────────────────────────────────

    def _set_pos_filter(self, pos: str):
        self._pos_filter = pos
        for p, btn in self._pos_btns.items():
            btn.configure(fg_color=BLUE if p == pos else BG_PANEL)
        self._apply_filter()

    def _col_sort(self, col: str):
        """Called when a sortable column heading is clicked."""
        _asc_defaults = {"era", "whip"}   # lower is better for these; all others default high→low
        if col == self._sort_col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = col
            self._sort_asc = col in _asc_defaults
        self._update_sort_headings()
        self._apply_filter()

    def _update_sort_headings(self):
        """Refresh column heading text to show ▲/▼ on the active sort column."""
        _col_labels = {
            "uv": "UV", "mkt_uv": "Mkt", "gap": "vs Mkt",
            "hr": "HR", "rbi": "RBI", "r": "R", "sb": "SB",
            "avg": "AVG", "era": "ERA", "whip": "WHIP", "w": "W", "k": "K", "sv": "SV",
        }
        for col, label in _col_labels.items():
            if col == self._sort_col:
                arrow = "▲" if self._sort_asc else "▼"
                self._main_tree.heading(col, text=f"{label}{arrow}")
            else:
                self._main_tree.heading(col, text=label)

    def _apply_filter(self):
        pos_filt = self._pos_filter
        search   = self._search_var.get().strip().lower()

        players = self._all_players

        # Position filter
        if pos_filt != "ALL":
            players = [p for p in players if _pos_matches(p.get("pos", ""), pos_filt)]

        # Search filter
        if search:
            players = [p for p in players if search in p.get("player_name", "").lower()]

        # Sort — None/missing values always go to the end
        col = self._sort_col
        asc = self._sort_asc

        def _sort_key(p):
            v = p.get(col)
            if v is None:
                return (1, 0.0)
            try:
                return (0, float(v))
            except (TypeError, ValueError):
                return (1, 0.0)

        players = sorted(players, key=_sort_key, reverse=not asc)

        self._visible = players
        self._refresh_main_tree()

    def _refresh_main_tree(self):
        tree = self._main_tree
        for row in tree.get_children():
            tree.delete(row)

        def _fmt(v, fmt="{}"):
            if v is None:
                return "—"
            try:
                return fmt.format(v)
            except Exception:
                return str(v)

        def _fmt_gap(v):
            """Format gap with sign prefix: +4.1, -2.3, or — for missing."""
            if v is None:
                return "—"
            try:
                return f"{float(v):+.1f}"
            except (TypeError, ValueError):
                return "—"

        for i, p in enumerate(self._visible, 1):
            side   = p.get("side", "batting")
            uv     = p.get("uv", 0)
            mkt_uv = p.get("mkt_uv")
            gap    = p.get("gap")
            tag    = "topvalue" if uv >= 20 else ("pit" if side == "pitching" else "bat")

            if side == "batting":
                vals = (
                    i,
                    p.get("player_name", "?"),
                    p.get("pos", ""),
                    p.get("team", ""),
                    _fmt(uv),
                    _fmt(mkt_uv),
                    _fmt_gap(gap),
                    _fmt(p.get("hr")),
                    _fmt(p.get("rbi")),
                    _fmt(p.get("r")),
                    _fmt(p.get("sb")),
                    _fmt(p.get("avg"), "{:.3f}"),
                    "—", "—", "—", "—", "—",
                )
            else:
                vals = (
                    i,
                    p.get("player_name", "?"),
                    p.get("pos", ""),
                    p.get("team", ""),
                    _fmt(uv),
                    _fmt(mkt_uv),
                    _fmt_gap(gap),
                    "—", "—", "—", "—", "—",
                    _fmt(p.get("era"),  "{:.2f}"),
                    _fmt(p.get("whip"), "{:.2f}"),
                    _fmt(p.get("w")),
                    _fmt(p.get("k")),
                    _fmt(p.get("sv")),
                )
            tree.insert("", "end", values=vals, tags=(tag,))

    # ── Player selection ──────────────────────────────────────────────────────

    def _on_player_select(self, _event=None):
        sel = self._main_tree.selection()
        if not sel:
            return
        iid = sel[0]
        idx = self._main_tree.index(iid)
        if idx < len(self._visible):
            p = self._visible[idx]
            self._selected_player = p
            uv = p.get("uv", 0)
            self._selected_label.configure(
                text=f"{p['player_name']}  ({p.get('pos', '?')})  —  {uv} UV",
                text_color=GOLD,
            )

    # ── Draft action ──────────────────────────────────────────────────────────

    def _draft_player(self):
        if self._selected_player is None:
            messagebox.showwarning("No selection", "Select a player from the list first.")
            return
        team = self._bid_team_var.get().strip()
        try:
            bid = int(self._bid_amount_var.get().strip())
            if bid < 1:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Invalid bid", "Enter a positive integer bid amount.")
            return

        p = self._selected_player
        pick = {
            "player_name": p["player_name"],
            "position":    p.get("pos", ""),
            "side":        p.get("side", "batting"),
            "team_name":   team,
            "bid":         bid,
            "unit_value":  p.get("uv", 0),
            "total_sgp":   p.get("total_sgp", 0),
            "timestamp":   datetime.now().isoformat(timespec="seconds"),
        }

        if "picks" not in self._log:
            self._log["picks"] = []
        self._log["picks"].append(pick)
        _save_draft_log(self._year, self._log)

        # Remove only the drafted (name, side) row, so the other half of a
        # two-way player stays available
        self._all_players = [
            pl for pl in self._all_players
            if not (
                pl["player_name"] == p["player_name"]
                and pl.get("side", "batting") == p.get("side", "batting")
            )
        ]
        self._selected_player = None
        self._selected_label.configure(text="— select a player —", text_color=FG_DIM)
        self._bid_amount_var.set("")

        pick_num = len(self._log["picks"])
        self._insert_drafted_row(pick_num, pick)
        self._refresh_budget_from_log()
        self._apply_filter()
        self._drafted_label.configure(text=f"DRAFTED  ({pick_num} picks)")

    def _insert_drafted_row(self, pick_num: int, pick: dict):
        uv  = pick.get("unit_value", 0)
        bid = pick.get("bid", 0)
        diff = bid - uv
        diff_str = f"{diff:+.0f}"
        tag = "over" if diff > 3 else ("under" if diff < -3 else "fair")
        self._drafted_tree.insert("", "end", values=(
            pick_num,
            pick.get("player_name", "?"),
            pick.get("position", ""),
            pick.get("team_name", ""),
            bid,
            f"{uv:.0f}",
            diff_str,
        ), tags=(tag,))
        children = self._drafted_tree.get_children()
        if children:
            self._drafted_tree.see(children[-1])

    # ── Budget tracker ────────────────────────────────────────────────────────

    def _refresh_budget_from_log(self):
        picks = self._log.get("picks", [])
        spent: dict[str, int] = {}
        pick_counts: dict[str, int] = {}
        for pick in picks:
            t = pick.get("team_name", "")
            spent[t]       = spent.get(t, 0) + pick.get("bid", 0)
            pick_counts[t] = pick_counts.get(t, 0) + 1
        self._budgets     = spent
        self._pick_counts = pick_counts
        self._refresh_budget_tree()

    def _refresh_budget_tree(self):
        tree = self._budget_tree
        for row in tree.get_children():
            tree.delete(row)
        budgets     = getattr(self, "_budgets",     {})
        pick_counts = getattr(self, "_pick_counts", {})
        for team in TEAMS:
            spent = budgets.get(team, 0)
            left  = UNITS_PER_TEAM - spent
            picks = pick_counts.get(team, 0)
            tag   = ("mytm",) if team == "Trade Winds" else ()
            tree.insert("", "end", values=(team, spent, left, picks), tags=tag)

    # ── Undo ─────────────────────────────────────────────────────────────────

    def _undo_selected(self):
        """Remove the selected pick from the drafted panel (or last pick if none selected)."""
        picks = self._log.get("picks", [])
        if not picks:
            return

        # Figure out which pick to remove
        sel = self._drafted_tree.selection()
        if sel:
            children = list(self._drafted_tree.get_children())
            idx = children.index(sel[0])
        else:
            idx = len(picks) - 1  # fallback: last pick

        if idx < 0 or idx >= len(picks):
            return

        removed = picks.pop(idx)
        _save_draft_log(self._year, self._log)

        # Rebuild the entire drafted tree (row numbers shift after mid-list removal)
        for row in self._drafted_tree.get_children():
            self._drafted_tree.delete(row)
        for i, pick in enumerate(picks, 1):
            self._insert_drafted_row(i, pick)

        self._refresh_budget_from_log()
        pick_num = len(picks)
        self._drafted_label.configure(text=f"DRAFTED  ({pick_num} picks)")
        self._status_var.set(
            f"Removed pick: {removed['player_name']} "
            f"(drafted by {removed['team_name']} for {removed['bid']} units). "
            f"Reload Rankings to restore player to available list."
        )

    # ── Export ────────────────────────────────────────────────────────────────

    def _export_csv(self):
        picks = self._log.get("picks", [])
        if not picks:
            messagebox.showinfo("No picks", "No picks have been recorded yet.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialfile=f"draft_{self._year}.csv",
            title="Export Draft Log",
        )
        if not path:
            return
        fields = ["player_name", "position", "side", "team_name", "bid",
                  "unit_value", "total_sgp", "timestamp"]
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(picks)
        self._status_var.set(f"Exported {len(picks)} picks to {Path(path).name}")
