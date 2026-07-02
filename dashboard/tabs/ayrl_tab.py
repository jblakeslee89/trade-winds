"""
ayrl_tab.py -- Moves & Money tab (Phase 3).

Four sub-tabs via CTkTabview:
  - Generate Report: connect to CBS, pick week, preview, generate Excel
  - Deposit Payments: record payments made this week
  - Team Balances: starting units + deposit for each team
  - Settings: CBS credentials, season year

All scraping/fee/spreadsheet logic lives in ayrl_tool/ unchanged.
"""

from __future__ import annotations

import os
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT, BG_SIDE,
    BLUE, GOLD, RED, POSITIVE, WHITE,
    FG_PRIMARY, FG_DIM, FG_DISABLED,
    FONT_HEADER, FONT_SUBHEADER, FONT_BODY, FONT_SMALL, FONT_MONO,
    NAVY,
)
from dashboard.widgets.explainers import InfoButton

_AYRL_DIR = Path(__file__).parent.parent.parent / "ayrl_tool"

KNOWN_TEAMS = [
    "Big Reds Roids", "Bombers", "Boulders", "Gems", "Globetrotters",
    "Hanover Shoes", "Lancers", "Legacy", "OGs", "Stompers",
    "Trade Winds", "Yankees",
]

CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"

# ── Explainer copy ──────────────────────────────────────────────────────────

