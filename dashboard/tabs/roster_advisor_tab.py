"""
roster_advisor_tab.py -- Cut Advisor tab.

When you are forced to shed players (over the roster limit, a mandatory cut),
this decides which to DROP for nothing and which to SHOP (sell for value
first), and names the trade partners whose category needs fit each shoppable
piece. Powered by move_evaluator/roster_advisor.py.

  - Pick a team and how many pitchers / hitters you must shed.
  - Each cut candidate is ranked least-valuable-first and tagged DROP
    (replacement-level, no trade value) or SHOP (has trade value).
  - For SHOP pieces: the categories they provide and the teams that need them.
  - Surfaces YOUR weakest categories, so you know what to ask for in return.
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

# ── Explainer copy ──────────────────────────────────────────────────────────

_INFO_BODY = """\
What this tab does
• When you must shed players, it ranks your least valuable active players (cheapest first) and tags each one DROP or SHOP.
• Set Drop P / Drop H to how many you must cut. Leave both at 0 for survey mode: the 4 weakest active players per side, no cut forced.
• IL players are excluded; they don't occupy an active slot, so you never burn a cut on them.

Columns
• Units: projected AYRL auction value, rest of season. The league's 1,200-unit budget (12 teams x 100) is split across all roster-worthy players in proportion to projected value above replacement. 0 means replacement level, no market value.
• SGP (standings gain points): projected roto standings points the player adds across the 10 categories, rest of season, calibrated to AYRL history. Roughly, 1.0 SGP moves you up one point in one category.
• Gives: the categories the player most helps (his top 3 positive-SGP categories).
• Shop to: the teams projected to finish with 4 or fewer roto points (bottom third) in a category he provides, neediest team first. Those managers have a reason to pay.

Action tags
• SHOP (green): worth 2.0 units or more. He has real trade value, so try to sell him before you drop him.
• DROP (dim): under 2.0 units, replacement level. Safe to cut for nothing; the wire can replace him.

