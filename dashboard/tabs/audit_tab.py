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

        self._year_var = ctk.StringVar(value="2026")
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
            ctrl, text="Refresh Available", width=130, font=FONT_BODY,
            fg_color=NAVY, hover_color=BG_HOVER, text_color=FG_DIM,
            command=self._run_refresh_available,
        )
        self._refresh_btn.pack(side="left")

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
            ("uval", "$Val",    42, "center"),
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
        self._bat_tree.tag_configure("below_repl", foreground=NEGATIVE)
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
            ("uval", "$Val",    42, "center"),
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
        self._pit_tree.tag_configure("below_repl", foreground=NEGATIVE)
        self._pit_tree.tag_configure("il_below", foreground=RED)
        self._pit_tree.grid(row=0, column=0, sticky="nsew")

        pit_sb = ttk.Scrollbar(pit_wrap, orient="vertical", command=self._pit_tree.yview)
        self._pit_tree.configure(yscrollcommand=pit_sb.set)
        pit_sb.grid(row=0, column=1, sticky="ns")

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
            ("uval", "$Val",      48, "center"),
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
                from projections import get_player_projection
                from sgp_engine import compute_player_sgp, load_or_compute_denominators
                from standings_context import MY_TEAM as _MY_TEAM
                from data_fetcher import fetch_current_il_list

                rosters = load_rosters(year)
                profiles = load_profiles(year)
                available = load_available_players(year) or []
                denoms = load_or_compute_denominators()

                # Current IL from MLB API (for FA indicators)
                try:
                    il_set = fetch_current_il_list(year)
                except Exception:
                    il_set = set()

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

                # Enrich roster with projections + SGP + unit value
                enriched_roster = []
                for p in my_roster:
                    name = p.get("player_name", "")
                    try:
                        proj = get_player_projection(name) or {}
                    except Exception:
                        proj = {}
                    sgp = compute_player_sgp(proj, denoms) if proj else {}
                    total_sgp = sgp.get("total_sgp", 0.0)
                    # Estimate unit value from SGP (rough: 1 SGP ~ 8 units in AYRL)
                    unit_val = max(0, round(total_sgp * 8))
                    enriched_roster.append({
                        **p, "proj": proj, "sgp": sgp,
                        "total_sgp": total_sgp, "unit_value": unit_val,
                    })

                # Enrich available players with projections + SGP
                enriched_fa = []
                for p in available:
                    name = p.get("player_name", "")
                    try:
                        proj = get_player_projection(name) or {}
                    except Exception:
                        proj = {}
                    if not proj:
                        continue  # skip FAs without projections
                    sgp = compute_player_sgp(proj, denoms)
                    total_sgp = sgp.get("total_sgp", 0.0)
                    unit_val = max(0, round(total_sgp * 8))
                    if unit_val <= 0:
                        continue  # skip zero-value FAs
                    on_il = p.get("on_il", False)
                    # Also check MLB API IL list
                    from projections import _normalize_input_name
                    norm_name = _normalize_input_name(name)
                    if norm_name in il_set:
                        on_il = True
                    enriched_fa.append({
                        **p, "proj": proj, "sgp": sgp,
                        "total_sgp": total_sgp, "unit_value": unit_val,
                        "on_il": on_il,
                    })

                # Sort FAs by unit value descending
                enriched_fa.sort(key=lambda x: x["unit_value"], reverse=True)

                # Compute replacement values per position (best FA at each pos)
                repl_vals: dict[str, float] = {}
                for fa in enriched_fa:
                    pos = _normalize_pos(fa.get("position", ""))
                    if pos not in repl_vals:
                        repl_vals[pos] = fa["unit_value"]

                n_il = sum(1 for p in my_roster if p.get("on_il"))
                n_proj = sum(1 for p in enriched_roster if p["proj"])
                msg = (
                    f"Loaded {year}: {len(my_roster)} rostered, "
                    f"{len(enriched_fa)} available FAs, "
                    f"{n_il} on IL, {n_proj} with projections."
                )

                self.after(0, lambda: self._on_done(
                    year, enriched_roster, enriched_fa,
                    my_profile, repl_vals, msg,
                ))

            except Exception as exc:
                import traceback
                err = str(exc)
                self.after(0, lambda: self._on_error(f"Error: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _run_refresh_available(self):
        """Fetch available players from CBS and reload."""
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            self._status_var.set("Invalid year.")
            return

        self._refresh_btn.configure(state="disabled")
        self._load_btn.configure(state="disabled")
        self._status_var.set("Logging in to CBS and fetching available players...")

        def worker():
            try:
                from ayrl_tool.scraper import login
                from roster import fetch_available_players, save_available_players

                session = login()
                if session is None:
                    self.after(0, lambda: self._on_error(
                        "CBS login failed. Check credentials in ~/.ayrl_tool_config.json"
                    ))
                    return

                players = fetch_available_players(session, year)
                if players:
                    save_available_players(players, year)
                    msg = f"Fetched {len(players)} available players from CBS."
                    self.after(0, lambda: self._log(msg))
                    self.after(0, self._run_load)
                else:
                    self.after(0, lambda: self._on_error(
                        "No available players found. CBS page may have changed."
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

            val_str = f"${unit_val}" if unit_val > 0 else "$0"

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
                f"${unit_val}" if unit_val > 0 else "$0",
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
