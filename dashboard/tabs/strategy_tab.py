"""
strategy_tab.py -- Strategy tab.

Turns the season forecast into actionable, roto-aware strategy for a chosen
team. Powered by move_evaluator/strategy.py.

  - Category leverage table: projected value, standings points, production
    needed to GAIN a point, and CUSHION before losing one — colour-coded by
    class (GAINABLE / HOLD / STRONG / MAXED / PUNT) with a defend flag.
  - Top available free agents ranked by the marginal roto points they add to
    the selected team (active-lineup simulation against the rest of the league).
  - A short narrative: where the cheap points are, what is tradeable surplus,
    what to defend, and whether free-agent value leans hitting or pitching.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import customtkinter as ctk
from tkinter import ttk

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT, BG_HOVER,
    BLUE, GOLD, RED, NAVY,
    FG_PRIMARY, FG_DIM,
    POSITIVE, NEGATIVE,
    FONT_HEADER, FONT_BODY, FONT_SMALL, FONT_MONO, FONT_SUBHEADER,
)
from dashboard.widgets.explainers import Legend, InfoButton
from league_config import current_year

_ROOT   = Path(__file__).parent.parent.parent
_ME_DIR = _ROOT / "move_evaluator"


def _ensure_me_path():
    p = str(_ME_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)


_KLASS_COLOR = {
    "GAINABLE": POSITIVE,
    "STRONG":   BLUE,
    "MAXED":    GOLD,
    "PUNT":     NEGATIVE,
    "HOLD":     FG_DIM,
}

_STRATEGY_EXPLAINER = """\
• Each row scores this team's projected season total in one category against the other 11 teams: best value gets 12 roto points, worst gets 1.

• +1 needs (gap up): the raw production needed to catch the team one spot ahead of you in that category. Blank when you are already first.

• Cushion: how much of that stat you could shed before the team one spot behind passes you. Blank when you are already last.

• Classes compare those gaps to the league spread (best minus worst) in the category:
    GAINABLE (green): the gap up is 12% of the spread or less, a point is cheap to grab.
    MAXED (gold): already at 12 points, first in the category, nothing left to gain.
    STRONG (blue): 9 to 11 points, top third; hold rather than chase.
    PUNT (red): 3 points or fewer with a gap up of 30%+ of the spread, too far back to climb cheaply.
    HOLD (gray): everything else, mid-pack with no cheap move in either direction.

• ⚠ marks an at-risk category: the cushion is 5% of the spread or less (and you are not maxed), so the team behind is within striking distance; defend it.

