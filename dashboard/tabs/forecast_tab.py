"""
forecast_tab.py -- Season Standings Forecast tab (Phase 5B).

Blends real-world YTD stats with ROS projections to project where each
fantasy team finishes at season end. Powered by season_forecast.py.

Features:
  - Per-team projected rank (1-12) and per-category standings rank
  - Category stat totals (HR, RBI, R, SB, AVG, ERA, WHIP, W, K, SV)
  - Trade Winds row highlighted in gold
  - Fetch YTD Stats button — pulls real-world stats from Fangraphs via pybaseball
  - Save Rosters button — opens a text editor for manually updating the roster JSON
  - Data freshness labels (when actuals and rosters were last updated)
"""

from __future__ import annotations

import json
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from tkinter import ttk, messagebox, scrolledtext, simpledialog

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT, BG_HOVER,
    BLUE, GOLD, RED, NAVY,
    FG_PRIMARY, FG_DIM, FG_DISABLED,
    POSITIVE, NEGATIVE,
    FONT_HEADER, FONT_BODY, FONT_SMALL, FONT_MONO, FONT_SUBHEADER,
)

# ── Project paths ─────────────────────────────────────────────────────────────

_ROOT   = Path(__file__).parent.parent.parent
_ME_DIR = _ROOT / "move_evaluator"


def _ensure_me_path():
    p = str(_ME_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)


# ── Treeview style ────────────────────────────────────────────────────────────

def _style_forecast_treeview(style: ttk.Style):
    style.configure(
        "Forecast.Treeview",
        background=BG_PANEL, foreground=FG_PRIMARY,
        fieldbackground=BG_PANEL, rowheight=24,
        font=("SF Pro Text", 11), borderwidth=0,
    )
    style.configure(
        "Forecast.Treeview.Heading",
        background=BG_MAIN, foreground=FG_DIM,
        font=("SF Pro Text", 10, "bold"),
        borderwidth=0, relief="flat",
    )
    style.map(
        "Forecast.Treeview",
        background=[("selected", BG_HOVER)],
        foreground=[("selected", GOLD)],
    )


# ─────────────────────────────────────────────────────────────────────────────

