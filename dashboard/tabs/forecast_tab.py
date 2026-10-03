"""
forecast_tab.py -- Season Standings Forecast tab (Phase 5B).

Blends real-world YTD stats with ROS projections to project where each
fantasy team finishes at season end. Powered by season_forecast.py.

Features:
  - Standings first: current points and rank, with the empirical 80% range
    for each team's final total (fitted on 2026 errors, forecast_quality)
  - Model forecast as a secondary column: projected points and rank
  - Monte Carlo uncertainty columns: P(1st), P(Top3), and a p10-p90 points band
    (widened 2.2x, since the raw simulation was far too narrow in 2026)
  - Input-date warnings (standings scrape vs Steamer ROS file)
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
from dashboard.widgets.explainers import Legend, InfoButton
from league_config import current_year

# ── Project paths ─────────────────────────────────────────────────────────────

_ROOT   = Path(__file__).parent.parent.parent
_ME_DIR = _ROOT / "move_evaluator"


def _ensure_me_path():
    p = str(_ME_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)


# Freshness thresholds (hours). Stale inputs silently inflate the forecast, so
# the age line turns GOLD past the threshold and RED past double the threshold.
_ACTUALS_STALE_H   = 18
_STANDINGS_STALE_H = 48

_FORECAST_EXPLAINER = """\
• The table leads with the CURRENT standings. "Likely final" is an 80% range for each team's final points, centred on its points today. Its width comes from how far 2026 standings actually moved from any given date to the finish (about +/-15 points at mid-season, +/-11 with 30% of the season left, +/-5 with 10% left).

• In 2026 the model forecast was less accurate than assuming the current standings would hold (average error 7.1 vs 6.2 points per team), so it is shown as a secondary column ("Model pts", "Model rank"). The grade line below the header tracks, week by week, whether it beats "standings hold".

• Player projections are a blend of three systems: ATC (45%), Steamer (35%), ZiPS (20%).

• In-season mode ("banked totals + rest-of-season"): each team's final line = its actual category totals banked so far (from the live CBS standings scrape) plus the rest-of-season projections of its active roster.

• Preseason fallback ("full-season blend"): if no category actuals exist yet, each team's full-season projected player lines are summed over its current roster instead.

• Rate stats (AVG, ERA, WHIP) are recombined from components (hits over at-bats, earned runs over innings), never averaged directly.

• Roto scoring: in each of the 10 categories the best of the 12 teams gets 12 points, the worst gets 1. Ties split the points (two teams tied for a slot each get the average).

• Pts = total roto points across all 10 categories. Proj = each team's rank by that total (1 = projected champion). The per-category columns show the team's projected points in that category. SGP is a secondary value score from AYRL standings-gain denominators.