• Pickups: each free agent is added to this team's roster pool, the best active lineup is rebuilt by SGP, and roto points are re-scored with the other teams held fixed. Δ pts is the marginal gain; category gains show where the points come from.
"""


def _style_trees(style: ttk.Style):
    style.configure(
        "Strategy.Treeview",
        background=BG_PANEL, foreground=FG_PRIMARY,
        fieldbackground=BG_PANEL, rowheight=24,
        font=("SF Pro Text", 11), borderwidth=0,
    )
    style.configure(
        "Strategy.Treeview.Heading",
        background=BG_MAIN, foreground=FG_DIM,
        font=("SF Pro Text", 10, "bold"), borderwidth=0, relief="flat",
    )
    style.map("Strategy.Treeview",
              background=[("selected", BG_HOVER)], foreground=[("selected", GOLD)])


class StrategyTab(ctk.CTkFrame):
    """Forecast-driven strategy: category leverage + free-agent targets."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        _ensure_me_path()
        self._year = current_year()
        self._build()

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self):
        _style_trees(ttk.Style(self))

        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=30, pady=(22, 0))
        ctk.CTkLabel(hdr, text="Strategy", font=FONT_HEADER, text_color=GOLD).pack(side="left")

        InfoButton(
            hdr, title="Strategy", body=_STRATEGY_EXPLAINER,
        ).pack(side="left", padx=(10, 0))

        ctrl = ctk.CTkFrame(hdr, fg_color="transparent")
        ctrl.pack(side="right")
        ctk.CTkLabel(ctrl, text="Team:", font=FONT_BODY, text_color=FG_DIM).pack(side="left", padx=(0, 6))
        self._team_var = ctk.StringVar(value="Trade Winds")
        self._team_menu = ctk.CTkOptionMenu(
            ctrl, variable=self._team_var, values=self._team_list(), width=180,
            fg_color=BG_INPUT, button_color=BG_HOVER, button_hover_color=NAVY,
            text_color=FG_PRIMARY, font=FONT_BODY,
        )
        self._team_menu.pack(side="left", padx=(0, 12))
        self._run_btn = ctk.CTkButton(
            ctrl, text="Run Strategy", width=130, font=FONT_BODY,
            fg_color=GOLD, hover_color="#D4911F", text_color="#1B2A5E",
            command=self._run,
        )
        self._run_btn.pack(side="left")

        ctk.CTkLabel(
            self,
            text="Roto points are won at the margin. \"+1 needs\" is the production to pass "
                 "the team ahead; \"cushion\" is how much you can lose before dropping a point.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left", anchor="w",
        ).pack(fill="x", padx=30, pady=(2, 8))

        # Narrative
        self._narrative = ctk.CTkTextbox(
            self, height=120, font=FONT_BODY,
            fg_color=BG_PANEL, text_color=FG_PRIMARY,
            border_width=0, corner_radius=8, wrap="word", state="disabled",
        )
        self._narrative.pack(fill="x", padx=30, pady=(0, 10))

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=30, pady=(0, 16))
        body.grid_columnconfigure(0, weight=2)
        body.grid_columnconfigure(1, weight=3)
        body.grid_rowconfigure(0, weight=1)

        # Leverage table (left)
        left = ctk.CTkFrame(body, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        ctk.CTkLabel(left, text="Category leverage", font=FONT_SUBHEADER,
                     text_color=FG_PRIMARY).pack(anchor="w", pady=(0, 4))
        lev_cols = ("cat", "proj", "pts", "gain", "cushion", "class")
        self._lev = ttk.Treeview(left, columns=lev_cols, show="headings",
                                 style="Strategy.Treeview", height=11)
        for c, txt, w in [("cat", "Cat", 52), ("proj", "Proj", 78), ("pts", "Pts", 44),
                          ("gain", "+1 needs", 86), ("cushion", "Cushion", 80),
                          ("class", "Class", 120)]:
            self._lev.heading(c, text=txt)
            self._lev.column(c, width=w, anchor="center" if c != "class" else "w")
        self._lev.pack(fill="both", expand=True)
        for klass, color in _KLASS_COLOR.items():
            self._lev.tag_configure(klass, foreground=color)

        Legend(left, [
            (POSITIVE, "GAINABLE: point in reach"),
            (BLUE,     "STRONG: top third, hold"),
            (GOLD,     "MAXED: already 12 pts"),
            (NEGATIVE, "PUNT: too far back"),
            (FG_DIM,   "HOLD: mid-pack"),
            (None,     "⚠ thin cushion, defend"),
        ]).pack(anchor="w", pady=(4, 0))

        # Pickups table (right)
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")
        ctk.CTkLabel(right, text="Top available pickups (marginal roto points)",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w", pady=(0, 4))
        pk_cols = ("delta", "player", "pos", "gains")
        self._pick = ttk.Treeview(right, columns=pk_cols, show="headings",
                                  style="Strategy.Treeview", height=15)
        for c, txt, w in [("delta", "Δ pts", 56), ("player", "Player", 170),
                          ("pos", "Pos", 64), ("gains", "Category gains", 260)]:
            self._pick.heading(c, text=txt)
            self._pick.column(c, width=w, anchor="center" if c in ("delta", "pos") else "w")
        self._pick.pack(fill="both", expand=True)

        self._status = ctk.StringVar(value="Pick a team and run.")
        ctk.CTkLabel(self, textvariable=self._status, font=FONT_SMALL,
                     text_color=FG_DIM).pack(anchor="w", padx=30, pady=(0, 10))

    def _team_list(self) -> list[str]:
        try:
            _ensure_me_path()
            from season_forecast import load_fantasy_rosters
            teams = sorted(load_fantasy_rosters(self._year).keys())
            return teams or ["Trade Winds"]
        except Exception:
            return ["Trade Winds"]

    # ── Run ─────────────────────────────────────────────────────────────────--

    def _run(self):
        team = self._team_var.get()
        self._run_btn.configure(state="disabled")
        self._status.set(f"Building strategy for {team}… (forecast + free-agent scan)")

        def worker():
            try:
                _ensure_me_path()
                import warnings
                warnings.filterwarnings("ignore")
                from strategy import strategy_report
                rep = strategy_report(self._year, team, top_n=20)
                self.after(0, lambda: self._populate(rep))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._status.set(f"Error: {err}"))
            finally:
                self.after(0, lambda: self._run_btn.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _populate(self, rep: dict):
        from strategy import _fmt  # reuse the module's formatter

        # Narrative
        self._narrative.configure(state="normal")
        self._narrative.delete("0.0", "end")
        self._narrative.insert("end", "\n".join("• " + ln for ln in rep["narrative"]))
        self._narrative.configure(state="disabled")

        # Leverage
        for i in self._lev.get_children():
            self._lev.delete(i)
        for r in rep["leverage"]:
            klass = r["klass"] + ("  ⚠" if r["at_risk"] else "")
            self._lev.insert("", "end", tags=(r["klass"],), values=(
                r["cat"].upper(),
                _fmt(r["value"], r["cat"]),
                r["points"],
                _fmt(r["gap_up"], r["cat"]),
                _fmt(r["cushion"], r["cat"]),
                klass,
            ))

        # Pickups
        for i in self._pick.get_children():
            self._pick.delete(i)
        for f in rep["pickups"]:
            gains = "  ".join(f"{c.upper()}{d:+d}" for c, d in sorted(
                f["cat_deltas"].items(), key=lambda kv: -kv[1]))
            self._pick.insert("", "end", values=(
                f"{f['delta_pts']:+.1f}", f["player"], f["position"], gains,
            ))

        self._status.set(
            f"{rep['team']}: projected {rep['total_points']}/120 "
            f"(hitting {rep['hit_points']}/60, pitching {rep['pit_points']}/60).  "
            f"{len(rep['pickups'])} positive-value free agents."
        )