Reading the summary
• "Your weakest categories" lists where YOUR team projects at 4 points or fewer: ask for help in those categories in any return.
"""

_ROOT   = Path(__file__).parent.parent.parent
_ME_DIR = _ROOT / "move_evaluator"


def _ensure_me_path():
    p = str(_ME_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)


def _style_trees(style: ttk.Style):
    style.configure(
        "Advisor.Treeview",
        background=BG_PANEL, foreground=FG_PRIMARY,
        fieldbackground=BG_PANEL, rowheight=24,
        font=("SF Pro Text", 11), borderwidth=0,
    )
    style.configure(
        "Advisor.Treeview.Heading",
        background=BG_MAIN, foreground=FG_DIM,
        font=("SF Pro Text", 10, "bold"), borderwidth=0, relief="flat",
    )
    style.map("Advisor.Treeview",
              background=[("selected", BG_HOVER)], foreground=[("selected", GOLD)])


class RosterAdvisorTab(ctk.CTkFrame):
    """Roster-pressure advisor: DROP vs SHOP your forced cuts."""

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
        ctk.CTkLabel(hdr, text="Cut Advisor", font=FONT_HEADER, text_color=GOLD).pack(side="left")

        ctrl = ctk.CTkFrame(hdr, fg_color="transparent")
        ctrl.pack(side="right")
        ctk.CTkLabel(ctrl, text="Team:", font=FONT_BODY, text_color=FG_DIM).pack(side="left", padx=(0, 6))
        self._team_var = ctk.StringVar(value="Trade Winds")
        self._team_menu = ctk.CTkOptionMenu(
            ctrl, variable=self._team_var, values=self._team_list(), width=150,
            fg_color=BG_INPUT, button_color=BG_HOVER, button_hover_color=NAVY,
            text_color=FG_PRIMARY, font=FONT_BODY,
        )
        self._team_menu.pack(side="left", padx=(0, 12))

        ctk.CTkLabel(ctrl, text="Drop P:", font=FONT_BODY, text_color=FG_DIM).pack(side="left", padx=(0, 4))
        self._pit_var = ctk.StringVar(value="1")
        ctk.CTkOptionMenu(
            ctrl, variable=self._pit_var, values=["0", "1", "2", "3"], width=64,
            fg_color=BG_INPUT, button_color=BG_HOVER, button_hover_color=NAVY,
            text_color=FG_PRIMARY, font=FONT_BODY,
        ).pack(side="left", padx=(0, 10))

        ctk.CTkLabel(ctrl, text="Drop H:", font=FONT_BODY, text_color=FG_DIM).pack(side="left", padx=(0, 4))
        self._bat_var = ctk.StringVar(value="0")
        ctk.CTkOptionMenu(
            ctrl, variable=self._bat_var, values=["0", "1", "2", "3"], width=64,
            fg_color=BG_INPUT, button_color=BG_HOVER, button_hover_color=NAVY,
            text_color=FG_PRIMARY, font=FONT_BODY,
        ).pack(side="left", padx=(0, 12))

        self._run_btn = ctk.CTkButton(
            ctrl, text="Advise", width=110, font=FONT_BODY,
            fg_color=GOLD, hover_color="#D4911F", text_color="#1B2A5E",
            command=self._run,
        )
        self._run_btn.pack(side="left")

        InfoButton(
            ctrl, title="Cut Advisor", body=_INFO_BODY,
        ).pack(side="left", padx=(8, 0))

        ctk.CTkLabel(
            self,
            text="Forced to cut? DROP = replacement-level, sheddable for nothing. "
                 "SHOP = carries trade value; sell it before you drop it. "
                 "Set Drop P / Drop H to 0 for a survey of your weakest active links.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left", anchor="w",
        ).pack(fill="x", padx=30, pady=(2, 8))

        # Bottom-line narrative
        self._narrative = ctk.CTkTextbox(
            self, height=92, font=FONT_BODY,
            fg_color=BG_PANEL, text_color=FG_PRIMARY,
            border_width=0, corner_radius=8, wrap="word", state="disabled",
        )
        self._narrative.pack(fill="x", padx=30, pady=(0, 10))

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=30, pady=(0, 16))

        cols = ("side", "action", "player", "units", "sgp", "gives", "targets")
        self._tree = ttk.Treeview(body, columns=cols, show="headings",
                                  style="Advisor.Treeview", height=16)
        for c, txt, w, anchor in [
            ("side", "Side", 50, "center"),
            ("action", "Action", 70, "center"),
            ("player", "Player", 160, "w"),
            ("units", "Units", 60, "center"),
            ("sgp", "SGP", 60, "center"),
            ("gives", "Gives", 150, "w"),
            ("targets", "Shop to (their need)", 300, "w"),
        ]:
            self._tree.heading(c, text=txt)
            self._tree.column(c, width=w, anchor=anchor)
        self._tree.pack(fill="both", expand=True)
        self._tree.tag_configure("SHOP", foreground=POSITIVE)
        self._tree.tag_configure("DROP", foreground=FG_DIM)

        # Color key for the action tags
        Legend(body, [
            (POSITIVE, "SHOP: has trade value (2.0+ units), sell first"),
            (FG_DIM, "DROP: replacement level, cut for nothing"),
        ]).pack(anchor="w", pady=(6, 0))

        self._status = ctk.StringVar(value="Pick a team, set how many you must cut, and Advise.")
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
        pit = int(self._pit_var.get())
        bat = int(self._bat_var.get())
        self._run_btn.configure(state="disabled")
        self._status.set(f"Analyzing {team}… (valuing roster + scanning league needs)")

        def worker():
            try:
                _ensure_me_path()
                import warnings
                warnings.filterwarnings("ignore")
                from roster_advisor import roster_pressure_report
                rep = roster_pressure_report(team, self._year,
                                             drop_pitchers=pit, drop_hitters=bat)
                self.after(0, lambda: self._populate(rep))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._status.set(f"Error: {err}"))
            finally:
                self.after(0, lambda: self._run_btn.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _populate(self, rep: dict):
        survey = rep["mode"] == "survey"

        # Narrative / bottom line
        lines = []
        if rep["my_weak_cats"]:
            weak = ", ".join(c.upper() for c in rep["my_weak_cats"])
            lines.append(f"Your weakest categories (ask for these in any return): {weak}")
        drops, shops = [], []
        cut = []
        if rep["drop_pitchers"]:
            cut += rep["pitcher_candidates"]
        if rep["drop_hitters"]:
            cut += rep["hitter_candidates"]
        for c in cut:
            (shops if c["action"] == "SHOP" else drops).append(c["name"])
        if shops:
            lines.append(f"Shop before dropping (carry trade value): {', '.join(shops)}.")
        if drops:
            lines.append(f"Safe to drop for nothing (replacement-level): {', '.join(drops)}.")
        if survey:
            lines.append("Survey mode: weakest active links per side. Set Drop P / Drop H to get a cut recommendation.")

        self._narrative.configure(state="normal")
        self._narrative.delete("0.0", "end")
        self._narrative.insert("end", "\n".join("• " + ln for ln in lines))
        self._narrative.configure(state="disabled")

        # Table
        for i in self._tree.get_children():
            self._tree.delete(i)

        def _add_rows(cands, side_label, show):
            if not show:
                return
            for c in cands:
                gives = ", ".join(s.upper() for s in c.get("strengths", [])) or "—"
                tgts = c.get("shop_targets", [])
                tstr = "  |  ".join(
                    f"{t['team']} ({', '.join(n.upper() for n in t['needs'])})"
                    for t in tgts[:2]
                ) if tgts else ("—" if c["action"] == "DROP" else "no clean fit")
                self._tree.insert("", "end", tags=(c["action"],), values=(
                    side_label, c["action"], c["name"],
                    f"{c['units']:.1f}", f"{c['sgp']:+.2f}", gives, tstr,
                ))

        _add_rows(rep["pitcher_candidates"], "P", survey or rep["drop_pitchers"] > 0)
        _add_rows(rep["hitter_candidates"], "H", survey or rep["drop_hitters"] > 0)

        sur = rep["surplus"]
        self._status.set(
            f"{rep['team']}: active {rep['active_counts']['batting']}H/"
            f"{rep['active_counts']['pitching']}P "
            f"(surplus H{sur['batting']:+d} / P{sur['pitching']:+d})."
        )