class ForecastTab(ctk.CTkFrame):
    """Season Standings Forecast — projected final standings using actual + ROS."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        _ensure_me_path()
        self._year: int = 2026
        self._last_standings = None    # cached standings DataFrame
        self._last_metadata:  dict = {}
        self._build()

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build(self):
        style = ttk.Style(self)
        _style_forecast_treeview(style)

        # ── Header row ────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=30, pady=(22, 0))

        ctk.CTkLabel(
            hdr, text="Season Standings Forecast",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(side="left")

        ctrl = ctk.CTkFrame(hdr, fg_color="transparent")
        ctrl.pack(side="right")

        ctk.CTkLabel(ctrl, text="Year:", font=FONT_BODY, text_color=FG_DIM).pack(side="left", padx=(0, 4))
        self._year_var = ctk.StringVar(value="2026")
        ctk.CTkEntry(
            ctrl, textvariable=self._year_var, width=56, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
        ).pack(side="left", padx=(0, 12))

        self._fetch_btn = ctk.CTkButton(
            ctrl, text="Fetch YTD Stats",
            width=130, font=FONT_BODY,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_DIM,
            command=self._fetch_ytd,
        )
        self._fetch_btn.pack(side="left", padx=(0, 8))

        self._import_btn = ctk.CTkButton(
            ctrl, text="Import from CBS",
            width=130, font=FONT_BODY,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_DIM,
            command=self._import_from_cbs,
        )
        self._import_btn.pack(side="left", padx=(0, 8))

        self._roster_btn = ctk.CTkButton(
            ctrl, text="Edit Rosters",
            width=110, font=FONT_BODY,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_DIM,
            command=self._edit_rosters,
        )
        self._roster_btn.pack(side="left", padx=(0, 8))

        self._run_btn = ctk.CTkButton(
            ctrl, text="Run Forecast",
            width=120, font=FONT_BODY,
            fg_color=BLUE, hover_color=BG_HOVER, text_color="white",
            command=self._run_forecast,
        )
        self._run_btn.pack(side="left", padx=(0, 8))

        self._snap_btn = ctk.CTkButton(
            ctrl, text="📸 Snapshot",
            width=110, font=FONT_BODY,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_DIM,
            command=self._take_snapshot,
        )
        self._snap_btn.pack(side="left")

        # ── Status / description ───────────────────────────────────────
        self._status_var = ctk.StringVar(
            value="Click 'Run Forecast' to project season-end standings."
        )
        ctk.CTkLabel(
            self, textvariable=self._status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(anchor="w", padx=30, pady=(4, 2))

        ctk.CTkLabel(
            self,
            text=(
                "Projected rank = actual YTD stats + ROS projections, aggregated "
                "per fantasy roster and scored via AYRL SGP denominators.  "
                "Fetch YTD Stats pulls real-world season stats from Fangraphs (requires pybaseball)."
            ),
            font=FONT_SMALL, text_color=FG_DIM, anchor="w", wraplength=920,
        ).pack(anchor="w", padx=30, pady=(0, 8))

        # ── Roster status bar ──────────────────────────────────────────
        self._roster_status_var = ctk.StringVar(value="Roster file: not loaded")
        ctk.CTkLabel(
            self, textvariable=self._roster_status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(anchor="w", padx=30, pady=(0, 6))
        self._refresh_roster_status()

        # ── Standings treeview ────────────────────────────────────────
        tv_frame = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=10)
        tv_frame.pack(fill="both", expand=True, padx=30, pady=(0, 8))

        cols = (
            "rank", "team", "pts", "sgp",
            "hr_r", "rbi_r", "r_r", "sb_r", "avg_r",
            "era_r", "whip_r", "w_r", "k_r", "sv_r",
        )
        self._tree = ttk.Treeview(
            tv_frame, columns=cols, show="headings",
            selectmode="browse", style="Forecast.Treeview",
        )
        hdrs = [
            ("rank",  "Proj",   38, "center"),
            ("team",  "Team",  175, "w"),
            ("pts",   "Pts",    48, "center"),
            ("sgp",   "SGP",    56, "center"),
            ("hr_r",  "HR",     36, "center"),
            ("rbi_r", "RBI",    40, "center"),
            ("r_r",   "R",      36, "center"),
            ("sb_r",  "SB",     36, "center"),
            ("avg_r", "AVG",    40, "center"),
            ("era_r", "ERA",    40, "center"),
            ("whip_r","WHIP",   50, "center"),
            ("w_r",   "W",      36, "center"),
            ("k_r",   "K",      36, "center"),
            ("sv_r",  "SV",     36, "center"),
        ]
        for c, h, w, anc in hdrs:
            self._tree.heading(c, text=h, anchor="w" if c == "team" else "center")
            self._tree.column(c, width=w, anchor=anc, stretch=(c == "team"))

        self._tree.tag_configure("tw",    foreground=GOLD)    # Trade Winds row
        self._tree.tag_configure("top3",  foreground=POSITIVE)
        self._tree.tag_configure("bot3",  foreground=NEGATIVE)
        self._tree.tag_configure("mid",   foreground=FG_PRIMARY)

        vsb = ttk.Scrollbar(tv_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self._tree.pack(fill="both", expand=True, padx=4, pady=4)

        # ── Stat totals panel ─────────────────────────────────────────
        stat_lbl = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=10)
        stat_lbl.pack(fill="x", padx=30, pady=(0, 12))

        stat_cols = (
            "team2", "hr", "rbi", "r", "sb", "avg",
            "era", "whip", "w", "k", "sv",
        )
        self._stat_tree = ttk.Treeview(
            stat_lbl, columns=stat_cols, show="headings",
            height=6, selectmode="none", style="Forecast.Treeview",
        )
        stat_hdrs = [
            ("team2", "Team",  175, "w"),
            ("hr",    "HR",     52, "center"),
            ("rbi",   "RBI",    52, "center"),
            ("r",     "R",      48, "center"),
            ("sb",    "SB",     48, "center"),
            ("avg",   "AVG",    60, "center"),
            ("era",   "ERA",    58, "center"),
            ("whip",  "WHIP",   64, "center"),
            ("w",     "W",      48, "center"),
            ("k",     "K",      54, "center"),
            ("sv",    "SV",     48, "center"),
        ]
        for c, h, w, anc in stat_hdrs:
            self._stat_tree.heading(c, text=h, anchor="w" if c == "team2" else "center")
            self._stat_tree.column(c, width=w, anchor=anc, stretch=(c == "team2"))
        self._stat_tree.tag_configure("tw", foreground=GOLD)
        self._stat_tree.pack(fill="x", padx=4, pady=4)

    # ── Roster status ─────────────────────────────────────────────────────────

    def _refresh_roster_status(self):
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            year = 2026
        _ensure_me_path()
        try:
            from season_forecast import roster_path
            path = roster_path(year)
            if path.exists():
                doc = json.loads(path.read_text())
                n_teams   = len(doc.get("rosters", {}))
                n_players = sum(len(v) for v in doc.get("rosters", {}).values())
                as_of     = doc.get("as_of", "?")
                self._roster_status_var.set(
                    f"Roster file: {n_teams} teams, {n_players} players  (as of {as_of})"
                )
            else:
                self._roster_status_var.set(
                    f"Roster file: not found at {path.name} — click 'Edit Rosters' to create"
                )
        except Exception as exc:
            self._roster_status_var.set(f"Roster file: error reading — {exc}")

    # ── Fetch YTD stats ───────────────────────────────────────────────────────

    def _fetch_ytd(self):
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            messagebox.showwarning("Invalid year", "Enter a valid season year.")
            return
        self._year = year
        self._fetch_btn.configure(state="disabled")
        self._status_var.set(f"Fetching {year} YTD batting and pitching stats from Fangraphs...")

        def worker():
            try:
                _ensure_me_path()
                from data_fetcher import (
                    fetch_fangraphs_batting_actuals,
                    fetch_fangraphs_pitching_actuals,
                )
                bat = fetch_fangraphs_batting_actuals(year=year, force=True)
                pit = fetch_fangraphs_pitching_actuals(year=year, force=True)
                msg = (
                    f"YTD stats refreshed: {len(bat)} batters, {len(pit)} pitchers. "
                    f"Click 'Run Forecast' to recompute standings."
                )
                self.after(0, lambda: self._status_var.set(msg))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._status_var.set(f"Fetch error: {err}"))
            finally:
                self.after(0, lambda: self._fetch_btn.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    # ── Edit rosters ──────────────────────────────────────────────────────────

    def _import_from_cbs(self):
        """
        Auto-populate fantasy_rosters_{year}.json from the CBS roster scrape.

        Reads rosters_{year}.json (fetched via Data Refresh) and converts
        it to the forecast roster format (team -> list of player names).
        """
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            year = 2026
        self._year = year

        _ensure_me_path()
        try:
            from roster import load_rosters
            from season_forecast import roster_path
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
            return

        rosters = load_rosters(year)
        if not rosters:
            messagebox.showwarning(
                "No CBS roster data",
                f"No rosters_{year}.json found.\n\n"
                "Use the Data Refresh tab to fetch rosters from CBS first.",
            )
            return

        # Convert to forecast format: team -> [player_name, ...]
        fantasy = {}
        for team_name, players in rosters.items():
            fantasy[team_name] = [p["player_name"] for p in players]

        total = sum(len(v) for v in fantasy.values())
        doc = {
            "year":    year,
            "as_of":   datetime.now().date().isoformat(),
            "rosters": fantasy,
        }
        rpath = roster_path(year)
        rpath.parent.mkdir(parents=True, exist_ok=True)
        rpath.write_text(json.dumps(doc, indent=2))
        self._refresh_roster_status()
        messagebox.showinfo(
            "Imported",
            f"Imported {len(fantasy)} teams, {total} players from CBS rosters.",
        )

    def _edit_rosters(self):
        """Open a simple text editor for the roster JSON."""
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            year = 2026
        self._year = year

        _ensure_me_path()
        try:
            from season_forecast import roster_path, load_fantasy_rosters, save_fantasy_rosters
        except Exception as exc:
            messagebox.showerror("Error", f"Could not load season_forecast: {exc}")
            return

        rpath = roster_path(year)
        if rpath.exists():
            current_text = rpath.read_text()
        else:
            # Provide a template
            template = {
                "year":    year,
                "as_of":   datetime.now().date().isoformat(),
                "rosters": {
                    "Trade Winds":    ["Player Name 1", "Player Name 2"],
                    "Big Reds Roids": [],
                    "Bombers":        [],
                    "Boulders":       [],
                    "Gems":           [],
                    "Globetrotters":  [],
                    "Hanover Shoes":  [],
                    "Lancers":        [],
                    "Legacy":         [],
                    "OGs":            [],
                    "Stompers":       [],
                    "Yankees":        [],
                },
            }
            current_text = json.dumps(template, indent=2)

        # Toplevel editor window
        win = ctk.CTkToplevel(self)
        win.title(f"Edit Fantasy Rosters — {year}")
        win.geometry("700x600")
        win.configure(fg_color=BG_MAIN)

        ctk.CTkLabel(
            win,
            text=f"Edit fantasy_rosters_{year}.json  (one player name per JSON string)",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", padx=16, pady=(12, 4))

        text_box = ctk.CTkTextbox(
            win, font=FONT_MONO, fg_color=BG_PANEL, text_color=FG_PRIMARY,
            wrap="none",
        )
        text_box.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        text_box.insert("1.0", current_text)

        btn_row = ctk.CTkFrame(win, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 12))

        def _save():
            raw = text_box.get("1.0", "end").strip()
            try:
                doc = json.loads(raw)
                rpath.write_text(json.dumps(doc, indent=2))
                messagebox.showinfo("Saved", f"Saved {rpath.name}", parent=win)
                self._refresh_roster_status()
                win.destroy()
            except json.JSONDecodeError as exc:
                messagebox.showerror("JSON error", str(exc), parent=win)

        ctk.CTkButton(
            btn_row, text="Save", fg_color=BLUE, hover_color=BG_HOVER,
            text_color="white", font=FONT_BODY, width=100, command=_save,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row, text="Cancel", fg_color=BG_HOVER, hover_color=BG_PANEL,
            text_color=FG_DIM, font=FONT_BODY, width=100, command=win.destroy,
        ).pack(side="left", padx=(8, 0))

        win.grab_set()
        win.focus_set()

    # ── Run forecast ──────────────────────────────────────────────────────────

    def _run_forecast(self):
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            messagebox.showwarning("Invalid year", "Enter a valid season year.")
            return
        self._year = year
        self._run_btn.configure(state="disabled")
        self._status_var.set("Running forecast (loading projections + roster aggregation)...")

        def worker():
            try:
                _ensure_me_path()
                from season_forecast import run_season_forecast
                standings, meta = run_season_forecast(year=year, force_actuals=False)
                self.after(0, lambda: self._on_forecast_done(standings, meta))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._status_var.set(f"Forecast error: {err}"))
            finally:
                self.after(0, lambda: self._run_btn.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _take_snapshot(self):
        """Capture a dated forecast + live-actual-standings snapshot for calibration."""
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            year = self._year
        self._snap_btn.configure(state="disabled")
        self._status_var.set("Saving snapshot (forecast + live standings)...")

        def worker():
            try:
                _ensure_me_path()
                import warnings
                warnings.filterwarnings("ignore")
                from forecast_snapshot import take_snapshot, calibration_report
                path = take_snapshot(year)  # auto-captures live standings
                rep = calibration_report(year)
                last = rep["snapshots"][-1] if rep["snapshots"] else {}
                corr = last.get("rank_corr")
                mae = last.get("mean_abs_rank_err")
                msg = f"Snapshot saved: {Path(path).name}"
                if corr is not None:
                    msg += f"   (vs current standings: rank corr {corr}, mean |Δrank| {mae})"
                self.after(0, lambda: self._status_var.set(msg))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._status_var.set(f"Snapshot error: {err}"))
            finally:
                self.after(0, lambda: self._snap_btn.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_forecast_done(self, standings, meta: dict):
        import pandas as pd

        if standings is None or (hasattr(standings, "empty") and standings.empty):
            err = meta.get("error", "No forecast data returned.")
            self._status_var.set(f"Forecast failed: {err}")
            return

        self._last_standings = standings
        self._last_metadata  = meta
        self._populate_trees(standings)

        gen = meta.get("generated_at", "?")
        src = meta.get("batting_source", "?")
        self._status_var.set(
            f"Forecast computed at {gen}  |  Stat source: {src}  "
            f"|  {meta.get('batting_players',0)} batters, "
            f"{meta.get('pitching_players',0)} pitchers loaded"
        )

    def _populate_trees(self, standings):
        # Clear both trees
        for row in self._tree.get_children():
            self._tree.delete(row)
        for row in self._stat_tree.get_children():
            self._stat_tree.delete(row)

        def _fmt(v, fmt="{:.0f}"):
            if v is None:
                return "—"
            try:
                f = float(v)
                if f != f:  # NaN
                    return "—"
                return fmt.format(f)
            except (TypeError, ValueError):
                return "—"

        n = len(standings)
        for _, row in standings.iterrows():
            team  = str(row.get("team", "?"))
            rank  = int(row.get("proj_rank", 0))
            pts   = _fmt(row.get("total_points"),  "{:.0f}")
            sgp   = _fmt(row.get("total_sgp"),     "{:.1f}")
            hr_r  = _fmt(row.get("hr_rank"))
            rbi_r = _fmt(row.get("rbi_rank"))
            r_r   = _fmt(row.get("r_rank"))
            sb_r  = _fmt(row.get("sb_rank"))
            avg_r = _fmt(row.get("avg_rank"))
            era_r = _fmt(row.get("era_rank"))
            whip_r= _fmt(row.get("whip_rank"))
            w_r   = _fmt(row.get("w_rank"))
            k_r   = _fmt(row.get("k_rank"))
            sv_r  = _fmt(row.get("sv_rank"))

            is_tw = team.lower().strip() == "trade winds"
            if is_tw:
                tag = "tw"
            elif rank <= 3:
                tag = "top3"
            elif rank >= n - 2:
                tag = "bot3"
            else:
                tag = "mid"

            self._tree.insert("", "end", values=(
                rank, team, pts, sgp,
                hr_r, rbi_r, r_r, sb_r, avg_r,
                era_r, whip_r, w_r, k_r, sv_r,
            ), tags=(tag,))

            # Stat totals row (same order)
            hr   = _fmt(row.get("hr"),   "{:.0f}")
            rbi  = _fmt(row.get("rbi"),  "{:.0f}")
            r    = _fmt(row.get("r"),    "{:.0f}")
            sb   = _fmt(row.get("sb"),   "{:.0f}")
            avg  = _fmt(row.get("avg"),  "{:.3f}")
            era  = _fmt(row.get("era"),  "{:.2f}")
            whip = _fmt(row.get("whip"), "{:.3f}")
            w    = _fmt(row.get("w"),    "{:.0f}")
            k    = _fmt(row.get("k"),    "{:.0f}")
            sv   = _fmt(row.get("sv"),   "{:.0f}")
            tags = ("tw",) if is_tw else ()
            self._stat_tree.insert("", "end", values=(
                team, hr, rbi, r, sb, avg, era, whip, w, k, sv
            ), tags=tags)
