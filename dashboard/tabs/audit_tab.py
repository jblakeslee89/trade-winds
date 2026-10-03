"""
audit_tab.py -- Roster Audit tab (Phase 4B).

Side-by-side view: YOUR ROSTER (left) vs BEST AVAILABLE (right).
Category standings bar at bottom. IL indicators in red.
Below-replacement players flagged visually.
"""

from __future__ import annotations

import sys
import json
import threading
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from tkinter import ttk

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT, BG_HOVER,
    BLUE, GOLD, RED, NAVY, WHITE,
    FG_PRIMARY, FG_DIM, FG_DISABLED,
    POSITIVE, NEGATIVE,
    FONT_HEADER, FONT_BODY, FONT_SMALL, FONT_MONO, FONT_SUBHEADER,
)
from dashboard.widgets.explainers import Legend, InfoButton
from league_config import current_year

# ── Explainer copy ──────────────────────────────────────────────────────────

_INFO_BODY = """\
What this tab does
• Compares your roster (left) with the best available CBS free agents (right), using blended full-season projections.

Columns
• Units: projected AYRL auction value. The league's 1,200-unit budget (12 teams x 100) is split across all roster-worthy players in proportion to projected value above replacement. 0 means below replacement level, no bid value.
• SGP (standings gain points): projected roto standings points added across the 10 categories, calibrated to AYRL history. Roughly, 1.0 SGP moves you up one point in one category.

Row colors
• Red: player is on the IL.
• Gold: active player valued below replacement. The best free agent at his position carries a higher unit value, so an upgrade is sitting on waivers.
• IL players are never flagged below replacement (you stash them, you don't burn the slot comparison on them).

Best Available (right)
• CBS free agents not on any roster, sorted by Units, filterable by position. Red means on IL.

Category bar (bottom)
• Your current league rank in each roto category.
• Green: strong (top quarter of the league).
• Red: weak (bottom third of the league).
• White: middle of the pack.
"""

# ── path helper ─────────────────────────────────────────────────────────────

def _ensure_move_evaluator_path():
    root = Path(__file__).parent.parent.parent
    me = str(root / "move_evaluator")
    if me not in sys.path:
        sys.path.insert(0, me)

# ── Treeview dark-theme styles ──────────────────────────────────────────────

def _style_audit_treeviews(style: ttk.Style):
    """Apply dark theme to audit treeviews."""
    for name in ("Roster.Treeview", "FA.Treeview"):
        style.configure(
            name,
            background=BG_PANEL,
            foreground=FG_PRIMARY,
            fieldbackground=BG_PANEL,
            rowheight=22,
            font=("SF Pro Text", 11),
            borderwidth=0,
        )
        style.configure(
            f"{name}.Heading",
            background=BG_MAIN,
            foreground=FG_DIM,
            font=("SF Pro Text", 10, "bold"),
            borderwidth=0,
            relief="flat",
        )
        style.map(
            name,
            background=[("selected", BG_HOVER)],
            foreground=[("selected", "white")],
        )

# ── Category label map ──────────────────────────────────────────────────────

_CAT_LABEL = {
    "avg": "AVG", "hr": "HR", "rbi": "RBI", "r": "R", "sb": "SB",
    "era": "ERA", "whip": "WHIP", "w": "W", "k": "K", "sv": "SV",
}

# ── Position normalization for below-replacement comparison ─────────────────

_POS_MAP = {
    "LF": "OF", "CF": "OF", "RF": "OF",
    "SP": "P", "RP": "P", "CL": "P",
    "CI": "1B",  # CI eligible for 1B/3B comparison
    "MI": "SS",  # MI eligible for 2B/SS comparison
}

def _normalize_pos(pos: str) -> str:
    """Map CBS position to a canonical group for replacement comparison."""
    return _POS_MAP.get(pos.upper().strip(), pos.upper().strip())


