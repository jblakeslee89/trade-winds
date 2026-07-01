"""
AYRL Moves & Money Generator
macOS desktop app (Tkinter) — commissioner-friendly edition

Usage:  python3 app.py
Or:     double-click AYRL Tool.app
"""

import json
import os
import sys
import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

# ── Local modules ──────────────────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent))
from scraper import (
    login, fetch_transactions, parse_transactions, filter_by_date_range,
    session_from_cookies, session_from_saved_cookies, session_from_browser,
    session_from_webview, get_session_cookies, verify_session,
)
from fee_calculator import build_team_summary
from spreadsheet import generate_spreadsheet

# ── Config ─────────────────────────────────────────────────────────────────────
CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"

KNOWN_TEAMS = [
    "Big Reds Roids", "Bombers", "Boulders", "Gems", "Globetrotters",
    "Hanover Shoes", "Lancers", "Legacy", "OGs", "Stompers",
    "Trade Winds", "Yankees",
]

# ── Fonts & colours ────────────────────────────────────────────────────────────
FONT_TITLE  = ("Helvetica Neue", 22, "bold")
FONT_H2     = ("Helvetica Neue", 14, "bold")
FONT_BODY   = ("Helvetica Neue", 13)
FONT_SMALL  = ("Helvetica Neue", 11)
FONT_BTN    = ("Helvetica Neue", 13, "bold")
FONT_MONO   = ("Menlo", 11)

CLR_BG      = "#F5F5F7"   # macOS light grey
CLR_CARD    = "#FFFFFF"
CLR_BORDER  = "#D1D1D6"
CLR_BLUE    = "#0071E3"   # Apple blue
CLR_GREEN   = "#34C759"
CLR_RED     = "#FF3B30"
CLR_ORANGE  = "#FF9500"
CLR_TEXT    = "#1C1C1E"
CLR_MUTED   = "#6E6E73"
CLR_ROW_ALT = "#F2F2F7"


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text())
        except Exception:
            pass
    return {}


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))


# ── Reusable widgets ───────────────────────────────────────────────────────────

def card(parent, **kwargs) -> tk.Frame:
    """A white rounded-looking card frame."""
    f = tk.Frame(parent, bg=CLR_CARD,
                 highlightbackground=CLR_BORDER, highlightthickness=1,
                 **kwargs)
    return f


def big_button(parent, text, command, color=CLR_BLUE, width=22) -> tk.Button:
    return tk.Button(
        parent, text=text, command=command,
        font=FONT_BTN, bg=color, fg="white",
        activebackground=color, activeforeground="white",
        relief="flat", cursor="hand2",
        padx=18, pady=10, width=width,
    )


def label(parent, text, font=FONT_BODY, fg=CLR_TEXT, **kw) -> tk.Label:
    return tk.Label(parent, text=text, font=font, fg=fg, bg=parent["bg"], **kw)


def section_label(parent, text) -> tk.Label:
    return label(parent, text, font=FONT_H2)