_AYRL_INFO = """\
What the generated sheet shows, and the fee rules behind it:

• One row per move per team: player added, player dropped or IR'd, units bid, fee, and running balances. Deposit payments show as +$ rows.

• Units: each team's 100-unit season FAAB budget. Winning bids spend units, never dollars.

• Deposit: the escrow balance that all fees come out of (season default $175 per team).

• Drop: $25 before September 1, $10 from September 1 on.

• IL move (current player to IR, replacement acquired): $5.

• ILPU (player signed straight into an IR slot): $25 the first time each season, $5 after that.

• That one-time $25 IL-slot fee counts as paid once a team has made a $25 Drop or a first ILPU; the tool tracks it per team for the whole season.

• Trade: $5 per player, and both sides of the trade pay.

• Every move carries a fee (a standalone add counts as ILPU). Elective activations are free and left off the report.

• Team Balances holds each team's units and deposit at the start of the week; generating a report updates them automatically for next week.
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ensure_ayrl_path():
    p = str(_AYRL_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)


def _load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            import json
            return json.loads(CONFIG_PATH.read_text())
        except Exception:
            pass
    return {}


def _save_config(cfg: dict):
    import json
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2))
    except Exception:
        pass


def _style_treeview():
    """Apply dark theme to ttk.Treeview (called once per tab build)."""
    s = ttk.Style()
    s.configure(
        "AyrlDark.Treeview",
        background=BG_MAIN,
        foreground=FG_PRIMARY,
        fieldbackground=BG_MAIN,
        rowheight=24,
        borderwidth=0,
    )
    s.configure(
        "AyrlDark.Treeview.Heading",
        background=BG_SIDE,
        foreground=FG_DIM,
        relief="flat",
        borderwidth=0,
    )
    s.map(
        "AyrlDark.Treeview",
        background=[("selected", BLUE)],
        foreground=[("selected", WHITE)],
    )


# ---------------------------------------------------------------------------
# Tab widget
# ---------------------------------------------------------------------------

class AyrlTab(ctk.CTkFrame):
    """Moves & Money — weekly CBS transaction scraper and spreadsheet generator."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)

        self._cfg: dict = _load_config()
        self._session = None
        self._all_transactions: list[dict] = []
        self._deposit_payments: list[dict] = []

        _style_treeview()
        self._build()

        # Auto-connect if saved credentials exist
        if (self._cfg.get("save_password")
                and self._cfg.get("username")
                and self._cfg.get("password")):
            self.after(600, self._do_login_silent)

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build(self):
        # ── Header ────────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color=BG_MAIN, corner_radius=0)
        hdr.pack(fill="x", padx=30, pady=(24, 0))

        ctk.CTkLabel(
            hdr, text="Moves & Money",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(side="left")

        InfoButton(hdr, "Moves & Money", _AYRL_INFO).pack(side="left", padx=(12, 0))

        self._conn_label = ctk.CTkLabel(
            hdr, text="● Not connected",
            font=FONT_SMALL, text_color=FG_DIM,
        )
        self._conn_label.pack(side="right")

        ctk.CTkLabel(
            self,
            text="Weekly CBS transaction scraper and AYRL fee spreadsheet generator for Ken.",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", padx=30, pady=(4, 14))

        # ── Inner tab view ────────────────────────────────────────────
        self._tabview = ctk.CTkTabview(
            self,
            fg_color=BG_PANEL,
            segmented_button_fg_color=BG_PANEL,
            segmented_button_selected_color=BLUE,
            segmented_button_selected_hover_color="#1557B0",
            segmented_button_unselected_color=BG_PANEL,
            segmented_button_unselected_hover_color="#253050",
            text_color=FG_PRIMARY,
            corner_radius=10,
        )
        self._tabview.pack(fill="both", expand=True, padx=24, pady=(0, 20))

        for name in ("Generate Report", "Deposit Payments", "Team Balances", "Settings"):
            self._tabview.add(name)

        self._build_generate_tab(self._tabview.tab("Generate Report"))
        self._build_deposits_tab(self._tabview.tab("Deposit Payments"))
        self._build_balances_tab(self._tabview.tab("Team Balances"))
        self._build_settings_tab(self._tabview.tab("Settings"))

        self._load_saved_values()

    # ------------------------------------------------------------------
    # Generate Report tab
    # ------------------------------------------------------------------

    def _build_generate_tab(self, parent: ctk.CTkFrame):
        # Use a CTkScrollableFrame so the content scrolls if the window is small
        scroll = ctk.CTkScrollableFrame(
            parent, fg_color="transparent", corner_radius=0,
        )
        scroll.pack(fill="both", expand=True, padx=0, pady=0)

        pad = {"padx": 16, "pady": 8}

        # ── Step 1: Connection status ─────────────────────────────────
        s1 = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        s1.pack(fill="x", **pad)
        _accent_bar(s1, BLUE)
        body1 = ctk.CTkFrame(s1, fg_color="transparent")
        body1.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(body1, text="Step 1 — Connect to CBS Sports",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        self._step1_detail = ctk.CTkLabel(
            body1,
            text="Open the Settings tab, enter your CBS Sports login, then click Connect.",
            font=FONT_SMALL, text_color=FG_DIM,
        )
        self._step1_detail.pack(anchor="w", pady=(2, 0))

        # ── Step 2: Date range ────────────────────────────────────────
        s2 = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        s2.pack(fill="x", **pad)
        _accent_bar(s2, BLUE)
        body2 = ctk.CTkFrame(s2, fg_color="transparent")
        body2.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(body2, text="Step 2 — Choose the Week",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(body2, text="Enter the Monday–Sunday date range for this week's report.",
                     font=FONT_SMALL, text_color=FG_DIM).pack(anchor="w", pady=(2, 10))

        date_row = ctk.CTkFrame(body2, fg_color="transparent")
        date_row.pack(anchor="w")

        ctk.CTkLabel(date_row, text="From:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._date_from_var = ctk.StringVar()
        ctk.CTkEntry(date_row, textvariable=self._date_from_var,
                     font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
                     border_width=0, corner_radius=6, width=110).pack(side="left", padx=(4, 18))

        ctk.CTkLabel(date_row, text="To:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._date_to_var = ctk.StringVar()
        ctk.CTkEntry(date_row, textvariable=self._date_to_var,
                     font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
                     border_width=0, corner_radius=6, width=110).pack(side="left", padx=(4, 18))

        ctk.CTkLabel(date_row, text='Label (e.g. "June 15"):', font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._week_label_var = ctk.StringVar()
        ctk.CTkEntry(date_row, textvariable=self._week_label_var,
                     font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
                     border_width=0, corner_radius=6, width=110).pack(side="left", padx=(4, 0))

        ctk.CTkButton(
            body2, text="Set to This Week",
            font=FONT_SMALL, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_DIM, corner_radius=6, height=28, width=140,
            command=self._set_this_week,
        ).pack(anchor="w", pady=(10, 0))

        # ── Step 3: Preview ───────────────────────────────────────────
        s3 = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        s3.pack(fill="x", **pad)
        _accent_bar(s3, NAVY)
        body3 = ctk.CTkFrame(s3, fg_color="transparent")
        body3.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(body3, text="Step 3 — Preview Transactions",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            body3,
            text="Check the list before generating. Add deposit payments on the Deposit Payments tab if needed.",
            font=FONT_SMALL, text_color=FG_DIM, wraplength=620, justify="left",
        ).pack(anchor="w", pady=(2, 10))

        ctk.CTkButton(
            body3, text="Preview Transactions",
            font=FONT_BODY, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_PRIMARY, corner_radius=8, height=34, width=180,
            command=self._do_preview,
        ).pack(anchor="w")

        # Preview Treeview (ttk — styled dark)
        tree_wrap = ctk.CTkFrame(body3, fg_color="transparent")
        tree_wrap.pack(fill="x", pady=(12, 0))

        cols = ("date", "team", "move", "acquired", "dropped", "bid", "cost")
        self._preview_tree = ttk.Treeview(
            tree_wrap, columns=cols, show="headings", height=9,
            style="AyrlDark.Treeview",
        )
        col_cfg = [
            ("date",     "Date",                  90,  "center"),
            ("team",     "Team",                 130,  "w"),
            ("move",     "Move Type",             80,  "center"),
            ("acquired", "Player Added",         160,  "w"),
            ("dropped",  "Player Dropped/IR'd",  160,  "w"),
            ("bid",      "Units Bid",             70,  "center"),
            ("cost",     "Fee",                   60,  "center"),
        ]
        self._preview_tree.tag_configure("alt", background=BG_SIDE)

        for cid, heading, width, anchor in col_cfg:
            self._preview_tree.heading(cid, text=heading)
            self._preview_tree.column(cid, width=width, anchor=anchor, stretch=False)

        vsb = ttk.Scrollbar(tree_wrap, orient="vertical",
                            command=self._preview_tree.yview)
        self._preview_tree.configure(yscrollcommand=vsb.set)
        self._preview_tree.pack(side="left", fill="x", expand=True)
        vsb.pack(side="right", fill="y")

        self._preview_summary = ctk.CTkLabel(
            body3, text="", font=FONT_SMALL, text_color=FG_DIM,
        )
        self._preview_summary.pack(anchor="w", pady=(6, 0))

        # ── Step 4: Generate ──────────────────────────────────────────
        s4 = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        s4.pack(fill="x", **pad)
        _accent_bar(s4, POSITIVE)
        body4 = ctk.CTkFrame(s4, fg_color="transparent")
        body4.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(body4, text="Step 4 — Generate the Spreadsheet",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            body4,
            text="Creates the Excel file and opens it. Team balances are saved automatically for next week.",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", pady=(2, 10))

        ctk.CTkButton(
            body4, text="Generate Excel Spreadsheet",
            font=FONT_SUBHEADER, fg_color=POSITIVE, hover_color="#2CB872",
            text_color="#0A1A0F", corner_radius=8, height=38, width=260,
            command=self._do_generate,
        ).pack(anchor="w")

        # ── Status bar ────────────────────────────────────────────────
        self._status_var = ctk.StringVar(
            value="Welcome — open Settings to enter your CBS Sports login."
        )
        ctk.CTkLabel(
            parent, textvariable=self._status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(fill="x", padx=16, pady=(0, 8), side="bottom")

    # ------------------------------------------------------------------
    # Deposit Payments tab
    # ------------------------------------------------------------------

    def _build_deposits_tab(self, parent: ctk.CTkFrame):
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 0))

        ctk.CTkLabel(top, text="Deposit Payments This Week",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            top,
            text="When a team pays their deposit (or catches up on fees), record it here.\n"
                 "It appears as a '+$amount' row and increases their deposit balance.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left",
        ).pack(anchor="w", pady=(4, 14))

        # ── Add payment form ──────────────────────────────────────────
        form = ctk.CTkFrame(parent, fg_color=BG_MAIN, corner_radius=8)
        form.pack(fill="x", padx=16, pady=(0, 12))

        form_row = ctk.CTkFrame(form, fg_color="transparent")
        form_row.pack(fill="x", padx=14, pady=12)

        ctk.CTkLabel(form_row, text="Team:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._dep_team_var = ctk.StringVar()
        ctk.CTkComboBox(
            form_row, values=KNOWN_TEAMS,
            variable=self._dep_team_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            button_color=BLUE, button_hover_color="#1557B0",
            dropdown_fg_color=BG_PANEL, dropdown_text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=180,
        ).pack(side="left", padx=(4, 18))

        ctk.CTkLabel(form_row, text="Amount ($):", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._dep_amount_var = ctk.StringVar()
        ctk.CTkEntry(
            form_row, textvariable=self._dep_amount_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=90,
        ).pack(side="left", padx=(4, 18))

        ctk.CTkLabel(form_row, text="Note:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._dep_note_var = ctk.StringVar(value="Deposit payment")
        ctk.CTkEntry(
            form_row, textvariable=self._dep_note_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=180,
        ).pack(side="left", padx=(4, 18))

        ctk.CTkButton(
            form_row, text="Add Payment",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=32, width=130,
            command=self._add_deposit_payment,
        ).pack(side="left")

        # ── Payments list (Treeview) ───────────────────────────────────
        list_frame = ctk.CTkFrame(parent, fg_color="transparent")
        list_frame.pack(fill="both", expand=True, padx=16, pady=4)

        cols = ("team", "amount", "note")
        self._dep_tree = ttk.Treeview(
            list_frame, columns=cols, show="headings", height=12,
            style="AyrlDark.Treeview",
        )
        self._dep_tree.heading("team",   text="Team")
        self._dep_tree.heading("amount", text="Amount")
        self._dep_tree.heading("note",   text="Note")
        self._dep_tree.column("team",   width=200, anchor="w")
        self._dep_tree.column("amount", width=100, anchor="center")
        self._dep_tree.column("note",   width=300, anchor="w")

        vsb = ttk.Scrollbar(list_frame, orient="vertical",
                            command=self._dep_tree.yview)
        self._dep_tree.configure(yscrollcommand=vsb.set)
        self._dep_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        btn_row = ctk.CTkFrame(parent, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=8)
        ctk.CTkButton(
            btn_row, text="Remove Selected",
            font=FONT_SMALL, fg_color=RED, hover_color="#A01E25",
            corner_radius=6, height=30, width=150,
            command=self._remove_deposit_payment,
        ).pack(side="left")
        ctk.CTkLabel(
            btn_row,
            text="Payments here only apply to this week's report and are cleared after generating.",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(side="left", padx=14)

    # ------------------------------------------------------------------
    # Team Balances tab
    # ------------------------------------------------------------------

    def _build_balances_tab(self, parent: ctk.CTkFrame):
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 0))

        ctk.CTkLabel(top, text="Starting Balances for This Week",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            top,
            text="Each team's units and deposit balance at the START of the week.\n"
                 "After generating a report these update automatically for next time.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left",
        ).pack(anchor="w", pady=(4, 10))

        btn_row = ctk.CTkFrame(parent, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 8))
        ctk.CTkButton(
            btn_row, text="Reset All to Season Defaults (100 units / $175)",
            font=FONT_SMALL, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_DIM, corner_radius=6, height=28, width=320,
            command=self._reset_balances,
        ).pack(side="left")

        # Column header row
        hdr = ctk.CTkFrame(parent, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(0, 4))
        for txt, w in [("Team", 220), ("Units", 110), ("Deposit ($)", 130)]:
            ctk.CTkLabel(hdr, text=txt, font=FONT_SMALL,
                         text_color=FG_DIM, width=w, anchor="w").pack(side="left", padx=(0, 4))

        # Scrollable team list
        scroll = ctk.CTkScrollableFrame(
            parent, fg_color="transparent", corner_radius=0,
        )
        scroll.pack(fill="both", expand=True, padx=16, pady=0)

        self._balance_vars: dict[str, dict] = {}
        teams = self._cfg.get("teams", KNOWN_TEAMS)

        for i, team in enumerate(teams):
            saved       = self._cfg.get("balances", {}).get(team, {})
            units_var   = ctk.StringVar(value=str(saved.get("units",   100)))
            deposit_var = ctk.StringVar(value=str(saved.get("deposit", 175)))

            row_bg = BG_MAIN if i % 2 == 0 else BG_PANEL
            row = ctk.CTkFrame(scroll, fg_color=row_bg, corner_radius=4)
            row.pack(fill="x", pady=1)

            ctk.CTkLabel(row, text=team, font=FONT_BODY,
                         text_color=FG_PRIMARY, width=220, anchor="w").pack(side="left", padx=8)
            ctk.CTkEntry(
                row, textvariable=units_var,
                font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
                border_width=0, corner_radius=4, width=90,
            ).pack(side="left", padx=(0, 10))
            ctk.CTkEntry(
                row, textvariable=deposit_var,
                font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
                border_width=0, corner_radius=4, width=110,
            ).pack(side="left")

            self._balance_vars[team] = {"units": units_var, "deposit": deposit_var}

        save_row = ctk.CTkFrame(parent, fg_color="transparent")
        save_row.pack(fill="x", padx=16, pady=12)
        ctk.CTkButton(
            save_row, text="Save Balances",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=36, width=160,
            command=self._save_balances,
        ).pack(side="left")
        self._balances_saved_lbl = ctk.CTkLabel(
            save_row, text="", font=FONT_SMALL, text_color=POSITIVE,
        )
        self._balances_saved_lbl.pack(side="left", padx=14)

    # ------------------------------------------------------------------
    # Settings tab
    # ------------------------------------------------------------------

    def _build_settings_tab(self, parent: ctk.CTkFrame):
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 0))

        ctk.CTkLabel(top, text="CBS Sports Login",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            top,
            text="Enter your CBS Sports email and password. They are saved on this Mac.",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", pady=(4, 14))

        cred = ctk.CTkFrame(parent, fg_color=BG_MAIN, corner_radius=8)
        cred.pack(fill="x", padx=16, pady=(0, 16))

        inner = ctk.CTkFrame(cred, fg_color="transparent")
        inner.pack(fill="x", padx=20, pady=18)
        inner.columnconfigure(1, weight=1)

        ctk.CTkLabel(inner, text="Email / Username:", font=FONT_BODY,
                     text_color=FG_PRIMARY, width=160, anchor="w").grid(
            row=0, column=0, sticky="w", pady=8)
        self._username_var = ctk.StringVar()
        ctk.CTkEntry(
            inner, textvariable=self._username_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6,
        ).grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=8)

        ctk.CTkLabel(inner, text="Password:", font=FONT_BODY,
                     text_color=FG_PRIMARY, width=160, anchor="w").grid(
            row=1, column=0, sticky="w", pady=8)
        self._password_var = ctk.StringVar()
        ctk.CTkEntry(
            inner, textvariable=self._password_var, show="●",
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6,
        ).grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=8)

        conn_row = ctk.CTkFrame(parent, fg_color="transparent")
        conn_row.pack(fill="x", padx=16)
        ctk.CTkButton(
            conn_row, text="Connect to CBS Sports",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=38, width=220,
            command=self._do_login,
        ).pack(side="left")
        self._conn_status_lbl = ctk.CTkLabel(
            conn_row, text="", font=FONT_BODY, text_color=FG_DIM,
        )
        self._conn_status_lbl.pack(side="left", padx=16)

        # Year selector
        yr_card = ctk.CTkFrame(parent, fg_color=BG_MAIN, corner_radius=8)
        yr_card.pack(fill="x", padx=16, pady=16)
        yr = ctk.CTkFrame(yr_card, fg_color="transparent")
        yr.pack(fill="x", padx=20, pady=14)

        ctk.CTkLabel(yr, text="Season Year:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._year_var = ctk.StringVar(value=str(datetime.now().year))
        ctk.CTkEntry(
            yr, textvariable=self._year_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=80,
        ).pack(side="left", padx=(8, 14))
        ctk.CTkLabel(
            yr, text="(change if fetching a different season)",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(side="left")

        # About
        about = ctk.CTkFrame(parent, fg_color=BG_MAIN, corner_radius=8)
        about.pack(fill="x", padx=16, pady=(0, 16))
        ab = ctk.CTkFrame(about, fg_color="transparent")
        ab.pack(fill="x", padx=20, pady=14)
        ctk.CTkLabel(ab, text="About", font=FONT_SUBHEADER,
                     text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            ab,
            text="AYRL Moves & Money Generator\n"
                 "Scrapes weekly transactions from CBS Sports and produces\n"
                 "the commissioner's Excel Moves & Money report.\n\nQuestions? Ask John.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left",
        ).pack(anchor="w", pady=(4, 0))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _load_saved_values(self):
        self._username_var.set(self._cfg.get("username", ""))
        if self._cfg.get("save_password"):
            self._password_var.set(self._cfg.get("password", ""))

    def _set_status(self, msg: str):
        self._status_var.set(msg)

    def _set_connected(self, n_tx: int, year: int):
        txt = f"● Connected — {n_tx} transactions loaded ({year})"
        self._conn_label.configure(text=txt, text_color=POSITIVE)
        self._conn_status_lbl.configure(text="Connected!", text_color=POSITIVE)
        self._step1_detail.configure(
            text=f"Connected to CBS Sports. {n_tx} transactions loaded for {year}.",
            text_color=POSITIVE,
        )

    def _set_this_week(self):
        today  = datetime.now()
        monday = today - timedelta(days=today.weekday())
        self._date_from_var.set(monday.strftime("%m/%d/%Y"))
        self._date_to_var.set(today.strftime("%m/%d/%Y"))
        self._week_label_var.set(today.strftime("%B %-d"))
        self._year_var.set(str(today.year))

    def _get_date_range(self):
        fmt = "%m/%d/%Y"
        raw_from = self._date_from_var.get().strip()
        raw_to   = self._date_to_var.get().strip()
        if not raw_from or not raw_to:
            raise ValueError("Please enter both a From and To date.")
        try:
            start = datetime.strptime(raw_from, fmt)
        except ValueError:
            raise ValueError(f"'{raw_from}' is not a valid date. Use MM/DD/YYYY format.")
        try:
            end = datetime.strptime(raw_to, fmt)
            end = end.replace(hour=23, minute=59, second=59)
        except ValueError:
            raise ValueError(f"'{raw_to}' is not a valid date. Use MM/DD/YYYY format.")
        return start, end

    def _get_team_balances(self) -> tuple[dict, list[str]]:
        """Build starting balances from the UI fields.

        Merges in the season-persistent has_paid_25 flag (the one-time $25
        IL-slot fee) from the stored config, since the UI has no field for
        it. Returns (balances, bad_teams) where bad_teams lists teams whose
        units/deposit could not be parsed and were reset to season defaults
        (100 units / $175).
        """
        saved_balances = self._cfg.get("balances", {})
        balances = {}
        bad_teams: list[str] = []
        for team, v in self._balance_vars.items():
            try:
                units = int(v["units"].get())
            except ValueError:
                units = 100
                bad_teams.append(team)
            try:
                deposit = float(v["deposit"].get())
            except ValueError:
                deposit = 175.0
                if team not in bad_teams:
                    bad_teams.append(team)
            saved = saved_balances.get(team, {})
            balances[team] = {
                "units": units,
                "deposit": deposit,
                "has_paid_25": bool(saved.get("has_paid_25", False)),
            }
        return balances, bad_teams

    def _warn_bad_balances(self, bad_teams: list[str]):
        """Surface a visible warning when balance fields could not be parsed."""
        if not bad_teams:
            return
        names = ", ".join(bad_teams)
        messagebox.showwarning(
            "Check Team Balances",
            "These teams had unreadable units/deposit values and were reset\n"
            f"to season defaults (100 units / $175):\n\n{names}\n\n"
            "If that is wrong, fix them on the Team Balances tab before generating.",
        )
        self._set_status(f"Warning: balances reset to defaults for: {names}")

    def _reset_balances(self):
        if not messagebox.askyesno(
            "Reset Balances",
            "Reset ALL teams to 100 units and $175 deposit?\n\n"
            "Only do this at the start of a new season.",
        ):
            return
        for v in self._balance_vars.values():
            v["units"].set("100")
            v["deposit"].set("175")

    def _save_balances(self):
        # Preserve the season-persistent has_paid_25 flag (the UI has no
        # field for it) so a manual save cannot wipe it from the config.
        saved = self._cfg.get("balances", {})
        balances = {
            team: {"units": v["units"].get(), "deposit": v["deposit"].get(),
                   "has_paid_25": bool(saved.get(team, {}).get("has_paid_25", False))}
            for team, v in self._balance_vars.items()
        }
        self._cfg["balances"] = balances
        _save_config(self._cfg)
        self._balances_saved_lbl.configure(text="Saved!")
        self.after(2500, lambda: self._balances_saved_lbl.configure(text=""))
        self._set_status("Team balances saved.")

    # ------------------------------------------------------------------
    # Deposit payments
    # ------------------------------------------------------------------

    def _add_deposit_payment(self):
        team       = self._dep_team_var.get().strip()
        amount_str = self._dep_amount_var.get().strip()
        note       = self._dep_note_var.get().strip() or "Deposit payment"

        if not team:
            messagebox.showwarning("Missing Team", "Please select a team.")
            return
        try:
            amount = float(amount_str.replace("$", "").replace(",", ""))
            if amount <= 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Invalid Amount",
                                   "Please enter a positive dollar amount (e.g. 200).")
            return

        payment = {"team": team, "amount": amount, "note": note}
        self._deposit_payments.append(payment)
        self._dep_tree.insert("", "end", values=(team, f"+${amount:.0f}", note))
        self._dep_amount_var.set("")
        self._dep_team_var.set("")
        self._set_status(f"Added deposit payment: {team} +${amount:.0f}")

    def _remove_deposit_payment(self):
        selected = self._dep_tree.selection()
        if not selected:
            messagebox.showinfo("Nothing Selected",
                                "Click a payment row first, then click Remove.")
            return
        # Collect indices first, then remove in reverse order to avoid shifting
        items_with_idx = [(self._dep_tree.index(item), item) for item in selected]
        for idx, item in sorted(items_with_idx, reverse=True):
            self._dep_tree.delete(item)
            if idx < len(self._deposit_payments):
                self._deposit_payments.pop(idx)

    # ------------------------------------------------------------------
    # Login
    # ------------------------------------------------------------------

    def _do_login_silent(self):
        self._do_login(silent=True)

    def _do_login(self, silent=False):
        username = self._username_var.get().strip()
        password = self._password_var.get().strip()

        if not username or not password:
            if not silent:
                messagebox.showwarning(
                    "Missing Login",
                    "Please enter your CBS Sports email and password in the Settings tab.",
                )
            return

        self._conn_label.configure(text="● Connecting...", text_color=GOLD)
        self._conn_status_lbl.configure(text="Connecting...", text_color=GOLD)
        self._set_status("Connecting to CBS Sports — please wait...")

        def _thread():
            try:
                _ensure_ayrl_path()
                from scraper import login, fetch_transactions, parse_transactions
                session = login(username, password)
                self._session = session

                year = int(self._year_var.get() or datetime.now().year)
                self.after(0, lambda: self._set_status(
                    f"Connected! Loading {year} transactions..."))
                html = fetch_transactions(session, year)
                self._all_transactions = parse_transactions(html)

                self._cfg["username"]      = username
                self._cfg["save_password"] = True
                self._cfg["password"]      = password
                _save_config(self._cfg)

                self.after(0, lambda: self._set_connected(
                    len(self._all_transactions), year))
                self.after(0, lambda: self._set_status(
                    f"Ready! {len(self._all_transactions)} transactions loaded for {year}. "
                    "Go to Step 2 to choose your week."
                ))

            except Exception as e:
                msg = str(e)
                self.after(0, lambda: self._conn_label.configure(
                    text="● Connection failed", text_color=RED))
                self.after(0, lambda: self._conn_status_lbl.configure(
                    text=f"Failed: {msg}", text_color=RED))
                self.after(0, lambda: self._set_status(f"Login failed: {msg}"))
                if not silent:
                    self.after(0, lambda: messagebox.showerror(
                        "Login Failed",
                        f"Could not connect to CBS Sports.\n\n{msg}\n\n"
                        "Please check your email and password in Settings.",
                    ))

        threading.Thread(target=_thread, daemon=True).start()

    # ------------------------------------------------------------------
    # Preview
    # ------------------------------------------------------------------

    def _do_preview(self):
        if not self._all_transactions:
            messagebox.showinfo(
                "Not Connected",
                "Please go to the Settings tab, enter your CBS Sports login,\n"
                "and click 'Connect to CBS Sports' first.",
            )
            return

        try:
            start, end = self._get_date_range()
        except ValueError as e:
            messagebox.showerror("Date Error", str(e))
            return

        _ensure_ayrl_path()
        from scraper import filter_by_date_range
        from fee_calculator import build_team_summary

        filtered           = filter_by_date_range(self._all_transactions, start, end)
        balances, bad_teams = self._get_team_balances()
        self._warn_bad_balances(bad_teams)
        rows, _            = build_team_summary(filtered, balances, self._deposit_payments)

        for item in self._preview_tree.get_children():
            self._preview_tree.delete(item)

        for i, r in enumerate(rows):
            cost_str = (
                f"+${r['deposit_amount']:.0f}" if r.get("is_deposit")
                else (f"${r['deposit_cost']:.0f}" if r["deposit_cost"] else "—")
            )
            bid_str = str(r["units_bid"]) if r["units_bid"] else "—"
            tag = "alt" if i % 2 else ""
            self._preview_tree.insert("", "end", tags=(tag,), values=(
                r.get("effective_str") or r.get("date_str", ""),
                r["team"],
                r["move_type"],
                r.get("player_acquired") or "",
                r.get("player_dropped")  or "",
                bid_str,
                cost_str,
            ))

        n_moves = len(rows)
        n_tx    = len(filtered)
        n_dep   = len(self._deposit_payments)
        self._preview_summary.configure(
            text=f"{n_moves} moves from {n_tx} transactions"
                 + (f"  +  {n_dep} deposit payment(s)" if n_dep else "")
        )
        self._set_status(
            f"Preview ready: {n_moves} moves, "
            f"{start.strftime('%b %-d')} – {end.strftime('%b %-d, %Y')}"
        )

    # ------------------------------------------------------------------
    # Generate
    # ------------------------------------------------------------------

    def _do_generate(self):
        if not self._all_transactions:
            messagebox.showinfo(
                "Not Connected",
                "Please connect to CBS Sports first (Settings tab).",
            )
            return

        try:
            start, end = self._get_date_range()
        except ValueError as e:
            messagebox.showerror("Date Error", str(e))
            return

        week_label = self._week_label_var.get().strip() or end.strftime("%B %-d")
        default_name = f"AYRL Moves & Money - {week_label.replace(' ', '_')}.xlsx"

        out_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel Workbook", "*.xlsx")],
            initialfile=default_name,
            initialdir=Path.home() / "Desktop",
            title="Save Moves & Money Spreadsheet",
        )
        if not out_path:
            return

        # Read balances (and warn about unparseable fields) on the main
        # thread so the messagebox is safe and the user sees it before the
        # sheet is built.
        balances, bad_teams = self._get_team_balances()
        self._warn_bad_balances(bad_teams)

        self._set_status("Generating spreadsheet — please wait...")

        def _thread():
            try:
                _ensure_ayrl_path()
                from scraper import filter_by_date_range
                from fee_calculator import build_team_summary
                from spreadsheet import generate_spreadsheet

                filtered = filter_by_date_range(self._all_transactions, start, end)
                rows, final_balances = build_team_summary(
                    filtered, balances, self._deposit_payments)

                # Season deposit pool for the control-total row. Manual
                # deposit payments add new money to the escrow pool, so the
                # pool grows by the same amount (mirrors run_weekly_auto.py).
                pool = self._cfg.get("season_deposit_pool")
                deposit_total_added = round(
                    sum(float(d["amount"]) for d in self._deposit_payments), 2)
                if pool is not None and deposit_total_added:
                    pool = round(pool + deposit_total_added, 2)

                path = generate_spreadsheet(rows, final_balances, week_label,
                                            out_path, season_deposit_pool=pool)

                # Persist updated end-of-week balances (has_paid_25 is the
                # season-persistent $25 IL-slot flag and must carry forward,
                # same schema as generate_weekly.py / run_weekly_auto.py).
                new_bal = {
                    team: {"units": str(v["units"]),
                           "deposit": str(v["deposit"]),
                           "has_paid_25": bool(v.get("has_paid_25", False))}
                    for team, v in final_balances.items()
                }
                self._cfg["balances"] = new_bal
                if deposit_total_added and pool is not None:
                    self._cfg["season_deposit_pool"] = pool
                _save_config(self._cfg)

                # Update balance fields in UI
                def _update_ui():
                    for team, v in final_balances.items():
                        if team in self._balance_vars:
                            self._balance_vars[team]["units"].set(str(v["units"]))
                            self._balance_vars[team]["deposit"].set(f"{v['deposit']:.0f}")
                    # Clear deposit payments for next week
                    self._deposit_payments.clear()
                    for item in self._dep_tree.get_children():
                        self._dep_tree.delete(item)
                    self._set_status(
                        f"Done! Saved: {Path(out_path).name}  —  Balances updated for next week."
                    )
                    messagebox.showinfo(
                        "All Done!",
                        f"Spreadsheet saved and opened:\n\n{path.name}\n\n"
                        f"Team balances updated automatically.\n"
                        f"Next week they will be pre-filled.",
                    )
                    os.system(f'open "{path}"')

                self.after(0, _update_ui)

            except Exception as e:
                import traceback
                tb = traceback.format_exc()
                self.after(0, lambda: messagebox.showerror(
                    "Something went wrong",
                    f"The spreadsheet could not be generated.\n\nError: {e}\n\n"
                    f"Please contact John with the details below:\n{tb}",
                ))
                self.after(0, lambda: self._set_status(f"Error: {e}"))

        threading.Thread(target=_thread, daemon=True).start()


# ---------------------------------------------------------------------------
# Layout helper
# ---------------------------------------------------------------------------

def _accent_bar(parent: ctk.CTkFrame, color: str):
    """Vertical 4px accent bar on the left of a card frame."""
    ctk.CTkFrame(parent, width=4, corner_radius=0, fg_color=color).pack(
        side="left", fill="y",
    )