class AuditTab(ctk.CTkFrame):
    """Roster Audit: your roster vs best available free agents."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        _ensure_move_evaluator_path()
        self._fa_data: list[dict] = []
        self._roster_data: list[dict] = []
        self._replacement_values: dict[str, float] = {}
        self._build()

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self):
        # ── Header row ──────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=24, pady=(18, 0))

        ctk.CTkLabel(
            hdr, text="Roster Audit",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(side="left")

        # Controls (right side)
        ctrl = ctk.CTkFrame(hdr, fg_color="transparent")
        ctrl.pack(side="right")

        ctk.CTkLabel(
            ctrl, text="Season:", font=FONT_BODY, text_color=FG_DIM,
        ).pack(side="left", padx=(0, 4))

        self._year_var = ctk.StringVar(value=str(current_year()))
        self._year_entry = ctk.CTkEntry(
            ctrl, textvariable=self._year_var,
            width=55, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
        )
        self._year_entry.pack(side="left", padx=(0, 8))
        self._year_entry.bind("<Return>", lambda _e: self._run_load())

        self._load_btn = ctk.CTkButton(
            ctrl, text="Load", width=70, font=FONT_BODY,
            fg_color=BLUE, hover_color=BG_HOVER, text_color="white",
            command=self._run_load,
        )
        self._load_btn.pack(side="left", padx=(0, 6))

        self._refresh_btn = ctk.CTkButton(
            ctrl, text="Refresh Rosters", width=130, font=FONT_BODY,
            fg_color=NAVY, hover_color=BG_HOVER, text_color=FG_DIM,
            command=self._run_refresh_available,
        )
        self._refresh_btn.pack(side="left")

        InfoButton(
            ctrl, title="Roster Audit", body=_INFO_BODY,
        ).pack(side="left", padx=(8, 0))

        # Status
        self._status_var = ctk.StringVar(
            value="Click 'Load' to display roster data."
        )
        ctk.CTkLabel(
            self, textvariable=self._status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(anchor="w", padx=24, pady=(3, 6))

        # ── Body: side-by-side panels ───────────────────────────────────
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=(0, 0))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        style = ttk.Style(self)
        _style_audit_treeviews(style)

        # ── Left panel: YOUR ROSTER ─────────────────────────────────────
        left = ctk.CTkFrame(body, fg_color=BG_PANEL, corner_radius=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 6))
        left.rowconfigure(2, weight=1)   # hitters expand
        left.rowconfigure(4, weight=1)   # pitchers expand
        left.columnconfigure(0, weight=1)

        ctk.CTkLabel(
            left, text="YOUR ROSTER",
            font=FONT_SUBHEADER, text_color=BLUE, anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 2))

        # Hitters label
        ctk.CTkLabel(
            left, text="HITTERS",
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=10, pady=(4, 1))

        # Hitters treeview
        bat_cols = ("name", "pos", "il", "uval", "hr", "rbi", "r", "sb", "avg")
        bat_hdrs = [
            ("name", "Player", 140, "w"),
            ("pos",  "Pos",     36, "center"),
            ("il",   "IL",      26, "center"),
            ("uval", "Units",   42, "center"),
            ("hr",   "HR",      34, "center"),
            ("rbi",  "RBI",     34, "center"),
            ("r",    "R",       34, "center"),
            ("sb",   "SB",      34, "center"),
            ("avg",  "AVG",     48, "center"),
        ]
        bat_wrap = ctk.CTkFrame(left, fg_color="transparent")
        bat_wrap.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 4))
        bat_wrap.rowconfigure(0, weight=1)
        bat_wrap.columnconfigure(0, weight=1)

        self._bat_tree = ttk.Treeview(
            bat_wrap, columns=bat_cols, show="headings",
            height=8, selectmode="none", style="Roster.Treeview",
        )
        for c, h, w, anc in bat_hdrs:
            self._bat_tree.heading(c, text=h, anchor="w" if c == "name" else "center")
            self._bat_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._bat_tree.tag_configure("il", foreground=RED)
        self._bat_tree.tag_configure("below_repl", foreground=GOLD)
        self._bat_tree.tag_configure("il_below", foreground=RED)
        self._bat_tree.grid(row=0, column=0, sticky="nsew")

        bat_sb = ttk.Scrollbar(bat_wrap, orient="vertical", command=self._bat_tree.yview)
        self._bat_tree.configure(yscrollcommand=bat_sb.set)
        bat_sb.grid(row=0, column=1, sticky="ns")

        # Pitchers label
        ctk.CTkLabel(
            left, text="PITCHERS",
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).grid(row=3, column=0, sticky="w", padx=10, pady=(4, 1))

        # Pitchers treeview
        pit_cols = ("name", "pos", "il", "uval", "era", "whip", "w", "k", "sv")
        pit_hdrs = [
            ("name", "Player", 140, "w"),
            ("pos",  "Pos",     36, "center"),
            ("il",   "IL",      26, "center"),
            ("uval", "Units",   42, "center"),
            ("era",  "ERA",     44, "center"),
            ("whip", "WHIP",    48, "center"),
            ("w",    "W",       30, "center"),
            ("k",    "K",       34, "center"),
            ("sv",   "SV",      30, "center"),
        ]
        pit_wrap = ctk.CTkFrame(left, fg_color="transparent")
        pit_wrap.grid(row=4, column=0, sticky="nsew", padx=6, pady=(0, 6))
        pit_wrap.rowconfigure(0, weight=1)
        pit_wrap.columnconfigure(0, weight=1)

        self._pit_tree = ttk.Treeview(
            pit_wrap, columns=pit_cols, show="headings",
            height=7, selectmode="none", style="Roster.Treeview",
        )
        for c, h, w, anc in pit_hdrs:
            self._pit_tree.heading(c, text=h, anchor="w" if c == "name" else "center")
            self._pit_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._pit_tree.tag_configure("il", foreground=RED)
        self._pit_tree.tag_configure("below_repl", foreground=GOLD)
        self._pit_tree.tag_configure("il_below", foreground=RED)
        self._pit_tree.grid(row=0, column=0, sticky="nsew")

        pit_sb = ttk.Scrollbar(pit_wrap, orient="vertical", command=self._pit_tree.yview)
        self._pit_tree.configure(yscrollcommand=pit_sb.set)
        pit_sb.grid(row=0, column=1, sticky="ns")

        # Color key for both roster tables
        Legend(left, [
            (RED, "On IL"),
            (GOLD, "Below replacement (a free agent projects better)"),
        ]).grid(row=5, column=0, sticky="w", padx=10, pady=(0, 8))

        # ── Right panel: BEST AVAILABLE ─────────────────────────────────
        right = ctk.CTkFrame(body, fg_color=BG_PANEL, corner_radius=10)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 6))
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)

        # Header with position filter
        fa_hdr = ctk.CTkFrame(right, fg_color="transparent")
        fa_hdr.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 2))

        ctk.CTkLabel(
            fa_hdr, text="BEST AVAILABLE",
            font=FONT_SUBHEADER, text_color=BLUE, anchor="w",
        ).pack(side="left")

        # Position filter dropdown
        self._pos_filter_var = ctk.StringVar(value="All")
        pos_options = ["All", "C", "1B", "2B", "SS", "3B", "OF", "DH", "P"]
        self._pos_filter = ctk.CTkOptionMenu(
            fa_hdr, values=pos_options, variable=self._pos_filter_var,
            width=70, font=FONT_SMALL,
            fg_color=BG_INPUT, button_color=BG_HOVER,
            text_color=FG_PRIMARY, button_hover_color=BLUE,
            command=lambda _: self._filter_fa(),
        )
        self._pos_filter.pack(side="right")

        ctk.CTkLabel(
            fa_hdr, text="Pos:", font=FONT_SMALL, text_color=FG_DIM,
        ).pack(side="right", padx=(0, 4))

        # FA treeview
        fa_cols = ("name", "pos", "il", "uval", "sgp")
        fa_hdrs = [
            ("name", "Player",   160, "w"),
            ("pos",  "Pos",       40, "center"),
            ("il",   "IL",        26, "center"),
            ("uval", "Units",     48, "center"),
            ("sgp",  "SGP",       52, "center"),
        ]
        fa_wrap = ctk.CTkFrame(right, fg_color="transparent")
        fa_wrap.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 6))
        fa_wrap.rowconfigure(0, weight=1)
        fa_wrap.columnconfigure(0, weight=1)

        self._fa_tree = ttk.Treeview(
            fa_wrap, columns=fa_cols, show="headings",
            height=18, selectmode="none", style="FA.Treeview",
        )
        for c, h, w, anc in fa_hdrs:
            self._fa_tree.heading(c, text=h, anchor="w" if c == "name" else "center")
            self._fa_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._fa_tree.tag_configure("il", foreground=RED)
        self._fa_tree.grid(row=0, column=0, sticky="nsew")

        fa_sb = ttk.Scrollbar(fa_wrap, orient="vertical", command=self._fa_tree.yview)
        self._fa_tree.configure(yscrollcommand=fa_sb.set)
        fa_sb.grid(row=0, column=1, sticky="ns")

        # Color key for the FA table
        Legend(right, [
            (RED, "On IL"),
            (None, "Sorted by Units (AYRL auction value)"),
        ]).grid(row=2, column=0, sticky="w", padx=10, pady=(0, 8))

        # ── Category standings bar ──────────────────────────────────────
        self._cat_bar = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=8, height=44)
        self._cat_bar.pack(fill="x", padx=24, pady=(2, 4))
        self._cat_bar.pack_propagate(False)

        self._cat_badges: dict[str, ctk.CTkLabel] = {}
        cats_order = ["HR", "R", "RBI", "SB", "AVG", "W", "K", "SV", "ERA", "WHIP"]
        for cat_label in cats_order:
            badge = ctk.CTkLabel(
                self._cat_bar,
                text=f"{cat_label}: --",
                font=FONT_SMALL,
                text_color=FG_DIM,
                fg_color=BG_HOVER,
                corner_radius=6,
                width=72, height=28,
            )
            badge.pack(side="left", padx=3, pady=8)
            self._cat_badges[cat_label] = badge

        # Color key for the category badges
        Legend(self, [
            (None, "Your rank per category:"),
            (POSITIVE, "Strong (top quarter)"),
            (NEGATIVE, "Weak (bottom third)"),
        ]).pack(anchor="w", padx=24, pady=(0, 4))

        # ── Log strip ───────────────────────────────────────────────────
        self._output = ctk.CTkTextbox(
            self, font=FONT_MONO,
            fg_color=BG_PANEL, text_color=FG_DIM,
            border_width=0, corner_radius=0,
            wrap="word", state="disabled", height=50,
        )
        self._output.pack(fill="x", padx=24, pady=(0, 10))

    # ── Load logic ──────────────────────────────────────────────────────────

    def _run_load(self):
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            self._status_var.set("Invalid year.")
            return

        self._load_btn.configure(state="disabled")
        self._refresh_btn.configure(state="disabled")
        self._status_var.set(f"Loading {year} data...")
        self._set_output("")

        def worker():
            try:
                from roster import load_rosters, load_available_players
                from team_profile import load_profiles
                from projections import (
                    get_player_projection, get_blended_batting, get_blended_pitching,
                )
                from sgp_engine import (
                    compute_player_sgp, compute_all_unit_values,
                    load_or_compute_denominators,
                )
                from standings_context import MY_TEAM as _MY_TEAM

                rosters = load_rosters(year)
                profiles = load_profiles(year)
                denoms = load_or_compute_denominators()

                if not rosters:
                    self.after(0, lambda: self._on_error(
                        f"No roster data for {year}. "
                        "Use Data Refresh to fetch rosters from CBS."
                    ))
                    return

                # Find my team
                my_roster = None
                for team_name, players in rosters.items():
                    if team_name.lower().strip() == _MY_TEAM.lower().strip():
                        my_roster = players
                        break

                if my_roster is None:
                    self.after(0, lambda: self._on_error(
                        f"'{_MY_TEAM}' not found in {year} roster data. "
                        f"Teams found: {', '.join(rosters.keys())}"
                    ))
                    return

                # My team profile (for category standings)
                my_profile = None
                if profiles:
                    for team_name, profile in profiles.items():
                        if team_name.lower().strip() == _MY_TEAM.lower().strip():
                            my_profile = profile
                            break

                # Build proper unit values from the full projection pool
                batting_df = get_blended_batting()
                pitching_df = get_blended_pitching()
                all_uv = compute_all_unit_values(
                    batting_df, pitching_df, denoms, year=year,
                )

                # Build a lookup: normalized projection name -> unit_value
                from projections import _normalize_input_name
                uv_lookup: dict[str, float] = {}
                for _, row in all_uv.iterrows():
                    nm = _normalize_input_name(str(row.get("player_name", "")))
                    uv_lookup[nm] = row.get("unit_value", 0.0)

                # CBS strips suffixes like "Jr.", "Sr.", "II", "III" and
                # adds qualifiers like "(Batter)", "(Pitcher)" for dual
                # entities (Ohtani). Build a mapping from CBS name ->
                # projection name for unit value lookups and owned-player
                # exclusion.
                import re as _re
                def _resolve_name(cbs_name: str) -> str:
                    """Return the projection-pool name for a CBS roster name."""
                    norm = _normalize_input_name(cbs_name)
                    if norm in uv_lookup:
                        return norm
                    # Strip CBS parenthetical qualifiers: "(Batter)", "(Pitcher)"
                    bare = _re.sub(r"\s*\(.*?\)\s*$", "", cbs_name).strip()
                    bare_norm = _normalize_input_name(bare)
                    if bare_norm in uv_lookup:
                        return bare_norm
                    # CBS may have stripped Jr./Sr./II/III; use fuzzy lookup
                    proj = get_player_projection(bare)
                    if proj and "player_name" in proj:
                        return _normalize_input_name(proj["player_name"])
                    return norm

                # Set of all owned player names (projection-space) across all teams
                owned_names: set[str] = set()
                for team_players in rosters.values():
                    for p in team_players:
                        resolved = _resolve_name(p.get("player_name", ""))
                        owned_names.add(resolved)

                # Enrich roster with projections + SGP + unit value
                enriched_roster = []
                for p in my_roster:
                    name = p.get("player_name", "")
                    # Strip CBS parenthetical qualifiers for projection lookup
                    bare_name = _re.sub(r"\s*\(.*?\)\s*$", "", name).strip()
                    try:
                        proj = get_player_projection(bare_name) or {}
                    except Exception:
                        proj = {}
                    sgp = compute_player_sgp(proj, denoms) if proj else {}
                    total_sgp = sgp.get("total_sgp", 0.0)

                    # Use the projection name for display and lookup
                    proj_name = proj.get("player_name", name) if proj else name
                    norm = _normalize_input_name(proj_name)
                    unit_val = uv_lookup.get(norm, 0.0)

                    enriched_roster.append({
                        **p,
                        "player_name": proj_name,  # show projection name (with Jr., etc.)
                        "proj": proj, "sgp": sgp,
                        "total_sgp": total_sgp, "unit_value": unit_val,
                    })

                # Build available player list from the CBS available players
                # cache (matches the CBS "Available" filter). Enrich each
                # player with projections and unit values.
                from roster import load_available_players
                cbs_available = load_available_players(year) or []

                enriched_fa = []
                for p in cbs_available:
                    cbs_name = p.get("player_name", "")
                    bare = _re.sub(r"\s*\(.*?\)\s*$", "", cbs_name).strip()
                    try:
                        proj = get_player_projection(bare) or {}
                    except Exception:
                        proj = {}
                    proj_name = proj.get("player_name", cbs_name) if proj else cbs_name
                    norm = _normalize_input_name(proj_name)
                    # Skip players already on a roster
                    if norm in owned_names:
                        continue
                    uv = uv_lookup.get(norm, 0.0)
                    sgp = compute_player_sgp(proj, denoms) if proj else {}
                    total_sgp = sgp.get("total_sgp", 0.0)
                    enriched_fa.append({
                        "player_name": proj_name,
                        "position": p.get("position", proj.get("position", "")),
                        "mlb_team": p.get("mlb_team", proj.get("team", "")),
                        "on_il": p.get("on_il", False),
                        "proj": proj, "sgp": sgp,
                        "total_sgp": total_sgp,
                        "unit_value": uv,
                    })

                enriched_fa.sort(key=lambda x: x["unit_value"], reverse=True)

                # Compute replacement values per position (best FA at each pos)
                repl_vals: dict[str, float] = {}
                for fa in enriched_fa:
                    pos = _normalize_pos(fa.get("position", ""))
                    if pos and pos not in repl_vals:
                        repl_vals[pos] = fa["unit_value"]

                n_il = sum(1 for p in my_roster if p.get("on_il"))
                n_proj = sum(1 for p in enriched_roster if p["proj"])
                n_fa_val = sum(1 for p in enriched_fa if p["unit_value"] > 0)
                msg = (
                    f"Loaded {year}: {len(my_roster)} rostered, "
                    f"{len(enriched_fa)} CBS free agents ({n_fa_val} with value), "
                    f"{n_il} on IL, {n_proj} with projections."
                )

                self.after(0, lambda: self._on_done(
                    year, enriched_roster, enriched_fa,
                    my_profile, repl_vals, msg,
                ))

            except Exception as exc:
                import traceback
                traceback.print_exc()
                err = str(exc)
                self.after(0, lambda: self._on_error(f"Error: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _run_refresh_available(self):
        """Fetch rosters from CBS (to update owned/available lists) and reload."""
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            self._status_var.set("Invalid year.")
            return

        self._refresh_btn.configure(state="disabled")
        self._load_btn.configure(state="disabled")
        self._status_var.set("Logging in to CBS and fetching rosters...")

        def worker():
            try:
                import json as _json
                from pathlib import Path as _Path
                cfg_path = _Path.home() / ".ayrl_tool_config.json"
                if not cfg_path.exists():
                    self.after(0, lambda: self._on_error(
                        "No CBS credentials. Run setup first."
                    ))
                    return
                cfg = _json.load(open(cfg_path))
                cbs_user = cfg.get("username", "")
                cbs_pass = cfg.get("password", "")

                import sys
                ayrl_dir = str(_Path(__file__).parent.parent.parent / "ayrl_tool")
                if ayrl_dir not in sys.path:
                    sys.path.insert(0, ayrl_dir)
                from scraper import login
                session = login(cbs_user, cbs_pass)
                if session is None:
                    self.after(0, lambda: self._on_error(
                        "CBS login failed. Check credentials in ~/.ayrl_tool_config.json"
                    ))
                    return

                from roster import (
                    fetch_all_rosters, save_rosters,
                    fetch_available_players, save_available_players,
                )
                rosters = fetch_all_rosters(session, year)
                if rosters:
                    save_rosters(rosters, year)
                    total = sum(len(p) for p in rosters.values())
                    self.after(0, lambda: self._log(
                        f"Fetched {len(rosters)} teams, {total} players."
                    ))
                    # Also refresh available players list
                    self.after(0, lambda: self._status_var.set(
                        "Fetching available players from CBS..."
                    ))
                    avail = fetch_available_players(session, year)
                    if avail:
                        save_available_players(avail, year)
                        self.after(0, lambda: self._log(
                            f"Fetched {len(avail)} available free agents."
                        ))
                    self.after(0, self._run_load)
                else:
                    self.after(0, lambda: self._on_error(
                        "No roster data returned from CBS."
                    ))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_error(f"CBS fetch error: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_error(self, msg: str):
        self._load_btn.configure(state="normal")
        self._refresh_btn.configure(state="normal")
        self._status_var.set(msg)
        self._set_output(f"[!!] {msg}\n")

    def _on_done(self, year, roster, fa, profile, repl_vals, msg):
        self._load_btn.configure(state="normal")
        self._refresh_btn.configure(state="normal")
        self._status_var.set(msg)
        self._set_output(msg + "\n")

        self._roster_data = roster
        self._fa_data = fa
        self._replacement_values = repl_vals

        self._populate_roster(roster, repl_vals)
        self._populate_fa(fa)
        self._populate_categories(profile)

    # ── Populate helpers ────────────────────────────────────────────────────

    def _populate_roster(self, enriched: list, repl_vals: dict):
        for row in self._bat_tree.get_children():
            self._bat_tree.delete(row)
        for row in self._pit_tree.get_children():
            self._pit_tree.delete(row)

        # Sort: active first, then by unit value descending
        players = sorted(
            enriched,
            key=lambda p: (p.get("on_il", False), -p.get("unit_value", 0)),
        )

        for p in players:
            name = p.get("player_name", "?")
            pos = p.get("position", "")
            on_il = p.get("on_il", False)
            proj = p.get("proj") or {}
            unit_val = p.get("unit_value", 0)
            il_text = "IL" if on_il else ""

            # Check below replacement
            norm_pos = _normalize_pos(pos)
            repl_val = repl_vals.get(norm_pos, 0)
            below_repl = unit_val < repl_val and not on_il

            # Determine tags
            if on_il and below_repl:
                tag = ("il_below",)
            elif on_il:
                tag = ("il",)
            elif below_repl:
                tag = ("below_repl",)
            else:
                tag = ()

            has_batting = any(k in proj for k in ("hr", "rbi", "r", "sb", "avg", "pa"))
            has_pitching = any(k in proj for k in ("era", "whip", "w", "k", "sv", "ip"))
            is_pitcher = has_pitching and not has_batting

            val_str = f"{unit_val:.0f}" if unit_val > 0 else "0"

            if is_pitcher:
                era = proj.get("era")
                whip = proj.get("whip")
                w = proj.get("w")
                k = proj.get("k")
                sv = proj.get("sv")
                vals = (
                    name, pos, il_text, val_str,
                    f"{era:.2f}" if era is not None else "",
                    f"{whip:.2f}" if whip is not None else "",
                    f"{w:.0f}" if w is not None else "",
                    f"{k:.0f}" if k is not None else "",
                    f"{sv:.0f}" if sv is not None else "",
                )
                self._pit_tree.insert("", "end", values=vals, tags=tag)
            else:
                hr = proj.get("hr")
                rbi = proj.get("rbi")
                r = proj.get("r")
                sb = proj.get("sb")
                avg = proj.get("avg")
                vals = (
                    name, pos, il_text, val_str,
                    f"{hr:.0f}" if hr is not None else "",
                    f"{rbi:.0f}" if rbi is not None else "",
                    f"{r:.0f}" if r is not None else "",
                    f"{sb:.0f}" if sb is not None else "",
                    f"{avg:.3f}" if avg is not None else "",
                )
                self._bat_tree.insert("", "end", values=vals, tags=tag)

    def _populate_fa(self, fa_list: list):
        """Populate FA treeview (respects position filter)."""
        for row in self._fa_tree.get_children():
            self._fa_tree.delete(row)

        pos_filter = self._pos_filter_var.get()

        for p in fa_list:
            pos = p.get("position", "")
            if pos_filter != "All":
                norm = _normalize_pos(pos)
                if norm != pos_filter.upper() and pos.upper() != pos_filter.upper():
                    continue

            name = p.get("player_name", "?")
            on_il = p.get("on_il", False)
            unit_val = p.get("unit_value", 0)
            total_sgp = p.get("total_sgp", 0.0)
            il_text = "IL" if on_il else ""
            tag = ("il",) if on_il else ()

            vals = (
                name, pos, il_text,
                f"{unit_val:.0f}" if unit_val > 0 else "0",
                f"{total_sgp:.1f}",
            )
            self._fa_tree.insert("", "end", values=vals, tags=tag)

    def _filter_fa(self):
        """Re-filter FA list when position dropdown changes."""
        if self._fa_data:
            self._populate_fa(self._fa_data)

    def _populate_categories(self, profile):
        """Update the category standings badge bar."""
        from sgp_engine import BATTING_CATS, PITCHING_CATS

        label_to_key = {v: k for k, v in _CAT_LABEL.items()}

        for cat_label, badge in self._cat_badges.items():
            cat_key = label_to_key.get(cat_label)
            if profile is None or cat_key is None:
                badge.configure(text=f"{cat_label}: --", text_color=FG_DIM)
                continue

            cs = profile.categories.get(cat_key)
            if cs is None:
                badge.configure(text=f"{cat_label}: --", text_color=FG_DIM)
                continue

            rank = cs.rank
            n = cs.n_teams
            ordinal = _ordinal(rank)
            badge.configure(text=f"{cat_label}: {ordinal}")

            # Color by rank
            if cs.is_weak:
                badge.configure(text_color=NEGATIVE)
            elif cs.is_strong:
                badge.configure(text_color=POSITIVE)
            else:
                badge.configure(text_color=FG_PRIMARY)

    # ── Output helper ───────────────────────────────────────────────────────

    def _set_output(self, text: str):
        self._output.configure(state="normal")
        self._output.delete("0.0", "end")
        self._output.insert("end", text)
        self._output.configure(state="disabled")

    def _log(self, text: str):
        self._output.configure(state="normal")
        self._output.insert("end", text + "\n")
        self._output.configure(state="disabled")


def _ordinal(n: int) -> str:
    """Convert integer to ordinal string (1st, 2nd, 3rd, etc.)."""
    if 11 <= (n % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"