# ── Main application ───────────────────────────────────────────────────────────

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AYRL Moves & Money")
        self.configure(bg=CLR_BG)
        self.minsize(860, 700)
        self.resizable(True, True)

        # Try to set a nice window icon (fails silently if no icon file)
        try:
            icon_path = Path(__file__).parent / "icon.png"
            if icon_path.exists():
                img = tk.PhotoImage(file=str(icon_path))
                self.iconphoto(True, img)
        except Exception:
            pass

        self.cfg = load_config()
        self._session = None
        self._all_transactions: list[dict] = []
        # Manual deposit payments added by the commissioner this week
        # List of {"team": str, "amount": float, "note": str}
        self._deposit_payments: list[dict] = []

        # Exclusion tracking: lets the user exclude commissioner-voided
        # transactions before generating the spreadsheet
        self._preview_filtered: list[dict] = []   # raw CBS txs from last preview
        self._preview_rows: list[dict] = []        # display rows from last preview
        self._excluded_tx_indices: set[int] = set()  # indices into _preview_filtered

        # Drop reclassifications (e.g. BL = bereavement, PL = paternity).
        # Keyed by (team_lc, player_lc) -> display label. Applied by converting
        # the underlying Drop to an IL ($5 fee) and relabeling the row.
        self._reclass_labels: dict[tuple[str, str], str] = {}

        # Trade counterparties: CBS only records the receiving side of a trade.
        # When a trade is partly for FAAB units, the team that sent the player
        # (and got units back) needs a synthetic row added.
        # Each entry: {"team": counter_team, "player": player_sent, "units": int}
        self._trade_counters: list[dict] = []

        self._build_ui()
        self._load_saved_values()

        # Auto-connect if credentials are saved
        if self.cfg.get("save_password") and self.cfg.get("username") and self.cfg.get("password"):
            self.after(400, self._do_login_silent)

    # ── UI construction ────────────────────────────────────────────────────────

    def _build_ui(self):
        # ── Header bar ────────────────────────────────────────────────────────
        header = tk.Frame(self, bg="#1C1C1E", pady=14)
        header.pack(fill="x")

        label(header, "⚾  AYRL Moves & Money", font=("Helvetica Neue", 18, "bold"),
              fg="white").pack(side="left", padx=20)

        self._conn_dot = label(header, "●  Not connected",
                               font=FONT_SMALL, fg="#FF9500")
        self._conn_dot.pack(side="right", padx=20)

        # ── Main notebook ─────────────────────────────────────────────────────
        style = ttk.Style()
        style.theme_use("default")
        style.configure("TNotebook", background=CLR_BG, borderwidth=0)
        style.configure("TNotebook.Tab", font=FONT_BODY, padding=[16, 8],
                        background=CLR_BG, foreground=CLR_MUTED)
        style.map("TNotebook.Tab",
                  background=[("selected", CLR_CARD)],
                  foreground=[("selected", CLR_BLUE)])

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=0, pady=0)

        self._tab_generate  = tk.Frame(nb, bg=CLR_BG)
        self._tab_deposits  = tk.Frame(nb, bg=CLR_BG)
        self._tab_balances  = tk.Frame(nb, bg=CLR_BG)
        self._tab_settings  = tk.Frame(nb, bg=CLR_BG)

        nb.add(self._tab_generate, text="  Generate Report  ")
        nb.add(self._tab_deposits, text="  Deposit Payments  ")
        nb.add(self._tab_balances, text="  Team Balances  ")
        nb.add(self._tab_settings, text="  Settings  ")

        self._build_generate_tab()
        self._build_deposits_tab()
        self._build_balances_tab()
        self._build_settings_tab()

        # ── Status bar ────────────────────────────────────────────────────────
        status_frame = tk.Frame(self, bg="#E5E5EA", pady=5)
        status_frame.pack(fill="x", side="bottom")
        self._status_var = tk.StringVar(value="Welcome!  Open Settings to enter your CBS Sports login.")
        tk.Label(status_frame, textvariable=self._status_var,
                 font=FONT_SMALL, fg=CLR_MUTED, bg="#E5E5EA",
                 anchor="w", padx=12).pack(fill="x")

    # ── Generate tab ──────────────────────────────────────────────────────────

    def _build_generate_tab(self):
        f = self._tab_generate

        # ── Scrollable content ────────────────────────────────────────────────
        canvas = tk.Canvas(f, bg=CLR_BG, highlightthickness=0)
        vsb = ttk.Scrollbar(f, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(canvas, bg=CLR_BG)
        cw = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _resize(e):
            canvas.itemconfig(cw, width=e.width)
        canvas.bind("<Configure>", _resize)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        pad = {"padx": 24, "pady": 8}

        # ── Step 1: Connection status ─────────────────────────────────────────
        s1 = card(inner)
        s1.pack(fill="x", **pad)
        tk.Frame(s1, bg=CLR_BLUE, width=4).pack(side="left", fill="y")
        body1 = tk.Frame(s1, bg=CLR_CARD)
        body1.pack(side="left", fill="both", expand=True, padx=16, pady=14)

        label(body1, "Step 1 — Connect to CBS Sports", font=FONT_H2).pack(anchor="w")
        self._step1_detail = label(
            body1,
            "Go to the Settings tab to enter your login, then click Connect.",
            font=FONT_SMALL, fg=CLR_MUTED,
        )
        self._step1_detail.pack(anchor="w", pady=(2, 0))

        # ── Step 2: Pick the week ─────────────────────────────────────────────
        s2 = card(inner)
        s2.pack(fill="x", **pad)
        tk.Frame(s2, bg=CLR_BLUE, width=4).pack(side="left", fill="y")
        body2 = tk.Frame(s2, bg=CLR_CARD)
        body2.pack(side="left", fill="both", expand=True, padx=16, pady=14)

        label(body2, "Step 2 — Choose the Week", font=FONT_H2).pack(anchor="w")
        label(body2,
              "Enter the Monday–Sunday date range for this week's report.",
              font=FONT_SMALL, fg=CLR_MUTED).pack(anchor="w", pady=(2, 10))

        row_dates = tk.Frame(body2, bg=CLR_CARD)
        row_dates.pack(anchor="w")

        label(row_dates, "From:", font=FONT_BODY).grid(row=0, column=0, sticky="w", padx=(0, 6))
        self._date_from_var = tk.StringVar()
        tk.Entry(row_dates, textvariable=self._date_from_var,
                 font=FONT_BODY, width=12,
                 relief="solid", bd=1).grid(row=0, column=1, padx=(0, 18))

        label(row_dates, "To:", font=FONT_BODY).grid(row=0, column=2, sticky="w", padx=(0, 6))
        self._date_to_var = tk.StringVar()
        tk.Entry(row_dates, textvariable=self._date_to_var,
                 font=FONT_BODY, width=12,
                 relief="solid", bd=1).grid(row=0, column=3, padx=(0, 18))

        label(row_dates, "Label:", font=FONT_BODY).grid(row=0, column=4, sticky="w", padx=(0, 6))
        self._week_label_var = tk.StringVar()
        label_entry = tk.Entry(row_dates, textvariable=self._week_label_var,
                               font=FONT_BODY, width=12, relief="solid", bd=1)
        label_entry.grid(row=0, column=5, padx=(0, 18))
        label(row_dates, '(e.g. "June 15")', font=FONT_SMALL,
              fg=CLR_MUTED).grid(row=0, column=6, sticky="w")

        self._year_var = tk.StringVar(value=str(datetime.now().year))

        tk.Button(
            body2, text="📅  Set to This Week", font=FONT_SMALL,
            command=self._set_this_week, relief="flat", cursor="hand2",
            bg="#E5E5EA", fg=CLR_TEXT, padx=10, pady=4,
        ).pack(anchor="w", pady=(10, 0))

        # ── Step 3: Preview ───────────────────────────────────────────────────
        s3 = card(inner)
        s3.pack(fill="x", **pad)
        tk.Frame(s3, bg=CLR_BLUE, width=4).pack(side="left", fill="y")
        body3 = tk.Frame(s3, bg=CLR_CARD)
        body3.pack(side="left", fill="both", expand=True, padx=16, pady=14)

        label(body3, "Step 3 — Preview Transactions", font=FONT_H2).pack(anchor="w")
        label(body3,
              "Check the list before generating. If anything looks wrong, add deposit payments on the Deposit Payments tab.",
              font=FONT_SMALL, fg=CLR_MUTED).pack(anchor="w", pady=(2, 10))

        big_button(body3, "🔍  Preview Transactions", self._do_preview,
                   color="#636366", width=24).pack(anchor="w")

        # Preview table
        tree_frame = tk.Frame(body3, bg=CLR_CARD)
        tree_frame.pack(fill="x", pady=(12, 0))

        cols = ("date", "team", "move", "acquired", "dropped", "bid", "cost")
        self._preview_tree = ttk.Treeview(
            tree_frame, columns=cols, show="headings", height=10,
            selectmode="extended",
        )
        col_cfg = [
            ("date",     "Date",           90,  "center"),
            ("team",     "Team",          130,  "w"),
            ("move",     "Move Type",      80,  "center"),
            ("acquired", "Player Added",  160,  "w"),
            ("dropped",  "Player Dropped/IR'd", 160, "w"),
            ("bid",      "Units Bid",      70,  "center"),
            ("cost",     "Fee",            60,  "center"),
        ]
        style = ttk.Style()
        style.configure("Treeview", font=FONT_SMALL, rowheight=22)
        style.configure("Treeview.Heading", font=("Helvetica Neue", 11, "bold"))
        self._preview_tree.tag_configure("alt", background=CLR_ROW_ALT)
        self._preview_tree.tag_configure("excluded", foreground="#AEAEB2")

        for cid, heading, width, anchor in col_cfg:
            self._preview_tree.heading(cid, text=heading)
            self._preview_tree.column(cid, width=width, anchor=anchor, stretch=False)

        vsb2 = ttk.Scrollbar(tree_frame, orient="vertical",
                              command=self._preview_tree.yview)
        self._preview_tree.configure(yscrollcommand=vsb2.set)
        self._preview_tree.pack(side="left", fill="x", expand=True)
        vsb2.pack(side="right", fill="y")

        self._preview_summary = label(body3, "", font=FONT_SMALL, fg=CLR_MUTED)
        self._preview_summary.pack(anchor="w", pady=(6, 0))

        # Exclude / Restore buttons
        excl_row = tk.Frame(body3, bg=CLR_CARD)
        excl_row.pack(anchor="w", pady=(8, 0))

        tk.Button(excl_row, text="❌  Exclude Selected", font=FONT_SMALL,
                  command=self._exclude_selected,
                  bg="#FF3B30", fg="white", activebackground="#FF3B30",
                  activeforeground="white", relief="flat", cursor="hand2",
                  padx=10, pady=4).pack(side="left")

        tk.Button(excl_row, text="↩  Restore All", font=FONT_SMALL,
                  command=self._restore_excluded,
                  bg="#E5E5EA", fg=CLR_TEXT, activebackground="#E5E5EA",
                  relief="flat", cursor="hand2",
                  padx=10, pady=4).pack(side="left", padx=(8, 0))

        self._excl_count_lbl = label(excl_row, "", font=FONT_SMALL, fg=CLR_ORANGE)
        self._excl_count_lbl.pack(side="left", padx=(12, 0))

        # ── Step 3.5: Adjustments (reclassify drops + trade unit counterparties) ─
        s35 = card(inner)
        s35.pack(fill="x", **pad)
        tk.Frame(s35, bg=CLR_ORANGE, width=4).pack(side="left", fill="y")
        body35 = tk.Frame(s35, bg=CLR_CARD)
        body35.pack(side="left", fill="both", expand=True, padx=16, pady=14)

        label(body35, "Step 3½ — Adjustments", font=FONT_H2).pack(anchor="w")
        label(body35,
              "Reclassify drops (bereavement, paternity, etc.) and record FAAB units "
              "exchanged in trades. CBS doesn't track these automatically.",
              font=FONT_SMALL, fg=CLR_MUTED).pack(anchor="w", pady=(2, 10))

        # Drop reclassifications
        reclass_frame = tk.Frame(body35, bg=CLR_CARD)
        reclass_frame.pack(fill="x", pady=(4, 10))
        label(reclass_frame, "Reclassify Drops", font=("Helvetica Neue", 12, "bold")).pack(anchor="w")
        label(reclass_frame,
              "Convert a $25 Drop into a $5 reserve move with a custom label.",
              font=FONT_SMALL, fg=CLR_MUTED).pack(anchor="w", pady=(0, 6))

        rc_list_frame = tk.Frame(reclass_frame, bg=CLR_CARD)
        rc_list_frame.pack(fill="x")
        self._reclass_listbox = tk.Listbox(
            rc_list_frame, font=FONT_SMALL, height=3,
            relief="solid", bd=1, selectmode="single",
        )
        self._reclass_listbox.pack(side="left", fill="x", expand=True)
        rc_btns = tk.Frame(rc_list_frame, bg=CLR_CARD)
        rc_btns.pack(side="left", padx=(8, 0))
        tk.Button(rc_btns, text="＋ Add", font=FONT_SMALL,
                  command=self._add_reclassification,
                  bg=CLR_BLUE, fg="white", activebackground=CLR_BLUE,
                  activeforeground="white", relief="flat", cursor="hand2",
                  padx=10, pady=4).pack(fill="x")
        tk.Button(rc_btns, text="× Remove", font=FONT_SMALL,
                  command=self._remove_reclassification,
                  bg="#E5E5EA", fg=CLR_TEXT, relief="flat", cursor="hand2",
                  padx=10, pady=4).pack(fill="x", pady=(4, 0))

        # Trade counterparties
        trade_frame = tk.Frame(body35, bg=CLR_CARD)
        trade_frame.pack(fill="x", pady=(8, 0))
        label(trade_frame, "Trade Counterparties (FAAB units)",
              font=("Helvetica Neue", 12, "bold")).pack(anchor="w")
        label(trade_frame,
              "Detected trades appear here. Enter the FAAB units the sending team received, "
              "or leave blank if the trade was player-for-player.",
              font=FONT_SMALL, fg=CLR_MUTED).pack(anchor="w", pady=(0, 6))

        self._trade_rows_frame = tk.Frame(trade_frame, bg=CLR_CARD)
        self._trade_rows_frame.pack(fill="x")
        # Trade rows are repopulated by _refresh_preview_display.
        # Each row holds: {"team": str, "player": str, "units_var": StringVar}
        self._trade_row_widgets: list[dict] = []
        self._trade_empty_lbl = label(
            self._trade_rows_frame,
            "(No trades detected. Click 'Preview Transactions' first.)",
            font=FONT_SMALL, fg=CLR_MUTED,
        )
        self._trade_empty_lbl.pack(anchor="w")

        # ── Step 4: Generate ──────────────────────────────────────────────────
        s4 = card(inner)
        s4.pack(fill="x", **pad)
        tk.Frame(s4, bg=CLR_GREEN, width=4).pack(side="left", fill="y")
        body4 = tk.Frame(s4, bg=CLR_CARD)
        body4.pack(side="left", fill="both", expand=True, padx=16, pady=14)

        label(body4, "Step 4 — Generate the Spreadsheet", font=FONT_H2).pack(anchor="w")
        label(body4,
              "Creates the Excel file and opens it automatically. Team balances are saved for next week.",
              font=FONT_SMALL, fg=CLR_MUTED).pack(anchor="w", pady=(2, 10))

        big_button(body4, "✅  Generate Excel Spreadsheet",
                   self._do_generate, color=CLR_GREEN, width=28).pack(anchor="w")

    # ── Deposit Payments tab ───────────────────────────────────────────────────

    def _build_deposits_tab(self):
        f = self._tab_deposits

        top = tk.Frame(f, bg=CLR_BG)
        top.pack(fill="x", padx=24, pady=20)

        section_label(top, "Deposit Payments This Week").pack(anchor="w")
        label(top,
              "When a team pays their deposit (or catches up on fees), record it here.\n"
              "It will appear as a '+$amount' row in the spreadsheet and increase their deposit balance.",
              font=FONT_SMALL, fg=CLR_MUTED, justify="left").pack(anchor="w", pady=(4, 0))

        # ── Add payment form ──────────────────────────────────────────────────
        form_card = card(f)
        form_card.pack(fill="x", padx=24, pady=(0, 12))

        form = tk.Frame(form_card, bg=CLR_CARD, padx=16, pady=14)
        form.pack(fill="x")

        label(form, "Team:", font=FONT_BODY).grid(row=0, column=0, sticky="w", padx=(0, 8))
        self._dep_team_var = tk.StringVar()
        team_cb = ttk.Combobox(form, textvariable=self._dep_team_var,
                               values=KNOWN_TEAMS, font=FONT_BODY,
                               state="readonly", width=20)
        team_cb.grid(row=0, column=1, padx=(0, 20), sticky="w")

        label(form, "Amount ($):", font=FONT_BODY).grid(row=0, column=2, sticky="w", padx=(0, 8))
        self._dep_amount_var = tk.StringVar()
        tk.Entry(form, textvariable=self._dep_amount_var,
                 font=FONT_BODY, width=10,
                 relief="solid", bd=1).grid(row=0, column=3, padx=(0, 20))

        label(form, "Note (optional):", font=FONT_BODY).grid(row=0, column=4, sticky="w", padx=(0, 8))
        self._dep_note_var = tk.StringVar(value="Deposit payment")
        tk.Entry(form, textvariable=self._dep_note_var,
                 font=FONT_BODY, width=20,
                 relief="solid", bd=1).grid(row=0, column=5, padx=(0, 20))

        big_button(form, "➕  Add Payment", self._add_deposit_payment,
                   color=CLR_BLUE, width=14).grid(row=0, column=6)

        # ── Payments list ─────────────────────────────────────────────────────
        list_frame = tk.Frame(f, bg=CLR_BG)
        list_frame.pack(fill="both", expand=True, padx=24, pady=4)

        cols = ("team", "amount", "note")
        self._dep_tree = ttk.Treeview(list_frame, columns=cols,
                                      show="headings", height=12)
        self._dep_tree.heading("team",   text="Team")
        self._dep_tree.heading("amount", text="Amount")
        self._dep_tree.heading("note",   text="Note")
        self._dep_tree.column("team",   width=200, anchor="w")
        self._dep_tree.column("amount", width=100, anchor="center")
        self._dep_tree.column("note",   width=300, anchor="w")
        self._dep_tree.pack(side="left", fill="both", expand=True)

        vsb = ttk.Scrollbar(list_frame, orient="vertical",
                             command=self._dep_tree.yview)
        self._dep_tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")

        btn_row = tk.Frame(f, bg=CLR_BG)
        btn_row.pack(fill="x", padx=24, pady=8)
        tk.Button(btn_row, text="🗑  Remove Selected", font=FONT_SMALL,
                  command=self._remove_deposit_payment, relief="flat",
                  bg="#FF3B30", fg="white", padx=10, pady=6,
                  cursor="hand2").pack(side="left")
        label(btn_row,
              "Payments here only apply to this week's report and are cleared after generating.",
              font=FONT_SMALL, fg=CLR_MUTED).pack(side="left", padx=16)

    # ── Team Balances tab ─────────────────────────────────────────────────────

    def _build_balances_tab(self):
        f = self._tab_balances

        top = tk.Frame(f, bg=CLR_BG)
        top.pack(fill="x", padx=24, pady=20)

        section_label(top, "Starting Balances for This Week").pack(anchor="w")
        label(top,
              "These are each team's units and deposit balance at the START of the week.\n"
              "After you generate a report they update automatically for next time.",
              font=FONT_SMALL, fg=CLR_MUTED, justify="left").pack(anchor="w", pady=(4, 0))

        btn_row = tk.Frame(f, bg=CLR_BG)
        btn_row.pack(fill="x", padx=24, pady=(0, 8))

        tk.Button(btn_row, text="↺  Reset All to Season Defaults (100 units / $175)",
                  font=FONT_SMALL, command=self._reset_balances,
                  relief="flat", bg="#E5E5EA", fg=CLR_TEXT,
                  padx=10, pady=6, cursor="hand2").pack(side="left")

        # Scrollable table of teams
        canvas_frame = tk.Frame(f, bg=CLR_BG)
        canvas_frame.pack(fill="both", expand=True, padx=24, pady=4)

        canvas = tk.Canvas(canvas_frame, bg=CLR_BG, highlightthickness=0)
        vsb = ttk.Scrollbar(canvas_frame, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(canvas, bg=CLR_BG)
        cw = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(cw, width=e.width))

        # Column headers
        hdr = tk.Frame(inner, bg=CLR_BG)
        hdr.pack(fill="x", pady=(0, 4))
        for col, (txt, w) in enumerate([
            ("Team", 220), ("Starting Units", 140), ("Starting Deposit ($)", 180)
        ]):
            label(hdr, txt, font=("Helvetica Neue", 12, "bold"),
                  fg=CLR_MUTED).grid(row=0, column=col, padx=(0, 20), sticky="w")

        self._balance_vars: dict[str, dict] = {}
        teams = self.cfg.get("teams", KNOWN_TEAMS)

        for i, team in enumerate(teams):
            saved = self.cfg.get("balances", {}).get(team, {})
            units_var   = tk.StringVar(value=str(saved.get("units",   100)))
            deposit_var = tk.StringVar(value=str(saved.get("deposit", 175)))

            row_bg = CLR_CARD if i % 2 == 0 else CLR_ROW_ALT
            row_frame = tk.Frame(inner, bg=row_bg, pady=4)
            row_frame.pack(fill="x")

            label(row_frame, team, font=FONT_BODY, fg=CLR_TEXT).grid(
                row=0, column=0, padx=(12, 20), sticky="w")
            tk.Entry(row_frame, textvariable=units_var,
                     font=FONT_BODY, width=8,
                     relief="solid", bd=1).grid(row=0, column=1, padx=(0, 20))
            tk.Entry(row_frame, textvariable=deposit_var,
                     font=FONT_BODY, width=10,
                     relief="solid", bd=1).grid(row=0, column=2, padx=(0, 20))

            self._balance_vars[team] = {"units": units_var, "deposit": deposit_var}

        save_row = tk.Frame(f, bg=CLR_BG)
        save_row.pack(fill="x", padx=24, pady=12)
        big_button(save_row, "💾  Save Balances", self._save_balances,
                   color=CLR_BLUE, width=18).pack(side="left")
        self._balances_saved_lbl = label(save_row, "", font=FONT_SMALL, fg=CLR_GREEN)
        self._balances_saved_lbl.pack(side="left", padx=14)

    # ── Settings tab ──────────────────────────────────────────────────────────

    def _build_settings_tab(self):
        f = self._tab_settings

        top = tk.Frame(f, bg=CLR_BG)
        top.pack(fill="x", padx=24, pady=20)
        section_label(top, "CBS Sports Login").pack(anchor="w")
        label(top,
              "Enter your CBS Sports email and password. They are saved securely on this Mac.",
              font=FONT_SMALL, fg=CLR_MUTED).pack(anchor="w", pady=(4, 0))

        cred_card = card(f)
        cred_card.pack(fill="x", padx=24, pady=(0, 16))
        cred = tk.Frame(cred_card, bg=CLR_CARD, padx=20, pady=18)
        cred.pack(fill="x")

        label(cred, "Email / Username:", font=FONT_BODY).grid(
            row=0, column=0, sticky="w", pady=8, padx=(0, 12))
        self._username_var = tk.StringVar()
        tk.Entry(cred, textvariable=self._username_var,
                 font=FONT_BODY, width=32,
                 relief="solid", bd=1).grid(row=0, column=1, sticky="ew", pady=8)

        label(cred, "Password:", font=FONT_BODY).grid(
            row=1, column=0, sticky="w", pady=8, padx=(0, 12))
        self._password_var = tk.StringVar()
        tk.Entry(cred, textvariable=self._password_var,
                 show="●", font=FONT_BODY, width=32,
                 relief="solid", bd=1).grid(row=1, column=1, sticky="ew", pady=8)

        cred.columnconfigure(1, weight=1)

        conn_row = tk.Frame(f, bg=CLR_BG)
        conn_row.pack(fill="x", padx=24)
        big_button(conn_row, "🌐  Log In with Browser",
                   self._do_webview_login, color=CLR_BLUE, width=26).pack(side="left")
        big_button(conn_row, "🔗  Connect",
                   self._do_login, color="#636366", width=14).pack(side="left", padx=(8, 0))

        self._conn_status_lbl = label(conn_row, "", font=FONT_BODY, fg=CLR_MUTED)
        self._conn_status_lbl.pack(side="left", padx=16)

        # ── Paste-cookies fallback ────────────────────────────────────────────
        fallback_card = card(f)
        fallback_card.pack(fill="x", padx=24, pady=(10, 0))
        fb = tk.Frame(fallback_card, bg=CLR_CARD, padx=20, pady=14)
        fb.pack(fill="x")

        label(fb, "Alternative: Paste Browser Cookies", font=FONT_H2).pack(anchor="w")
        label(fb,
              "If the buttons above don't work, log into CBS Sports in any browser,\n"
              "navigate to ayrl.baseball.cbssports.com, then open DevTools (⌥⌘I) →\n"
              "Network → click any request → copy the full 'Cookie:' header value.",
              font=FONT_SMALL, fg=CLR_MUTED, justify="left").pack(anchor="w", pady=(4, 8))

        big_button(fb, "📋  Paste Browser Cookies",
                   self._do_paste_cookies, color="#636366", width=24).pack(anchor="w")

        # Year selector
        yr_card = card(f)
        yr_card.pack(fill="x", padx=24, pady=16)
        yr = tk.Frame(yr_card, bg=CLR_CARD, padx=20, pady=14)
        yr.pack(fill="x")
        label(yr, "Season Year:", font=FONT_BODY).grid(row=0, column=0, sticky="w", padx=(0, 12))
        self._year_var = tk.StringVar(value=str(datetime.now().year))
        tk.Entry(yr, textvariable=self._year_var, font=FONT_BODY,
                 width=8, relief="solid", bd=1).grid(row=0, column=1, sticky="w")
        label(yr, "(change this if fetching a different season)",
              font=FONT_SMALL, fg=CLR_MUTED).grid(row=0, column=2, sticky="w", padx=12)

        # About
        about_card = card(f)
        about_card.pack(fill="x", padx=24, pady=(0, 16))
        ab = tk.Frame(about_card, bg=CLR_CARD, padx=20, pady=14)
        ab.pack(fill="x")
        label(ab, "About", font=FONT_H2).pack(anchor="w")
        label(ab,
              "AYRL Moves & Money Generator\n"
              "Automatically pulls weekly transactions from CBS Sports\n"
              "and produces the commissioner's Excel report.\n\n"
              "Questions? Ask John.",
              font=FONT_SMALL, fg=CLR_MUTED, justify="left").pack(anchor="w", pady=(4, 0))

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _load_saved_values(self):
        self._username_var.set(self.cfg.get("username", ""))
        if self.cfg.get("save_password"):
            self._password_var.set(self.cfg.get("password", ""))

    def _set_status(self, msg: str):
        self._status_var.set(msg)
        self.update_idletasks()

    def _set_connected(self, n_tx: int, year: int):
        txt = f"●  Connected — {n_tx} transactions loaded ({year})"
        self._conn_dot.config(text=txt, fg=CLR_GREEN)
        self._conn_status_lbl.config(text="Connected!", fg=CLR_GREEN)
        self._step1_detail.config(
            text=f"Connected to CBS Sports. {n_tx} transactions loaded for {year}.",
            fg=CLR_GREEN,
        )

    def _set_this_week(self):
        # League week runs Tuesday through next Monday morning's FAAB batch.
        # To capture mid-week trades (which CBS only shows from the receiving
        # team), include the full prior 7 days up to today.
        today = datetime.now()
        from_date = today - timedelta(days=7)
        # Label by the most recent Sunday (the week-ending date)
        days_since_sunday = (today.weekday() + 1) % 7
        sunday = today - timedelta(days=days_since_sunday)
        self._date_from_var.set(from_date.strftime("%m/%d/%Y"))
        self._date_to_var.set(today.strftime("%m/%d/%Y"))
        self._week_label_var.set(sunday.strftime("%B %-d"))
        self._year_var.set(str(today.year))

    def _get_date_range(self) -> tuple[datetime, datetime]:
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

    def _get_team_balances(self) -> dict:
        balances = {}
        for team, vars_ in self._balance_vars.items():
            try:
                units = int(vars_["units"].get())
            except ValueError:
                units = 100
            try:
                deposit = float(vars_["deposit"].get())
            except ValueError:
                deposit = 175.0
            balances[team] = {"units": units, "deposit": deposit}
        return balances

    def _reset_balances(self):
        if not messagebox.askyesno(
            "Reset Balances",
            "Reset ALL teams to 100 units and $175 deposit?\n\nThis should only be done at the start of a new season."
        ):
            return
        for vars_ in self._balance_vars.values():
            vars_["units"].set("100")
            vars_["deposit"].set("175")

    def _save_balances(self):
        balances = {
            team: {"units": v["units"].get(), "deposit": v["deposit"].get()}
            for team, v in self._balance_vars.items()
        }
        self.cfg["balances"] = balances
        save_config(self.cfg)
        self._balances_saved_lbl.config(text="Saved!")
        self.after(2500, lambda: self._balances_saved_lbl.config(text=""))
        self._set_status("Team balances saved.")

    # ── Deposit payments ───────────────────────────────────────────────────────

    def _add_deposit_payment(self):
        team   = self._dep_team_var.get().strip()
        amount_str = self._dep_amount_var.get().strip()
        note   = self._dep_note_var.get().strip() or "Deposit payment"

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
        self._dep_tree.insert("", "end",
                              values=(team, f"+${amount:.0f}", note))
        self._dep_amount_var.set("")
        self._dep_team_var.set("")
        self._set_status(f"Added deposit payment: {team} +${amount:.0f}")

    def _remove_deposit_payment(self):
        selected = self._dep_tree.selection()
        if not selected:
            messagebox.showinfo("Nothing Selected",
                                "Click on a payment row first, then click Remove.")
            return
        for item in selected:
            idx = self._dep_tree.index(item)
            self._dep_tree.delete(item)
            if idx < len(self._deposit_payments):
                self._deposit_payments.pop(idx)

    # ── Login ──────────────────────────────────────────────────────────────────

    def _do_login_silent(self):
        """Auto-login on launch: try saved cookies, Chrome cookies, then password."""
        def _try_restore():
            year = int(self._year_var.get() or datetime.now().year)

            # 1. Try saved session cookies
            saved_cookies = self.cfg.get("session_cookies")
            if saved_cookies:
                try:
                    session = session_from_saved_cookies(saved_cookies)
                    if verify_session(session):
                        self._session = session
                        self.after(0, lambda: self._set_status(
                            f"Session restored. Loading {year} transactions..."))
                        html = fetch_transactions(session, year)
                        self._all_transactions = parse_transactions(html)
                        self.after(0, lambda: self._set_connected(
                            len(self._all_transactions), year))
                        self.after(0, lambda: self._set_status(
                            f"Ready! {len(self._all_transactions)} transactions loaded "
                            f"(restored session, {year})."))
                        return
                except Exception:
                    pass

            # 2. Try Chrome browser cookies
            try:
                session = session_from_browser()
                if session is not None:
                    self._session = session
                    self.cfg["session_cookies"] = get_session_cookies(session)
                    self._save_config()
                    self.after(0, lambda: self._set_status(
                        f"Logged in via Chrome. Loading {year} transactions..."))
                    html = fetch_transactions(session, year)
                    self._all_transactions = parse_transactions(html)
                    self.after(0, lambda: self._set_connected(
                        len(self._all_transactions), year))
                    self.after(0, lambda: self._set_status(
                        f"Ready! {len(self._all_transactions)} transactions loaded "
                        f"(Chrome session, {year})."))
                    return
            except Exception:
                pass

            # 3. Fall back to password login
            self._do_login(silent=True)

        threading.Thread(target=_try_restore, daemon=True).start()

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

        self._conn_dot.config(text="●  Connecting...", fg=CLR_ORANGE)
        if hasattr(self, "_conn_status_lbl"):
            self._conn_status_lbl.config(text="Connecting...", fg=CLR_ORANGE)
        self._set_status("Connecting to CBS Sports — please wait...")

        def _thread():
            try:
                session = login(username, password)
                self._session = session

                year = int(self._year_var.get() or datetime.now().year)
                self.after(0, lambda: self._set_status(
                    f"Connected! Loading {year} transactions..."))
                html = fetch_transactions(session, year)
                self._all_transactions = parse_transactions(html)

                # Save credentials and session cookies for next launch
                self.cfg["username"] = username
                self.cfg["save_password"] = True
                self.cfg["password"] = password
                self.cfg["session_cookies"] = get_session_cookies(session)
                save_config(self.cfg)

                self.after(0, lambda: self._set_connected(
                    len(self._all_transactions), year))
                self.after(0, lambda: self._set_status(
                    f"Ready! {len(self._all_transactions)} transactions loaded for {year}. "
                    "Go to Step 2 to choose your week."))

            except Exception as e:
                msg = str(e)
                self.after(0, lambda: self._conn_dot.config(
                    text="●  Connection failed", fg=CLR_RED))
                if hasattr(self, "_conn_status_lbl"):
                    self.after(0, lambda: self._conn_status_lbl.config(
                        text=f"Failed: {msg}", fg=CLR_RED))
                self.after(0, lambda: self._set_status(f"Login failed: {msg}"))
                if not silent:
                    self.after(0, lambda: messagebox.showerror(
                        "Login Failed",
                        f"Could not connect to CBS Sports.\n\n{msg}\n\n"
                        "Please check your email and password in Settings.",
                    ))

        threading.Thread(target=_thread, daemon=True).start()

    def _do_webview_login(self):
        """Open an embedded browser window for the user to log in to CBS."""
        self._conn_dot.config(text="●  Opening browser...", fg=CLR_ORANGE)
        if hasattr(self, "_conn_status_lbl"):
            self._conn_status_lbl.config(text="Opening browser...", fg=CLR_ORANGE)
        self._set_status("Opening login window. Sign in, then the app will connect automatically.")

        def _thread():
            try:
                session = session_from_webview()
                if session is None:
                    self.after(0, lambda: self._conn_dot.config(
                        text="●  Not connected", fg=CLR_RED))
                    self.after(0, lambda: self._set_status(
                        "Login window closed without completing sign-in."))
                    return

                self._session = session
                year = int(self._year_var.get() or datetime.now().year)
                self.after(0, lambda: self._set_status(
                    f"Logged in! Loading {year} transactions..."))

                html = fetch_transactions(session, year)
                self._all_transactions = parse_transactions(html)

                self.cfg["session_cookies"] = get_session_cookies(session)
                save_config(self.cfg)

                self.after(0, lambda: self._set_connected(
                    len(self._all_transactions), year))
                self.after(0, lambda: self._set_status(
                    f"Ready! {len(self._all_transactions)} transactions loaded for {year}."))

            except Exception as e:
                msg = str(e)
                self.after(0, lambda: self._conn_dot.config(
                    text="●  Login failed", fg=CLR_RED))
                self.after(0, lambda: self._set_status(f"Browser login failed: {msg}"))

        threading.Thread(target=_thread, daemon=True).start()

    def _do_paste_cookies(self):
        """Open a dialog for pasting browser cookies as an auth fallback."""
        dlg = tk.Toplevel(self)
        dlg.title("Paste Browser Cookies")
        dlg.configure(bg=CLR_BG)
        dlg.resizable(True, True)
        dlg.geometry("680x340")
        dlg.transient(self)
        dlg.grab_set()

        tk.Frame(dlg, bg=CLR_BG, height=12).pack()

        label(dlg,
              "Paste the full Cookie header value from Chrome DevTools below.\n"
              "It looks like:  cbss_sid=abc123; another_cookie=xyz...",
              font=FONT_SMALL, fg=CLR_MUTED, justify="left").pack(padx=20, anchor="w")

        txt = tk.Text(dlg, font=FONT_MONO, width=70, height=6,
                      relief="solid", bd=1, wrap="word",
                      bg=CLR_CARD, fg=CLR_TEXT,
                      insertbackground=CLR_TEXT)
        txt.pack(padx=20, pady=10, fill="both", expand=True)

        status_lbl = label(dlg, "", font=FONT_SMALL, fg=CLR_MUTED)
        status_lbl.pack(padx=20, anchor="w")

        btn_row = tk.Frame(dlg, bg=CLR_BG)
        btn_row.pack(padx=20, pady=(4, 14), anchor="w")

        def _apply():
            raw = txt.get("1.0", "end").strip()
            if not raw:
                status_lbl.config(text="Please paste cookie text first.", fg=CLR_ORANGE)
                return
            status_lbl.config(text="Verifying cookies…", fg=CLR_ORANGE)
            dlg.update_idletasks()

            def _thread():
                try:
                    session = session_from_cookies(raw)
                    year = int(self._year_var.get() or datetime.now().year)
                    html  = fetch_transactions(session, year)
                    txns  = parse_transactions(html)
                    self._session = session
                    self._all_transactions = txns
                    # Save cookies for next launch
                    self.cfg["session_cookies"] = get_session_cookies(session)
                    save_config(self.cfg)
                    self.after(0, lambda: status_lbl.config(
                        text=f"Connected! {len(txns)} transactions loaded.", fg=CLR_GREEN))
                    self.after(0, lambda: self._set_connected(len(txns), year))
                    self.after(0, lambda: self._set_status(
                        f"Cookie login: {len(txns)} transactions loaded for {year}."))
                    self.after(800, dlg.destroy)
                except Exception as e:
                    self.after(0, lambda: status_lbl.config(
                        text=f"Failed: {e}", fg=CLR_RED))

            threading.Thread(target=_thread, daemon=True).start()

        big_button(btn_row, "✅  Apply Cookies", _apply,
                   color=CLR_BLUE, width=18).pack(side="left")
        tk.Button(btn_row, text="Cancel", font=FONT_SMALL,
                  command=dlg.destroy, relief="flat",
                  bg="#E5E5EA", fg=CLR_TEXT, padx=12, pady=8,
                  cursor="hand2").pack(side="left", padx=10)

    # ── Preview ────────────────────────────────────────────────────────────────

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

        filtered = filter_by_date_range(self._all_transactions, start, end)

        # Cache for exclusion feature
        self._preview_filtered = filtered
        self._excluded_tx_indices.clear()

        self._refresh_preview_display()

        n_tx = len(filtered)
        self._set_status(
            f"Preview ready: {len(self._preview_rows)} moves from {n_tx} transactions, "
            f"{start.strftime('%b %-d')} – {end.strftime('%b %-d, %Y')}"
        )

    def _apply_reclassifications(self, txs: list[dict]) -> list[dict]:
        """Convert any matching Drops to ILs in-place (deep copy first)."""
        import copy
        out = copy.deepcopy(txs)
        for tx in out:
            team_lc = tx["team"].strip().lower()
            for p in tx["players"]:
                key = (team_lc, p["player_name"].strip().lower())
                if key in self._reclass_labels and p["action_type"] == "Drop":
                    p["action_type"] = "IL"
        return out

    def _apply_post_processing(self, rows: list[dict],
                                final_balances: dict) -> tuple[list[dict], dict]:
        """Apply reclass labels (BL etc.) and reshape trade rows for unit-trades.

        Convention for unit-trades (when --trade-counter / Adjustments enters units):
          - Receiver row (already exists from CBS): units_bid = -units, no $5 fee
          - Sender row (synthetic, inserted): current player = player_sent,
            units_bid = +units, no fee
          - +units and -units net to 0 for the control row.
        """
        # Relabel reclassified IL rows with custom move_type (e.g. BL).
        for r in rows:
            key = (r.get("team", "").strip().lower(),
                   r.get("player_dropped", "").strip().lower())
            label_override = self._reclass_labels.get(key)
            if label_override and r.get("move_type") == "IL":
                r["move_type"] = label_override

        # Process each trade counterparty: reshape receiver row + add sender row.
        for tc in self._trade_counters:
            sender = tc["team"]
            player_sent = tc["player"]
            units = int(tc["units"])
            if units <= 0:
                continue

            # Find the receiver's Trade row (player_acquired = player_sent).
            recv_idx = None
            for i, r in enumerate(rows):
                if (r.get("move_type") == "Trade"
                        and (r.get("player_acquired") or "").strip().lower()
                            == player_sent.strip().lower()):
                    recv_idx = i
                    break
            if recv_idx is None:
                # No CBS-side row for this trade; can't reshape, skip
                continue

            recv_row = rows[recv_idx]
            receiver = recv_row["team"]
            # Per AYRL bylaws, every team in a trade pays $5/player. CBS already
            # charged the receiver $5 via build_team_summary, so we leave that
            # alone and charge $5 to the sender below.
            TRADE_FEE = 5.0
            recv_row["units_bid"]  = -units
            recv_row["units_left"] -= units
            for j in range(recv_idx + 1, len(rows)):
                if rows[j].get("team") != receiver:
                    break  # left the receiver's section
                rows[j]["units_left"] -= units
            if receiver in final_balances:
                final_balances[receiver]["units"] -= units

            # Insert a sender row right after the receiver's section.
            # Sender (e.g. Globetrotters): current player = the player they
            # gave up, +units bid, $5 trade fee.
            if sender not in final_balances:
                final_balances[sender] = {"units": 100, "deposit": 175.0}
            final_balances[sender]["units"]   += units
            final_balances[sender]["deposit"] -= TRADE_FEE

            synth = {
                "team":            sender,
                "player_dropped":  player_sent,   # shown in CURRENT PLAYER column
                "move_type":       "Trade",
                "player_acquired": "",            # blank
                "units_bid":       units,         # positive: gained
                "units_left":      final_balances[sender]["units"],
                "deposit_cost":    TRADE_FEE,
                "deposit_left":    final_balances[sender]["deposit"],
                "date_str":        "",
                "effective_str":   "",
                "is_deposit":      False,
                "deposit_amount":  0.0,
            }
            # If sender already has rows in the report, append to that section;
            # otherwise insert as its own section in alphabetical order.
            last_sender_idx = -1
            for i, r in enumerate(rows):
                if r.get("team") == sender:
                    last_sender_idx = i
            if last_sender_idx >= 0:
                rows.insert(last_sender_idx + 1, synth)
            else:
                # Insert before the first team that sorts after sender alphabetically
                inserted = False
                for i, r in enumerate(rows):
                    if r.get("team") and r["team"] > sender:
                        rows.insert(i, synth)
                        inserted = True
                        break
                if not inserted:
                    rows.append(synth)

        return rows, final_balances

    def _refresh_preview_display(self):
        """Rebuild the preview tree, honouring exclusions."""
        # Filter raw transactions: remove excluded ones
        active_txs = [
            tx for i, tx in enumerate(self._preview_filtered)
            if i not in self._excluded_tx_indices
        ]
        active_txs = self._apply_reclassifications(active_txs)

        balances = self._get_team_balances()
        rows, final_bal = build_team_summary(
            active_txs, balances, self._deposit_payments)
        rows, _ = self._apply_post_processing(rows, final_bal)
        self._preview_rows = rows
        self._rebuild_trade_counter_ui()

        # Also build rows for excluded transactions (shown greyed out)
        excluded_txs = [
            tx for i, tx in enumerate(self._preview_filtered)
            if i in self._excluded_tx_indices
        ]
        excl_rows = []
        if excluded_txs:
            excl_rows, _ = build_team_summary(
                excluded_txs, balances, [])

        # Redraw the tree
        for item in self._preview_tree.get_children():
            self._preview_tree.delete(item)

        row_idx = 0
        for r in rows:
            cost_str = f"+${r['deposit_amount']:.0f}" if r.get("is_deposit") \
                       else f"${r['deposit_cost']:.0f}"
            self._preview_tree.insert("", "end", iid=str(row_idx),
                                      tags=("alt",) if row_idx % 2 else (),
                                      values=(
                r.get("effective_str") or r.get("date_str", ""),
                r["team"],
                r["move_type"],
                r.get("player_acquired") or "",
                r.get("player_dropped") or "",
                r["units_bid"],
                cost_str,
            ))
            row_idx += 1

        # Show excluded rows at the bottom, greyed out
        for r in excl_rows:
            if r.get("is_deposit"):
                continue
            cost_str = f"${r['deposit_cost']:.0f}"
            self._preview_tree.insert("", "end", iid=str(row_idx),
                                      tags=("excluded",),
                                      values=(
                r.get("effective_str") or r.get("date_str", ""),
                r["team"],
                f"[{r['move_type']}]",
                r.get("player_acquired") or "",
                r.get("player_dropped") or "",
                r["units_bid"],
                cost_str,
            ))
            row_idx += 1

        # Update summary labels
        n_active = len([r for r in rows if not r.get("is_deposit")])
        n_dep = len(self._deposit_payments)
        n_excl = len(self._excluded_tx_indices)
        self._preview_summary.config(
            text=f"{n_active} moves"
                 + (f"  +  {n_dep} deposit payment(s)" if n_dep else "")
        )
        if n_excl:
            self._excl_count_lbl.config(
                text=f"{n_excl} transaction(s) excluded")
        else:
            self._excl_count_lbl.config(text="")

    def _exclude_selected(self):
        """Exclude selected preview rows from the spreadsheet."""
        selected = self._preview_tree.selection()
        if not selected:
            return

        # Map selected display rows back to raw transaction indices
        for item_id in selected:
            idx = int(item_id)
            if idx < len(self._preview_rows):
                row = self._preview_rows[idx]
                src = row.get("_src_indices", [])
                self._excluded_tx_indices.update(src)

        self._refresh_preview_display()

    def _restore_excluded(self):
        """Restore all excluded transactions."""
        if not self._excluded_tx_indices:
            return
        self._excluded_tx_indices.clear()
        self._refresh_preview_display()

    # ── Adjustments: drop reclassifications + trade counterparties ─────────────

    def _refresh_reclass_listbox(self):
        self._reclass_listbox.delete(0, "end")
        for (team_lc, player_lc), label_text in self._reclass_labels.items():
            # Find original case from KNOWN_TEAMS / preview
            team_disp = next((t for t in KNOWN_TEAMS if t.lower() == team_lc), team_lc)
            self._reclass_listbox.insert(
                "end", f"{team_disp} — {player_lc.title()} → {label_text}")

    def _add_reclassification(self):
        """Open a dialog to add a (team, player, label) reclassification."""
        dlg = tk.Toplevel(self)
        dlg.title("Reclassify Drop")
        dlg.configure(bg=CLR_CARD)
        dlg.transient(self)
        dlg.grab_set()

        frm = tk.Frame(dlg, bg=CLR_CARD, padx=16, pady=14)
        frm.pack()

        label(frm, "Team:", font=FONT_BODY).grid(row=0, column=0, sticky="w", pady=4)
        team_var = tk.StringVar()
        ttk.Combobox(frm, textvariable=team_var, values=KNOWN_TEAMS,
                     font=FONT_BODY, width=22, state="readonly").grid(
            row=0, column=1, sticky="w", padx=(8, 0), pady=4)

        label(frm, "Player:", font=FONT_BODY).grid(row=1, column=0, sticky="w", pady=4)
        player_var = tk.StringVar()
        tk.Entry(frm, textvariable=player_var, font=FONT_BODY, width=24,
                 relief="solid", bd=1).grid(row=1, column=1, sticky="w", padx=(8, 0), pady=4)

        label(frm, "Label:", font=FONT_BODY).grid(row=2, column=0, sticky="w", pady=4)
        label_var = tk.StringVar(value="BL")
        ttk.Combobox(frm, textvariable=label_var,
                     values=["IL", "BL", "PL", "SUS"],
                     font=FONT_BODY, width=8).grid(
            row=2, column=1, sticky="w", padx=(8, 0), pady=4)
        label(frm, "(BL=bereavement, PL=paternity, SUS=suspension)",
              font=FONT_SMALL, fg=CLR_MUTED).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(0, 6))

        def _ok():
            team = team_var.get().strip()
            player = player_var.get().strip()
            lbl = label_var.get().strip() or "IL"
            if not team or not player:
                messagebox.showerror("Missing", "Team and player required.")
                return
            self._reclass_labels[(team.lower(), player.lower())] = lbl
            self._refresh_reclass_listbox()
            self._refresh_preview_display()
            dlg.destroy()

        btns = tk.Frame(dlg, bg=CLR_CARD, pady=10)
        btns.pack()
        tk.Button(btns, text="Add", font=FONT_BTN, command=_ok,
                  bg=CLR_BLUE, fg="white", relief="flat", padx=14, pady=6).pack(
            side="left", padx=4)
        tk.Button(btns, text="Cancel", font=FONT_BODY, command=dlg.destroy,
                  bg="#E5E5EA", fg=CLR_TEXT, relief="flat", padx=14, pady=6).pack(
            side="left", padx=4)

    def _remove_reclassification(self):
        sel = self._reclass_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        keys = list(self._reclass_labels.keys())
        if idx < len(keys):
            del self._reclass_labels[keys[idx]]
            self._refresh_reclass_listbox()
            self._refresh_preview_display()

    def _rebuild_trade_counter_ui(self):
        """Re-scan preview rows for Trade moves; build a UI row per detected trade.

        Each UI row asks the user how many FAAB units the SENDING team received.
        Sending team is parsed from the row's notes ("from <team>"). The row's
        units field is bound to a StringVar so updates flow into _trade_counters.
        """
        # Detect trades from the preview rows (CBS-side, receiving team)
        detected: list[tuple[str, str, str]] = []  # (sender_team, receiver_team, player)
        # Note: notes field isn't on the row dict in build_team_summary output,
        # so re-derive from raw active txs.
        active_txs = [
            tx for i, tx in enumerate(self._preview_filtered)
            if i not in self._excluded_tx_indices
        ]
        for tx in active_txs:
            for p in tx.get("players", []):
                if p.get("action_type") == "Trade":
                    detected.append((
                        p.get("traded_from", "").strip(),
                        tx["team"],
                        p["player_name"],
                    ))

        # Clear existing UI rows
        for w in self._trade_rows_frame.winfo_children():
            w.destroy()
        self._trade_row_widgets = []

        if not detected:
            self._trade_empty_lbl = label(
                self._trade_rows_frame,
                "(No trades detected. Click 'Preview Transactions' first.)",
                font=FONT_SMALL, fg=CLR_MUTED,
            )
            self._trade_empty_lbl.pack(anchor="w")
            self._trade_counters = []
            return

        # Carry forward existing units the user may have entered
        existing = {(tc["team"], tc["player"]): tc["units"]
                    for tc in self._trade_counters}
        new_counters: list[dict] = []

        for sender, receiver, player in detected:
            row_f = tk.Frame(self._trade_rows_frame, bg=CLR_CARD)
            row_f.pack(fill="x", pady=2)

            label(row_f, f"{sender} → {receiver}:  {player}",
                  font=FONT_SMALL).pack(side="left")
            label(row_f, "  →  ", font=FONT_SMALL, fg=CLR_MUTED).pack(side="left")
            label(row_f, f"{sender} got",
                  font=FONT_SMALL, fg=CLR_MUTED).pack(side="left")

            units_var = tk.StringVar(value=str(existing.get((sender, player), "")))
            entry = tk.Entry(row_f, textvariable=units_var, width=4,
                             font=FONT_SMALL, relief="solid", bd=1, justify="center")
            entry.pack(side="left", padx=(6, 4))
            label(row_f, "FAAB units", font=FONT_SMALL, fg=CLR_MUTED).pack(side="left")

            counter_entry = {"team": sender, "player": player, "units": 0}
            new_counters.append(counter_entry)

            def _on_change(*_, var=units_var, ce=counter_entry):
                try:
                    ce["units"] = int(var.get().strip() or "0")
                except ValueError:
                    ce["units"] = 0
            units_var.trace_add("write", _on_change)
            _on_change()  # initial sync

            self._trade_row_widgets.append(
                {"team": sender, "player": player, "units_var": units_var})

        self._trade_counters = new_counters

    # ── Generate ───────────────────────────────────────────────────────────────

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

        self._set_status("Generating spreadsheet — please wait...")

        def _thread():
            try:
                filtered = filter_by_date_range(
                    self._all_transactions, start, end)
                # Remove excluded transactions (user may have excluded
                # commissioner-voided moves in the preview step)
                active = [
                    tx for i, tx in enumerate(filtered)
                    if i not in self._excluded_tx_indices
                ]
                # Apply Step 3½ adjustments: drop reclassifications + trade counters
                active = self._apply_reclassifications(active)
                balances = self._get_team_balances()
                rows, final_balances = build_team_summary(
                    active, balances, self._deposit_payments)
                rows, final_balances = self._apply_post_processing(
                    rows, final_balances)
                pool = self.cfg.get("season_deposit_pool")
                path = generate_spreadsheet(
                    rows, final_balances, week_label, out_path,
                    season_deposit_pool=pool)

                # Update saved balances with end-of-week figures
                new_bal = {
                    team: {"units": str(v["units"]), "deposit": str(v["deposit"])}
                    for team, v in final_balances.items()
                }
                self.cfg["balances"] = new_bal
                save_config(self.cfg)

                # Update balance fields in UI
                for team, v in final_balances.items():
                    if team in self._balance_vars:
                        self._balance_vars[team]["units"].set(str(v["units"]))
                        self._balance_vars[team]["deposit"].set(f"{v['deposit']:.0f}")

                # Clear deposit payments + adjustments for next week
                self._deposit_payments.clear()
                self._reclass_labels.clear()
                self._trade_counters.clear()
                self.after(0, lambda: [
                    self._dep_tree.delete(i)
                    for i in self._dep_tree.get_children()
                ])
                self.after(0, self._refresh_reclass_listbox)
                self.after(0, self._rebuild_trade_counter_ui)

                self.after(0, lambda: self._set_status(
                    f"Done! Saved: {Path(out_path).name}  —  "
                    "Balances updated for next week."
                ))
                self.after(0, lambda: messagebox.showinfo(
                    "All Done! 🎉",
                    f"Your spreadsheet has been saved and opened:\n\n"
                    f"{path.name}\n\n"
                    f"Team balances have been updated automatically.\n"
                    f"Next week they will be pre-filled for you.",
                ))
                os.system(f'open "{path}"')

            except Exception as e:
                import traceback
                tb = traceback.format_exc()
                self.after(0, lambda: messagebox.showerror(
                    "Something went wrong",
                    f"The spreadsheet could not be generated.\n\n"
                    f"Error: {e}\n\n"
                    f"Please contact John with the details below:\n{tb}",
                ))
                self.after(0, lambda: self._set_status(f"Error: {e}"))

        threading.Thread(target=_thread, daemon=True).start()


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = App()
    app.mainloop()