• AYRL qualifying minimums are modeled per the bylaws: ERA and WHIP points require the league to collectively reach 900 IP (the Midgets' Rule), and AVG requires 4,200 AB across all teams (the REHAB Rule). If the league's projected total falls short, that category's points are voided for every team. The thresholds are league-wide; an individual team below them is never penalized. A "Threshold watch" note appears on the status line when a projected total is below a minimum or within 5% above it.

• Uncertainty columns come from a Monte Carlo simulation: the forecast is re-run 1,000 times, perturbing each team's projected stats by two sources of noise. First, projection uncertainty: how much the systems disagree on a player, never less than a calibrated floor. Second, outcome luck: even a perfect projection is only the average of a random process, so counting stats carry Poisson-scale randomness (a 13-HR projection has about 3.6 HR of pure luck spread). The qualifying minimums are re-checked in every simulated season.

• Each simulated season also draws injuries per player, with IL probabilities and lengths grounded in actual 2021-2026 MLB injured-list history.

• When a simulated injury hits, injury replacements now come from each team's actual bench; thin benches pay a real price and deep benches earn one. A team with no bench depth on a side falls back to waiver-wire level output for that side.

• Projections already bake in average durability, so the injury draws are anchored to leave the league's expected totals unchanged; a team's own expected totals move only with its bench quality relative to the league. Beyond that the draws widen the bands and add downside for teams built on fragile stars.

• The simulation also rolls one league-wide offense die per season: in some simulated seasons the whole league hits more and every pitching staff's ERA and WHIP suffer, in others offense sags. Teams built on hitting gain ground when offense surges; teams built on pitching gain when it sags. Only rest-of-season stats feel the shock, so the effect shrinks as more of the season is banked.

• P(1st) and P(Top3) are the share of simulated seasons in which the team finishes first or in the top three. Sim band is the 10th to 90th percentile of the team's simulated total points, stretched 2.2x around the simulated mean: in 2026 the raw simulated ranges held only 3 to 5 of 12 final scores. P(1st) and P(Top3) are not stretched and remain overconfident.

• Rest-of-season home runs, runs and RBI are scaled by 0.96, steals by 0.93 and saves by 1.15, the 2026 realized-to-projected ratios. Banked totals are never scaled.

• In season mode only the rest-of-season share of each stat is perturbed; banked totals are never perturbed, so the bands tighten as the season progresses.

• Roster names that cannot be matched to a projection row are skipped, so the team's totals undercount; a gold warning line appears under the freshness line when this happens. Persistent mismatches (nicknames, spelling differences) can be fixed by adding a CBS-name to Fangraphs-name entry in move_evaluator/data/player_aliases.json.

• The forecast refuses to run on broken inputs (a team with fewer than 20 matched players, an empty projected line, or missing category actuals in season) and says why. A red INPUT DATES line appears when the standings scrape and the Steamer rest-of-season file are more than 24h apart or either is over 48h old during the season.

• The freshness line below the header is the main sanity check: stale actuals or a stale standings scrape quietly inflate the forecast. Ages turn gold past 18h (actuals) or 48h (standings), red past double that.
"""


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
        self._year: int = current_year()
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

        InfoButton(
            hdr, title="Season Forecast", body=_FORECAST_EXPLAINER,
        ).pack(side="left", padx=(10, 0))

        ctrl = ctk.CTkFrame(hdr, fg_color="transparent")
        ctrl.pack(side="right")

        ctk.CTkLabel(ctrl, text="Year:", font=FONT_BODY, text_color=FG_DIM).pack(side="left", padx=(0, 4))
        self._year_var = ctk.StringVar(value=str(current_year()))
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

        # Standings-first headline: Trade Winds' points now and the honest
        # range for the final total, with the model forecast after it.
        self._headline_var = ctk.StringVar(value="")
        ctk.CTkLabel(
            self, textvariable=self._headline_var,
            font=FONT_BODY, text_color=GOLD, anchor="w", wraplength=920,
            justify="left",
        ).pack(anchor="w", padx=30, pady=(0, 2))

        # Mode + data-freshness line (filled in after each forecast run)
        self._fresh_var = ctk.StringVar(value="")
        self._fresh_lbl = ctk.CTkLabel(
            self, textvariable=self._fresh_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        )
        self._fresh_lbl.pack(anchor="w", padx=30, pady=(0, 2))

        # Accuracy / stability / drift line. Every forecast quoted anywhere
        # carries its own live grade, so nobody reads a projected finish
        # without seeing how well the model has actually been doing.
        self._quality_var = ctk.StringVar(value="")
        self._quality_lbl = ctk.CTkLabel(
            self, textvariable=self._quality_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w", wraplength=920,
            justify="left",
        )
        self._quality_lbl.pack(anchor="w", padx=30, pady=(0, 2))

        # Integrity line: a corrupt team line distorts every other team's
        # category ranks, so a bad run must never be quoted silently.
        self._integrity_var = ctk.StringVar(value="")
        self._integrity_lbl = ctk.CTkLabel(
            self, textvariable=self._integrity_var,
            font=FONT_SMALL, text_color=RED, anchor="w", wraplength=920,
            justify="left",
        )
        self._integrity_lbl.pack(anchor="w", padx=30, pady=(0, 2))

        # Unmatched-player warning line (empty unless a run reports them)
        self._unmatched_var = ctk.StringVar(value="")
        self._unmatched_lbl = ctk.CTkLabel(
            self, textvariable=self._unmatched_var,
            font=FONT_SMALL, text_color=GOLD, anchor="w", wraplength=920,
        )
        self._unmatched_lbl.pack(anchor="w", padx=30, pady=(0, 2))

        # Bench-effect warning line (empty unless Trade Winds' bench costs
        # material expected points in the simulation)
        self._bench_var = ctk.StringVar(value="")
        self._bench_lbl = ctk.CTkLabel(
            self, textvariable=self._bench_var,
            font=FONT_SMALL, text_color=GOLD, anchor="w", wraplength=920,
        )
        self._bench_lbl.pack(anchor="w", padx=30, pady=(0, 2))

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
            "now", "team", "cur", "likely", "pts", "rank", "band", "p1", "ptop3", "sgp",
            "hr_r", "rbi_r", "r_r", "sb_r", "avg_r",
            "era_r", "whip_r", "w_r", "k_r", "sv_r",
        )
        self._tree = ttk.Treeview(
            tv_frame, columns=cols, show="headings",
            selectmode="browse", style="Forecast.Treeview",
        )
        hdrs = [
            ("now",   "Now",    38, "center"),
            ("team",  "Team",  175, "w"),
            ("cur",   "Pts now", 56, "center"),
            ("likely", "Likely final", 84, "center"),
            ("pts",   "Model pts", 64, "center"),
            ("rank",  "Model rank", 70, "center"),
            ("band",  "Sim band", 68, "center"),
            ("p1",    "P(1st)",   50, "center"),
            ("ptop3", "P(Top3)",  56, "center"),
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

        Legend(self, [
            (GOLD,       "Trade Winds (you)"),
            (POSITIVE,   "Top 3 now (model top 3 if no standings)"),
            (NEGATIVE,   "Bottom 3 now"),
            (FG_PRIMARY, "Middle of the pack"),
        ]).pack(anchor="w", padx=30, pady=(0, 6))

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
            year = current_year()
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
            year = current_year()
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
            year = current_year()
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
        """
        Save the forecast currently on screen, not a fresh one.

        The old version called take_snapshot(), which re-ran the forecast and
        therefore saved a DIFFERENT run from the one the user was looking at
        and about to quote. Anything quoted has to leave behind the exact
        numbers it was quoted from.
        """
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            year = self._year

        standings, meta = self._last_standings, self._last_metadata
        if standings is None or not len(standings):
            self._status_var.set(
                "Run the forecast first — a snapshot records the run on screen.")
            return

        note = simpledialog.askstring(
            "Snapshot note",
            "What is this snapshot for? (e.g. 'deadline brief for Ken and Randy')",
            parent=self,
        )
        if note is None:      # cancelled
            return

        self._snap_btn.configure(state="disabled")
        self._status_var.set("Saving snapshot of the run on screen...")

        def worker():
            try:
                _ensure_me_path()
                import warnings
                warnings.filterwarnings("ignore")
                from forecast_snapshot import snapshot_from_run
                path = snapshot_from_run(year, standings, meta, note=note or "")
                msg = f"Snapshot saved: {Path(path).name}"
                acc = (meta.get("accuracy") or {})
                if acc.get("available"):
                    msg += (f"   (this run's record: typically off by "
                            f"{acc['season_median_rank_err']} places, "
                            f"{acc['beat_baseline_weeks']}/{acc['n_scored']} weeks "
                            f"better than 'standings hold')")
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
        self._populate_trees(standings, meta)
        self._update_freshness(meta)
        self._update_unmatched(meta)
        self._update_bench_warning(meta)
        self._update_headline(standings, meta)

        gen = meta.get("generated_at", "?")
        src = meta.get("batting_source", "?")
        self._status_var.set(
            f"Forecast computed at {gen}  |  Stat source: {src}  "
            f"|  {meta.get('batting_players',0)} batters, "
            f"{meta.get('pitching_players',0)} pitchers loaded"
        )

    def _update_headline(self, standings, meta: dict):
        """Lead with Trade Winds' current points and the empirical range."""
        band = meta.get("empirical_band") or {}
        tw = next((v for t, v in (band.get("teams") or {}).items()
                   if t.strip().lower() == "trade winds"), None)
        model = None
        for _, r in standings.iterrows():
            if str(r.get("team", "")).strip().lower() == "trade winds":
                model = r
                break
        if tw is None:
            self._headline_var.set("")
            return
        rem = band.get("remaining_fraction", 0.0)
        txt = (f"Trade Winds: {tw['points']:.1f} pts now (rank {tw.get('rank', '?')}). "
               f"Final likely between {tw['low']:.0f} and {tw['high']:.0f} "
               f"(80% range from 2026 errors, {rem:.0%} of season left).")
        if model is not None:
            txt += (f"  Model forecast: {float(model.get('total_points', 0)):.0f} pts, "
                    f"rank {int(model.get('proj_rank', 0))}.")
        self._headline_var.set(txt)

    def _update_unmatched(self, meta: dict):
        """One warning line listing roster players with no projection row."""
        unmatched = meta.get("unmatched_players") or []
        if not unmatched:
            self._unmatched_var.set("")
            return
        names = []
        for entry in unmatched:
            try:
                team, player = entry[0], entry[1]
                names.append(f"{player} ({team})")
            except (TypeError, IndexError):
                names.append(str(entry))
        shown = ", ".join(names[:3])
        extra = f" +{len(names) - 3} more" if len(names) > 3 else ""
        noun  = "player" if len(names) == 1 else "players"
        self._unmatched_var.set(
            f"{len(names)} roster {noun} unmatched (totals undercount): "
            f"{shown}{extra}. Add fixes to data/player_aliases.json"
        )

    def _update_bench_warning(self, meta: dict):
        """One warning line when Trade Winds' bench costs material expected
        points in the bench-aware injury simulation."""
        self._bench_var.set("")
        ben = ((meta.get("simulation") or {}).get("bench_backfill")) or {}
        if not ben.get("enabled"):
            return
        effect = next(
            (r for r in (ben.get("effect") or [])
             if str(r.get("team", "")).strip() == "Trade Winds"), None)
        if effect is None:
            return
        pts = float(effect.get("bench_pts_effect") or 0.0)
        if pts <= -0.5:   # materially negative only
            self._bench_var.set(
                f"Bench watch: injury replacements come from your actual "
                f"bench, and Trade Winds' thin bench costs about "
                f"{abs(pts):.1f} expected roto points in the simulation."
            )

    def _update_freshness(self, meta: dict):
        """One-line mode + input-age readout; GOLD when stale, RED when very stale."""
        mode = meta.get("mode", "?")
        mode_txt = {
            "ytd+ros":           "banked totals + rest-of-season",
            "full_season_blend": "full-season blend (preseason fallback)",
        }.get(mode, mode)
        head = f"Mode: {mode_txt}"
        frac = meta.get("season_elapsed_fraction")
        if frac is not None:
            head += f" ({frac:.0%} of season played)"

        def _age_txt(hours):
            return "missing" if hours is None else f"{hours:.0f}h old"

        st_age = meta.get("standings_file_age_hours")
        act_ages = [a for a in (meta.get("actuals_batting_age_hours"),
                                meta.get("actuals_pitching_age_hours"))
                    if a is not None]
        act_age = max(act_ages) if act_ages else None

        fresh_txt = f"{head}  ·  standings {_age_txt(st_age)}  ·  actuals {_age_txt(act_age)}"

        # AYRL qualifying-minimum watch (Midgets' Rule / REHAB Rule).
        mins = meta.get("minimums") or {}
        watch = (mins.get("league_at_risk") or []) + (mins.get("teams_at_risk") or [])
        if watch:
            bits = []
            for e in watch:
                who = e.get("team") or "league"
                bits.append(
                    f"{who} projected {e.get('projected', 0):,.0f} {e.get('stat', '?')} "
                    f"({e.get('rule', '?')} minimum {e.get('minimum', 0):,.0f})"
                )
            fresh_txt += "  ·  Threshold watch: " + "; ".join(bits)

        self._fresh_var.set(fresh_txt)
        self._update_quality(meta)

        color = FG_DIM
        if ((act_age is not None and act_age > _ACTUALS_STALE_H)
                or (st_age is not None and st_age > _STANDINGS_STALE_H)):
            color = GOLD
        if ((act_age is not None and act_age > 2 * _ACTUALS_STALE_H)
                or (st_age is not None and st_age > 2 * _STANDINGS_STALE_H)):
            color = RED
        self._fresh_lbl.configure(text_color=color)

    def _update_quality(self, meta: dict):
        """Accuracy grade, stability band, league drift and integrity."""
        lines = [t for t in (meta.get("accuracy_headline"),
                             meta.get("stability_headline"),
                             meta.get("league_drift_headline")) if t]
        self._quality_var.set("\n".join(lines))

        acc = meta.get("accuracy") or {}
        # Gold when the model has no demonstrated edge over "the table holds",
        # or when this particular run is one of the season's worst.
        bad = acc.get("available") and (not acc.get("has_skill")
                                        or acc.get("latest_is_outlier"))
        self._quality_lbl.configure(text_color=GOLD if bad else FG_DIM)

        alerts = []
        integ = meta.get("integrity") or {}
        if integ and not integ.get("ok"):
            teams = ", ".join(integ.get("corrupt_teams", []))
            alerts.append(
                f"DO NOT QUOTE THIS RUN — corrupt line(s) for {teams}. "
                "Every other team's category ranks are distorted. Refresh the "
                "data and re-run."
            )
        inputs = meta.get("input_dates") or {}
        if inputs.get("warnings"):
            alerts.append("INPUT DATES: " + "; ".join(inputs["warnings"])
                          + ". Refresh standings and projections, then re-run.")
        self._integrity_var.set("\n".join(alerts))

    def _populate_trees(self, standings, meta: Optional[dict] = None):
        # Clear both trees
        for row in self._tree.get_children():
            self._tree.delete(row)
        for row in self._stat_tree.get_children():
            self._stat_tree.delete(row)

        # Monte Carlo summary (season_forecast attaches it to the metadata)
        sim_by_team = {}
        sim_table = ((meta or {}).get("simulation") or {}).get("table")
        if sim_table is not None and hasattr(sim_table, "iterrows"):
            for _, s in sim_table.iterrows():
                sim_by_team[str(s.get("team", "")).strip()] = s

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

        # Standings first: current points and the empirical band, sorted by
        # the current table when it is available.
        band_teams = {t.strip(): v for t, v in
                      (((meta or {}).get("empirical_band") or {}).get("teams") or {}).items()}

        def _now_rank(r):
            b = band_teams.get(str(r.get("team", "")).strip())
            try:
                return (0, float(b["rank"])) if b and b.get("rank") is not None else (1, 0.0)
            except (TypeError, ValueError):
                return (1, 0.0)

        rows = [r for _, r in standings.iterrows()]
        if band_teams:
            rows.sort(key=lambda r: (_now_rank(r), int(r.get("proj_rank", 0))))

        n = len(standings)
        for row in rows:
            team  = str(row.get("team", "?"))
            rank  = int(row.get("proj_rank", 0))
            b = band_teams.get(team.strip())
            if b:
                now_r  = _fmt(b.get("rank"))
                cur    = _fmt(b.get("points"), "{:.1f}")
                likely = (f"{b['low']:.0f}-{b['high']:.0f}"
                          if b["high"] - b["low"] >= 1 else "final")
                tag_rank = int(b["rank"]) if b.get("rank") is not None else rank
            else:
                now_r = cur = likely = "-"
                tag_rank = rank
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

            sim = sim_by_team.get(team.strip())
            if sim is not None:
                band  = f"{sim['p10_pts']:.0f}-{sim['p90_pts']:.0f}"
                p1    = f"{sim['p_first'] * 100:.0f}%"
                ptop3 = f"{sim['p_top3'] * 100:.0f}%"
            else:
                band = p1 = ptop3 = "-"

            is_tw = team.lower().strip() == "trade winds"
            if is_tw:
                tag = "tw"
            elif tag_rank <= 3:
                tag = "top3"
            elif tag_rank >= n - 2:
                tag = "bot3"
            else:
                tag = "mid"

            self._tree.insert("", "end", values=(
                now_r, team, cur, likely, pts, rank, band, p1, ptop3, sgp,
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
