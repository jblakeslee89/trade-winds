"""
audit_tab.py -- Roster Audit tab (Phase 4).

Displays Trade Winds category strength/weakness profile and full roster
with projected stat lines. Wires to move_evaluator/roster.py and
team_profile.py backends (lazy imports inside worker thread).
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import customtkinter as ctk
from tkinter import ttk

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT, BG_HOVER,
    BLUE, GOLD, RED, FG_PRIMARY, FG_DIM,
    POSITIVE, NEGATIVE,
    FONT_HEADER, FONT_BODY, FONT_SMALL, FONT_MONO, FONT_SUBHEADER,
)

# ── path helper ─────────────────────────────────────────────────────────────

def _ensure_move_evaluator_path():
    root = Path(__file__).parent.parent.parent
    me = str(root / "move_evaluator")
    if me not in sys.path:
        sys.path.insert(0, me)

# ── Treeview dark-theme helper ────────────────────────────────────────────────

def _style_audit_treeview(style: ttk.Style):
    """Apply dark theme to Audit.Treeview — idempotent."""
    style.configure(
        "Audit.Treeview",
        background=BG_PANEL,
        foreground=FG_PRIMARY,
        fieldbackground=BG_PANEL,
        rowheight=22,
        font=("SF Pro Text", 11),
        borderwidth=0,
    )
    style.configure(
        "Audit.Treeview.Heading",
        background=BG_MAIN,
        foreground=FG_DIM,
        font=("SF Pro Text", 10, "bold"),
        borderwidth=0,
        relief="flat",
    )
    style.map(
        "Audit.Treeview",
        background=[("selected", BG_HOVER)],
        foreground=[("selected", "white")],
    )

# ── Category label map ────────────────────────────────────────────────────────

_CAT_LABEL = {
    "avg": "AVG", "hr": "HR", "rbi": "RBI", "r": "R", "sb": "SB",
    "era": "ERA", "whip": "WHIP", "w": "W", "k": "K", "sv": "SV",
}


class AuditTab(ctk.CTkFrame):
    """Roster Audit — category standings and Trade Winds roster review."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        _ensure_move_evaluator_path()
        self._build()

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build(self):
        # ── Header row ────────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=30, pady=(22, 0))

        ctk.CTkLabel(
            hdr, text="Roster Audit",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(side="left")

        # Year entry + Load button (right-aligned in header)
        ctrl = ctk.CTkFrame(hdr, fg_color="transparent")
        ctrl.pack(side="right")

        ctk.CTkLabel(
            ctrl, text="Season:", font=FONT_BODY, text_color=FG_DIM,
        ).pack(side="left", padx=(0, 6))

        self._year_var = ctk.StringVar(value="2026")
        self._year_entry = ctk.CTkEntry(
            ctrl, textvariable=self._year_var,
            width=60, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
        )
        self._year_entry.pack(side="left", padx=(0, 10))
        self._year_entry.bind("<Return>", lambda _e: self._run_load())

        self._load_btn = ctk.CTkButton(
            ctrl, text="Load Audit",
            width=110, font=FONT_BODY,
            fg_color=BLUE, hover_color=BG_HOVER, text_color="white",
            command=self._run_load,
        )
        self._load_btn.pack(side="left")

        # Status label below header
        self._status_var = ctk.StringVar(
            value="Click 'Load Audit' to display roster data."
        )
        ctk.CTkLabel(
            self, textvariable=self._status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(anchor="w", padx=30, pady=(4, 10))

        # ── Body: left pane (category standings) + right pane (roster) ───
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=30, pady=(0, 0))
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        style = ttk.Style(self)
        _style_audit_treeview(style)

        # Left: category standings ─────────────────────────────────────────
        left = ctk.CTkFrame(body, fg_color=BG_PANEL, corner_radius=10, width=275)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10), pady=(0, 8))
        left.pack_propagate(False)

        ctk.CTkLabel(
            left, text="CATEGORY STANDINGS  (Trade Winds)",
            font=FONT_SMALL, text_color=BLUE, anchor="w",
        ).pack(anchor="w", padx=12, pady=(10, 4))

        cols_cat = ("cat", "rank", "sgp", "status")
        self._cat_tree = ttk.Treeview(
            left, columns=cols_cat, show="headings",
            height=12, selectmode="none", style="Audit.Treeview",
        )
        self._cat_tree.heading("cat",    text="Cat",    anchor="w")
        self._cat_tree.heading("rank",   text="Rank",   anchor="center")
        self._cat_tree.heading("sgp",    text="SGP",    anchor="center")
        self._cat_tree.heading("status", text="",       anchor="center")
        self._cat_tree.column("cat",    width=48,  anchor="w",      stretch=False)
        self._cat_tree.column("rank",   width=68,  anchor="center", stretch=False)
        self._cat_tree.column("sgp",    width=62,  anchor="center", stretch=False)
        self._cat_tree.column("status", width=78,  anchor="center", stretch=True)
        self._cat_tree.tag_configure("weak",   foreground=NEGATIVE)
        self._cat_tree.tag_configure("strong", foreground=POSITIVE)
        self._cat_tree.tag_configure("dim",    foreground=FG_DIM)
        self._cat_tree.pack(fill="both", expand=True, padx=8, pady=(0, 10))

        # Right: hitters + pitchers ─────────────────────────────────────────
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", pady=(0, 8))

        # HITTERS
        ctk.CTkLabel(
            right, text="HITTERS",
            font=FONT_SMALL, text_color=BLUE, anchor="w",
        ).pack(anchor="w", pady=(6, 4))

        bat_cols = ("name", "pos", "status", "pa", "hr", "rbi", "r", "sb", "avg")
        bat_hdrs = [
            ("name",   "Player", 190, "w"),
            ("pos",    "Pos",     40, "center"),
            ("status", "",        44, "center"),
            ("pa",     "PA",      44, "center"),
            ("hr",     "HR",      38, "center"),
            ("rbi",    "RBI",     40, "center"),
            ("r",      "R",       38, "center"),
            ("sb",     "SB",      38, "center"),
            ("avg",    "AVG",     54, "center"),
        ]
        bat_frame = ctk.CTkFrame(right, fg_color=BG_PANEL, corner_radius=10)
        bat_frame.pack(fill="x", pady=(0, 10))

        self._bat_tree = ttk.Treeview(
            bat_frame, columns=bat_cols, show="headings",
            height=8, selectmode="none", style="Audit.Treeview",
        )
        for c, h, w, anc in bat_hdrs:
            self._bat_tree.heading(c, text=h, anchor="w" if c == "name" else "center")
            self._bat_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._bat_tree.tag_configure("il", foreground=GOLD)
        self._bat_tree.pack(fill="x", padx=8, pady=8)

        # PITCHERS
        ctk.CTkLabel(
            right, text="PITCHERS",
            font=FONT_SMALL, text_color=BLUE, anchor="w",
        ).pack(anchor="w", pady=(0, 4))

        pit_cols = ("name", "pos", "status", "ip", "era", "whip", "w", "k", "sv")
        pit_hdrs = [
            ("name",   "Player", 190, "w"),
            ("pos",    "Pos",     40, "center"),
            ("status", "",        44, "center"),
            ("ip",     "IP",      44, "center"),
            ("era",    "ERA",     50, "center"),
            ("whip",   "WHIP",    54, "center"),
            ("w",      "W",       36, "center"),
            ("k",      "K",       38, "center"),
            ("sv",     "SV",      38, "center"),
        ]
        pit_frame = ctk.CTkFrame(right, fg_color=BG_PANEL, corner_radius=10)
        pit_frame.pack(fill="x", pady=(0, 10))

        self._pit_tree = ttk.Treeview(
            pit_frame, columns=pit_cols, show="headings",
            height=7, selectmode="none", style="Audit.Treeview",
        )
        for c, h, w, anc in pit_hdrs:
            self._pit_tree.heading(c, text=h, anchor="w" if c == "name" else "center")
            self._pit_tree.column(c, width=w, anchor=anc, stretch=(c == "name"))
        self._pit_tree.tag_configure("il", foreground=GOLD)
        self._pit_tree.pack(fill="x", padx=8, pady=8)

        # Log output strip
        self._output = ctk.CTkTextbox(
            self, font=FONT_MONO,
            fg_color=BG_PANEL, text_color=FG_DIM,
            border_width=0, corner_radius=0,
            wrap="word", state="disabled", height=60,
        )
        self._output.pack(fill="x", padx=30, pady=(0, 12))

    # ── Load logic ───────────────────────────────────────────────────────────

    def _run_load(self):
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            self._status_var.set("Invalid year.")
            return

        self._load_btn.configure(state="disabled")
        self._status_var.set(f"Loading {year} data...")
        self._set_output("")

        def worker():
            try:
                from roster import load_rosters
                from team_profile import load_profiles
                from projections import get_player_projection
                from standings_context import MY_TEAM as _MY_TEAM

                rosters  = load_rosters(year)
                profiles = load_profiles(year)

                if not rosters:
                    msg = (
                        f"No roster data for {year}. "
                        "Use Data Refresh to fetch rosters from CBS."
                    )
                    self.after(0, lambda: self._on_error(msg))
                    return

                # Locate my team's roster (case-insensitive)
                my_roster = None
                for team_name, players in rosters.items():
                    if team_name.lower().strip() == _MY_TEAM.lower().strip():
                        my_roster = players
                        break

                if my_roster is None:
                    msg = (
                        f"'{_MY_TEAM}' not found in {year} roster data. "
                        f"Teams found: {', '.join(rosters.keys())}"
                    )
                    self.after(0, lambda: self._on_error(msg))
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

                n_il   = sum(1 for p in my_roster if p.get("on_il"))
                n_proj = sum(1 for p in enriched if p["proj"])
                msg = (
                    f"Loaded {year} roster: {len(my_roster)} players "
                    f"({n_il} on IL, {n_proj} with projections)."
                )
                if my_profile is None:
                    msg += "  No category profile found; use Data Refresh to rebuild."

                self.after(0, lambda: self._on_done(year, enriched, my_profile, msg))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_error(f"Error: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_error(self, msg: str):
        self._load_btn.configure(state="normal")
        self._status_var.set(msg)
        self._set_output(f"[!!] {msg}\n")

    def _on_done(self, year: int, enriched: list, profile, msg: str):
        self._load_btn.configure(state="normal")
        self._status_var.set(msg)
        self._set_output(msg + "\n")
        self._populate_categories(profile)
        self._populate_roster(enriched)

    # ── Populate helpers ─────────────────────────────────────────────────────

    def _populate_categories(self, profile):
        tree = self._cat_tree
        for row in tree.get_children():
            tree.delete(row)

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

    def _populate_roster(self, enriched: list):
        for row in self._bat_tree.get_children():
            self._bat_tree.delete(row)
        for row in self._pit_tree.get_children():
            self._pit_tree.delete(row)

        players = sorted(
            enriched,
            key=lambda p: (p.get("on_il", False), p.get("player_name", "").lower()),
        )

        for p in players:
            name  = p.get("player_name", "?")
            pos   = p.get("position", "")
            on_il = p.get("on_il", False)
            proj  = p.get("proj") or {}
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
                self._pit_tree.insert("", "end", values=vals, tags=tag)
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
                self._bat_tree.insert("", "end", values=vals, tags=tag)

    # ── Output helper ─────────────────────────────────────────────────────────

    def _set_output(self, text: str):
        self._output.configure(state="normal")
        self._output.delete("0.0", "end")
        self._output.insert("end", text)
        self._output.configure(state="disabled")
