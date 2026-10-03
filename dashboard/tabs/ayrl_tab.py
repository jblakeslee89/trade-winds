"""
ayrl_tab.py -- Moves & Money tab.

Five sub-tabs via CTkTabview, all driving the ONE shared engine in
ayrl_tool/weekly.py (the same engine run_weekly_auto.py uses headless):

  - Run Weekly:     one-click preview -> QA gate -> confirm (generate,
                    or generate + email to Ken), plus the Monday 3:00 AM
                    launchd schedule toggle
  - Manual Range:   explicit from/to date range through the same engine
  - Pending Queues: editable manual-deposit and traded-units queues,
                    backed by the same JSON files the headless run reads
  - Team Balances:  starting units + deposit for each team
  - Settings:       CBS login (password, browser window, pasted cookies)

All scraping/fee/spreadsheet logic lives in ayrl_tool/ unchanged.
"""

from __future__ import annotations

import os
import subprocess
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

try:
    from league_config import fantasy_teams as _fantasy_teams
    KNOWN_TEAMS = list(_fantasy_teams())
except Exception:  # dashboard launched without move_evaluator on the path
    KNOWN_TEAMS = [
        "Big Reds Roids", "Bombers", "Boulders", "Gems", "Globetrotters",
        "Hanover Shoes", "Lancers", "Legacy", "OGs", "Stompers",
        "Trade Winds", "Yankees",
    ]

CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"

# launchd schedule for the unattended Monday run
_LAUNCHD_LABEL = "com.tradewinds.ayrl-weekly"
_PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{_LAUNCHD_LABEL}.plist"
_PYTHON_BIN = "/opt/anaconda3/bin/python3"

# ── Explainer copy ──────────────────────────────────────────────────────────

_AYRL_INFO = """\
How the weekly run works:

• Run Weekly fetches CBS transactions using your Chrome login, applies the Monday FAAB batch window (midnight to 6 AM) plus any trades from the prior seven days, and shows a preview before anything is written or sent.

• The QA gate checks the preview: control totals must reconcile to the season deposit pool, units must stay between 0 and 100, no deposit may swing more than $400 in a week, and every move must carry a cost. Green means safe to send; red lists exactly what failed.

• In the preview table, uncheck a transaction to exclude it (commissioner-voided moves), or select a Drop row and reclassify it as IL, BL, or PL so it is charged $5 instead of $25.

• Pending Queues hold what CBS cannot see: manual deposit payments and FAAB units swapped inside trades. Both apply to the next generated report and clear automatically once it is generated, so they can never double-apply.

• "Generate + Email to Ken" writes the Excel file, emails it, and rolls balances forward for next week. "Generate Only" writes the file and rolls balances without emailing.

• The Monday 3:00 AM toggle schedules the same run to happen automatically via launchd; it uses your Chrome CBS login, so stay signed in.

The fee rules behind the sheet:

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


def _launchd_plist_xml() -> str:
    log_path = _AYRL_DIR / "logs" / "weekly-auto.log"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{_LAUNCHD_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>{_PYTHON_BIN}</string>
        <string>{_AYRL_DIR / 'run_weekly_auto.py'}</string>
    </array>
    <key>WorkingDirectory</key>
    <string>{_AYRL_DIR}</string>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Weekday</key>
        <integer>1</integer>
        <key>Hour</key>
        <integer>3</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>
    <key>StandardOutPath</key>
    <string>{log_path}</string>
    <key>StandardErrorPath</key>
    <string>{log_path}</string>
</dict>
</plist>
"""


# ---------------------------------------------------------------------------
# Tab widget
# ---------------------------------------------------------------------------

class AyrlTab(ctk.CTkFrame):
    """Moves & Money: weekly CBS transaction scraper and spreadsheet generator."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)

        self._cfg: dict = _load_config()
        self._session = None
        self._all_transactions: list[dict] = []

        # Run Weekly preview state
        self._weekly_result = None            # weekly.WeeklyResult from last preview
        self._exclusions: set[int] = set()    # indices into result.transactions
        self._reclass: dict[tuple[str, str], str] = {}  # (team_lc, player_lc) -> label
        self._wk_iid_src: dict[str, list[int]] = {}
        self._weekly_busy = False

        _style_treeview()
        self._build()

        # Auto-connect if a saved session or credentials exist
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

        for name in ("Run Weekly", "Manual Range", "Pending Queues",
                     "Team Balances", "Settings"):
            self._tabview.add(name)

        self._build_weekly_tab(self._tabview.tab("Run Weekly"))
        self._build_manual_tab(self._tabview.tab("Manual Range"))
        self._build_queues_tab(self._tabview.tab("Pending Queues"))
        self._build_balances_tab(self._tabview.tab("Team Balances"))
        self._build_settings_tab(self._tabview.tab("Settings"))

        self._load_saved_values()

    # ------------------------------------------------------------------
    # Run Weekly tab (one-click flow over weekly.run_weekly)
    # ------------------------------------------------------------------

    def _build_weekly_tab(self, parent: ctk.CTkFrame):
        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent",
                                        corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=0, pady=0)
        pad = {"padx": 16, "pady": 8}

        # ── Step: run the preview ─────────────────────────────────────
        s1 = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        s1.pack(fill="x", **pad)
        _accent_bar(s1, BLUE)
        body1 = ctk.CTkFrame(s1, fg_color="transparent")
        body1.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(body1, text="Run Weekly Report",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            body1,
            text="One click fetches CBS transactions (via your Chrome login), applies the "
                 "Monday FAAB batch plus prior-week trades and the pending queues, and "
                 "previews the sheet with a QA check. Nothing is written or sent until "
                 "you confirm below.",
            font=FONT_SMALL, text_color=FG_DIM, wraplength=680, justify="left",
        ).pack(anchor="w", pady=(2, 10))

        run_row = ctk.CTkFrame(body1, fg_color="transparent")
        run_row.pack(anchor="w")
        self._wk_preview_btn = ctk.CTkButton(
            run_row, text="Preview Weekly Run",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=36, width=190,
            command=self._weekly_preview_fresh,
        )
        self._wk_preview_btn.pack(side="left")

        ctk.CTkLabel(run_row, text="Week ending (Sunday, optional):",
                     font=FONT_SMALL, text_color=FG_DIM).pack(side="left", padx=(18, 4))
        self._wk_week_ending_var = ctk.StringVar()
        ctk.CTkEntry(run_row, textvariable=self._wk_week_ending_var,
                     placeholder_text="MM/DD/YYYY",
                     font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
                     border_width=0, corner_radius=6, width=110).pack(side="left")

        self._wk_status = ctk.CTkLabel(
            body1, text="No preview yet.", font=FONT_SMALL, text_color=FG_DIM,
        )
        self._wk_status.pack(anchor="w", pady=(8, 0))

        # ── QA gate panel ─────────────────────────────────────────────
        qa_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        qa_card.pack(fill="x", **pad)
        self._wk_qa_bar = ctk.CTkFrame(qa_card, width=4, corner_radius=0,
                                       fg_color=NAVY)
        self._wk_qa_bar.pack(side="left", fill="y")
        qa_body = ctk.CTkFrame(qa_card, fg_color="transparent")
        qa_body.pack(side="left", fill="both", expand=True, padx=14, pady=12)
        ctk.CTkLabel(qa_body, text="QA Gate",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        self._wk_qa_label = ctk.CTkLabel(
            qa_body, text="Run a preview to see the QA checks.",
            font=FONT_SMALL, text_color=FG_DIM, wraplength=680, justify="left",
        )
        self._wk_qa_label.pack(anchor="w", pady=(2, 0))

        # ── Preview table + adjustments ───────────────────────────────
        tbl_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        tbl_card.pack(fill="x", **pad)
        _accent_bar(tbl_card, NAVY)
        tbl_body = ctk.CTkFrame(tbl_card, fg_color="transparent")
        tbl_body.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(tbl_body, text="Move Rows",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            tbl_body,
            text="Click the checkbox column to exclude or restore a transaction. "
                 "Excluded rows show greyed at the bottom.",
            font=FONT_SMALL, text_color=FG_DIM, wraplength=680, justify="left",
        ).pack(anchor="w", pady=(2, 8))

        tree_wrap = ctk.CTkFrame(tbl_body, fg_color="transparent")
        tree_wrap.pack(fill="x")

        cols = ("inc", "date", "team", "move", "acquired", "dropped",
                "bid", "cost", "dep")
        self._wk_tree = ttk.Treeview(
            tree_wrap, columns=cols, show="headings", height=12,
            style="AyrlDark.Treeview",
        )
        for cid, heading, width, anchor in [
            ("inc",      "✓",                     36, "center"),
            ("date",     "Date",                  86, "center"),
            ("team",     "Team",                 124, "w"),
            ("move",     "Move",                  62, "center"),
            ("acquired", "Player Added",         150, "w"),
            ("dropped",  "Player Dropped/IR'd",  150, "w"),
            ("bid",      "Bid",                   50, "center"),
            ("cost",     "Fee",                   54, "center"),
            ("dep",      "Deposit",               64, "center"),
        ]:
            self._wk_tree.heading(cid, text=heading)
            self._wk_tree.column(cid, width=width, anchor=anchor, stretch=False)
        self._wk_tree.tag_configure("alt", background=BG_SIDE)
        self._wk_tree.tag_configure("excluded", foreground=FG_DISABLED)
        self._wk_tree.tag_configure("deposit", foreground=POSITIVE)
        self._wk_tree.bind("<Button-1>", self._on_weekly_tree_click)

        vsb = ttk.Scrollbar(tree_wrap, orient="vertical",
                            command=self._wk_tree.yview)
        self._wk_tree.configure(yscrollcommand=vsb.set)
        self._wk_tree.pack(side="left", fill="x", expand=True)
        vsb.pack(side="right", fill="y")

        adj_row = ctk.CTkFrame(tbl_body, fg_color="transparent")
        adj_row.pack(fill="x", pady=(8, 0))
        ctk.CTkButton(
            adj_row, text="Reclassify Selected Drop",
            font=FONT_SMALL, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_PRIMARY, corner_radius=6, height=28, width=180,
            command=self._weekly_reclass_selected,
        ).pack(side="left")
        ctk.CTkButton(
            adj_row, text="Clear Reclassifications",
            font=FONT_SMALL, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_DIM, corner_radius=6, height=28, width=160,
            command=self._weekly_clear_reclass,
        ).pack(side="left", padx=(8, 0))
        ctk.CTkButton(
            adj_row, text="Restore All Excluded",
            font=FONT_SMALL, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_DIM, corner_radius=6, height=28, width=160,
            command=self._weekly_restore_excluded,
        ).pack(side="left", padx=(8, 0))

        self._wk_adj_label = ctk.CTkLabel(
            tbl_body, text="", font=FONT_SMALL, text_color=FG_DIM,
            wraplength=680, justify="left",
        )
        self._wk_adj_label.pack(anchor="w", pady=(6, 0))

        # ── Per-team fee summary ──────────────────────────────────────
        sum_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        sum_card.pack(fill="x", **pad)
        _accent_bar(sum_card, NAVY)
        sum_body = ctk.CTkFrame(sum_card, fg_color="transparent")
        sum_body.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(sum_body, text="Per-Team Totals",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        sum_wrap = ctk.CTkFrame(sum_body, fg_color="transparent")
        sum_wrap.pack(fill="x", pady=(8, 0))
        sum_cols = ("team", "fees", "deposits", "units", "deposit")
        self._wk_sum_tree = ttk.Treeview(
            sum_wrap, columns=sum_cols, show="headings", height=12,
            style="AyrlDark.Treeview",
        )
        for cid, heading, width, anchor in [
            ("team",     "Team",             160, "w"),
            ("fees",     "Fees This Week",   110, "center"),
            ("deposits", "Deposits Applied", 120, "center"),
            ("units",    "Units Left",        90, "center"),
            ("deposit",  "Deposit Left",     100, "center"),
        ]:
            self._wk_sum_tree.heading(cid, text=heading)
            self._wk_sum_tree.column(cid, width=width, anchor=anchor, stretch=False)
        self._wk_sum_tree.tag_configure("alt", background=BG_SIDE)
        self._wk_sum_tree.pack(side="left", fill="x", expand=True)

        self._wk_pool_label = ctk.CTkLabel(
            sum_body, text="", font=FONT_SMALL, text_color=FG_DIM,
        )
        self._wk_pool_label.pack(anchor="w", pady=(6, 0))

        # ── Confirm ───────────────────────────────────────────────────
        go_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        go_card.pack(fill="x", **pad)
        _accent_bar(go_card, POSITIVE)
        go_body = ctk.CTkFrame(go_card, fg_color="transparent")
        go_body.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(go_body, text="Confirm",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            go_body,
            text="Both options write the Excel file to the Desktop, persist balances and "
                 "the season pool, and clear the applied pending queues.",
            font=FONT_SMALL, text_color=FG_DIM, wraplength=680, justify="left",
        ).pack(anchor="w", pady=(2, 10))

        go_row = ctk.CTkFrame(go_body, fg_color="transparent")
        go_row.pack(anchor="w")
        self._wk_email_btn = ctk.CTkButton(
            go_row, text="Generate + Email to Ken",
            font=FONT_SUBHEADER, fg_color=POSITIVE, hover_color="#2CB872",
            text_color="#0A1A0F", corner_radius=8, height=38, width=230,
            state="disabled",
            command=lambda: self._weekly_execute(email=True),
        )
        self._wk_email_btn.pack(side="left")
        self._wk_gen_btn = ctk.CTkButton(
            go_row, text="Generate Only",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=38, width=150,
            state="disabled",
            command=lambda: self._weekly_execute(email=False),
        )
        self._wk_gen_btn.pack(side="left", padx=(10, 0))

        # ── Schedule toggle ───────────────────────────────────────────
        sch_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        sch_card.pack(fill="x", **pad)
        _accent_bar(sch_card, GOLD)
        sch_body = ctk.CTkFrame(sch_card, fg_color="transparent")
        sch_body.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(sch_body, text="Automatic Weekly Run",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        sch_row = ctk.CTkFrame(sch_body, fg_color="transparent")
        sch_row.pack(anchor="w", pady=(6, 0))
        self._sched_var = ctk.BooleanVar(value=_PLIST_PATH.exists())
        self._sched_switch = ctk.CTkSwitch(
            sch_row, text="Run automatically every Monday 3:00 AM",
            variable=self._sched_var,
            font=FONT_BODY, text_color=FG_PRIMARY,
            progress_color=POSITIVE,
            command=self._toggle_schedule,
        )
        self._sched_switch.pack(side="left")
        self._sched_label = ctk.CTkLabel(
            sch_body, text="", font=FONT_SMALL, text_color=FG_DIM,
            wraplength=680, justify="left",
        )
        self._sched_label.pack(anchor="w", pady=(6, 0))
        self._refresh_schedule_label()

    # ── Run Weekly: preview ────────────────────────────────────────────

    def _weekly_preview_fresh(self):
        """Full preview: fetch from CBS, reset adjustments."""
        self._exclusions.clear()
        self._reclass.clear()
        self._weekly_result = None
        self._weekly_preview()

    def _weekly_preview(self):
        """Run weekly.run_weekly(dry_run=True) in a worker thread, reusing
        already-fetched transactions when available."""
        if self._weekly_busy:
            return
        week_ending = self._wk_week_ending_var.get().strip() or None
        if week_ending:
            try:
                datetime.strptime(week_ending, "%m/%d/%Y")
            except ValueError:
                messagebox.showerror(
                    "Date Error",
                    f"'{week_ending}' is not a valid date. Use MM/DD/YYYY format.")
                return

        cached = None
        if self._weekly_result is not None and self._weekly_result.all_transactions:
            cached = self._weekly_result.all_transactions

        balances, bad_teams = self._get_team_balances()
        self._warn_bad_balances(bad_teams)

        reclass = [{"team": t, "player": p, "label": lbl}
                   for (t, p), lbl in self._reclass.items()]
        exclusions = set(self._exclusions)

        self._weekly_busy = True
        self._wk_preview_btn.configure(state="disabled")
        self._wk_status.configure(
            text="Previewing (fetching from CBS)..." if cached is None
            else "Recomputing preview...",
            text_color=FG_DIM)

        def _thread():
            try:
                _ensure_ayrl_path()
                import weekly
                res = weekly.run_weekly(
                    week_ending=week_ending,
                    reclass=reclass,
                    exclusions=exclusions,
                    dry_run=True,
                    balances=balances,
                    transactions=cached,
                    refresh_side_data=False,
                )
                self.after(0, lambda: self._render_weekly_preview(res))
            except Exception as e:
                import traceback
                tb = traceback.format_exc()
                self.after(0, lambda: self._weekly_preview_failed(e, tb))

        threading.Thread(target=_thread, daemon=True).start()

    def _weekly_preview_failed(self, e, tb):
        self._weekly_busy = False
        self._wk_preview_btn.configure(state="normal")
        self._wk_status.configure(text=f"Preview failed: {e}", text_color=RED)
        messagebox.showerror(
            "Preview Failed",
            f"The weekly preview could not run.\n\nError: {e}\n\n{tb}")

    def _render_weekly_preview(self, res):
        _ensure_ayrl_path()
        import weekly

        self._weekly_busy = False
        self._wk_preview_btn.configure(state="normal")
        self._weekly_result = res
        self._wk_iid_src.clear()

        # Clear both trees
        for item in self._wk_tree.get_children():
            self._wk_tree.delete(item)
        for item in self._wk_sum_tree.get_children():
            self._wk_sum_tree.delete(item)

        if res.status == weekly.STATUS_NO_CBS:
            self._wk_status.configure(
                text="CBS session unavailable. Open Chrome, log into CBS, then Retry.",
                text_color=RED)
            self._set_qa_panel(False, ["CBS session unavailable. Open Chrome, "
                                       "log into CBS, then click Preview again."])
            self._wk_email_btn.configure(state="disabled")
            self._wk_gen_btn.configure(state="disabled")
            return

        if res.status == weekly.STATUS_NO_DATA:
            self._wk_status.configure(
                text=f"Week '{res.week_label}': no data. {res.message}",
                text_color=GOLD)
            self._set_qa_panel(False, [res.message], neutral=True)
            self._wk_email_btn.configure(state="disabled")
            self._wk_gen_btn.configure(state="disabled")
            return

        # OK or QA_FAIL: render rows
        row_idx = 0
        for r in res.rows:
            iid = f"r{row_idx}"
            src = r.get("_src_indices") or []
            self._wk_iid_src[iid] = list(src)
            tags = []
            if r.get("is_deposit"):
                tags.append("deposit")
            elif row_idx % 2:
                tags.append("alt")
            cost_str = (f"+${r['deposit_amount']:.0f}" if r.get("is_deposit")
                        else (f"${r['deposit_cost']:.0f}"
                              if r.get("deposit_cost") else "-"))
            self._wk_tree.insert("", "end", iid=iid, tags=tuple(tags), values=(
                "☑" if src else "",
                r.get("effective_str") or r.get("date_str", ""),
                r["team"],
                r["move_type"],
                r.get("player_acquired") or "",
                r.get("player_dropped") or "",
                str(r["units_bid"]) if r.get("units_bid") else "-",
                cost_str,
                f"${r['deposit_left']:.0f}",
            ))
            row_idx += 1

        for r in res.excluded_rows:
            if r.get("is_deposit"):
                continue
            iid = f"x{row_idx}"
            self._wk_iid_src[iid] = list(r.get("_src_indices") or [])
            self._wk_tree.insert("", "end", iid=iid, tags=("excluded",), values=(
                "☐",
                r.get("effective_str") or r.get("date_str", ""),
                r["team"],
                f"[{r['move_type']}]",
                r.get("player_acquired") or "",
                r.get("player_dropped") or "",
                str(r["units_bid"]) if r.get("units_bid") else "-",
                f"${r['deposit_cost']:.0f}",
                "",
            ))
            row_idx += 1

        # Per-team totals
        fees_by_team: dict[str, float] = {}
        deps_by_team: dict[str, float] = {}
        for r in res.rows:
            if r.get("is_deposit"):
                deps_by_team[r["team"]] = (deps_by_team.get(r["team"], 0.0)
                                           + r.get("deposit_amount", 0.0))
            else:
                fees_by_team[r["team"]] = (fees_by_team.get(r["team"], 0.0)
                                           + r.get("deposit_cost", 0.0))
        for i, team in enumerate(sorted(res.final_balances)):
            v = res.final_balances[team]
            fee = fees_by_team.get(team, 0.0)
            dep = deps_by_team.get(team, 0.0)
            self._wk_sum_tree.insert(
                "", "end", tags=("alt",) if i % 2 else (), values=(
                    team,
                    f"${fee:.0f}" if fee else "-",
                    f"+${dep:.0f}" if dep else "-",
                    v["units"],
                    f"${v['deposit']:.0f}",
                ))

        pool_txt = ""
        if res.pool_before is not None:
            pool_txt = f"Season pool: ${res.pool_before:.0f}"
            if res.pool_after is not None and res.pool_after != res.pool_before:
                pool_txt += f" -> ${res.pool_after:.0f} (after manual deposits)"
        n_dep = len(res.applied_deposits)
        n_tu = len(res.applied_trade_units)
        queue_txt = []
        if n_dep:
            queue_txt.append(f"{n_dep} pending deposit(s) applied")
        if n_tu:
            queue_txt.append(f"{n_tu} pending trade-unit transfer(s) applied")
        self._wk_pool_label.configure(
            text="   |   ".join(x for x in [pool_txt] + queue_txt if x))

        # Adjustments summary
        adj_bits = []
        if self._reclass:
            adj_bits.append("Reclassified: " + "; ".join(
                f"{t.title()} / {p.title()} -> {lbl}"
                for (t, p), lbl in self._reclass.items()))
        if res.excluded:
            adj_bits.append(f"{len(res.excluded)} transaction(s) excluded")
        self._wk_adj_label.configure(text="\n".join(adj_bits))

        # QA panel + confirm buttons
        self._set_qa_panel(res.qa_passed, res.qa_problems)
        if res.qa_passed:
            self._wk_email_btn.configure(state="normal")
            self._wk_gen_btn.configure(state="normal")
            self._wk_status.configure(
                text=f"Preview ready: week '{res.week_label}', "
                     f"{len(res.rows)} rows, ${res.total_fees:.0f} in fees. "
                     f"Review, then confirm below.",
                text_color=POSITIVE)
        else:
            self._wk_email_btn.configure(state="disabled")
            self._wk_gen_btn.configure(state="normal")
            self._wk_status.configure(
                text=f"Preview ready with QA problems: week '{res.week_label}'. "
                     f"Email is blocked; Generate Only is allowed after a warning.",
                text_color=RED)

    def _set_qa_panel(self, passed: bool, problems: list[str],
                      neutral: bool = False):
        if neutral:
            self._wk_qa_bar.configure(fg_color=GOLD)
            self._wk_qa_label.configure(
                text="\n".join(problems), text_color=GOLD)
        elif passed:
            self._wk_qa_bar.configure(fg_color=POSITIVE)
            self._wk_qa_label.configure(
                text="QA passed: control totals reconcile to the season pool, "
                     "units are in range, deposit swings are sane, and every "
                     "move carries a cost.",
                text_color=POSITIVE)
        else:
            self._wk_qa_bar.configure(fg_color=RED)
            self._wk_qa_label.configure(
                text="QA problems found:\n" + "\n".join(f"• {p}" for p in problems),
                text_color=RED)

    # ── Run Weekly: adjustments ────────────────────────────────────────

    def _on_weekly_tree_click(self, event):
        region = self._wk_tree.identify("region", event.x, event.y)
        col = self._wk_tree.identify_column(event.x)
        if region != "cell" or col != "#1":
            return
        iid = self._wk_tree.identify_row(event.y)
        src = self._wk_iid_src.get(iid)
        if not src:
            return
        if any(i in self._exclusions for i in src):
            self._exclusions.difference_update(src)
        else:
            self._exclusions.update(src)
        self._weekly_preview()

    def _weekly_restore_excluded(self):
        if not self._exclusions:
            return
        self._exclusions.clear()
        self._weekly_preview()

    def _weekly_clear_reclass(self):
        if not self._reclass:
            return
        self._reclass.clear()
        self._weekly_preview()

    def _weekly_reclass_selected(self):
        sel = self._wk_tree.selection()
        if not sel or self._weekly_result is None:
            messagebox.showinfo(
                "Nothing Selected",
                "Run a preview, click a Drop row, then click Reclassify.")
            return
        vals = self._wk_tree.item(sel[0], "values")
        if not vals or len(vals) < 6:
            return
        team, move, dropped = vals[2], vals[3], vals[5]
        key = (team.strip().lower(), dropped.strip().lower())
        if move not in ("Drop",) and key not in self._reclass:
            messagebox.showinfo(
                "Not a Drop",
                "Only Drop rows can be reclassified (to IL, BL, or PL, "
                "charged $5 instead of $25).")
            return
        if not dropped:
            messagebox.showinfo(
                "No Player", "This row has no dropped player to reclassify.")
            return

        dlg = ctk.CTkToplevel(self)
        dlg.title("Reclassify Drop")
        dlg.geometry("380x190")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()

        ctk.CTkLabel(
            dlg, text=f"{team}: {dropped}",
            font=FONT_BODY, text_color=FG_PRIMARY,
        ).pack(anchor="w", padx=18, pady=(16, 4))
        ctk.CTkLabel(
            dlg, text="Relabel this Drop as a $5 reserve move:",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", padx=18)
        label_var = ctk.StringVar(value=self._reclass.get(key, "IL"))
        ctk.CTkComboBox(
            dlg, values=["IL", "BL", "PL", "SUS"], variable=label_var,
            font=FONT_BODY, width=110,
        ).pack(anchor="w", padx=18, pady=(6, 2))
        ctk.CTkLabel(
            dlg, text="(BL = bereavement, PL = paternity, SUS = suspension)",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", padx=18)

        btns = ctk.CTkFrame(dlg, fg_color="transparent")
        btns.pack(anchor="w", padx=18, pady=12)

        def _apply():
            self._reclass[key] = label_var.get().strip() or "IL"
            dlg.destroy()
            self._weekly_preview()

        def _remove():
            self._reclass.pop(key, None)
            dlg.destroy()
            self._weekly_preview()

        ctk.CTkButton(btns, text="Apply", font=FONT_BODY, fg_color=BLUE,
                      hover_color="#1557B0", corner_radius=6, height=30,
                      width=90, command=_apply).pack(side="left")
        if key in self._reclass:
            ctk.CTkButton(btns, text="Remove", font=FONT_SMALL, fg_color=RED,
                          hover_color="#A01E25", corner_radius=6, height=30,
                          width=90, command=_remove).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="Cancel", font=FONT_SMALL, fg_color=NAVY,
                      hover_color=BG_SIDE, text_color=FG_DIM, corner_radius=6,
                      height=30, width=80,
                      command=dlg.destroy).pack(side="left", padx=8)

    # ── Run Weekly: execute ────────────────────────────────────────────

    def _weekly_execute(self, email: bool):
        res_prev = self._weekly_result
        if res_prev is None or self._weekly_busy:
            return
        if not res_prev.qa_passed:
            if email:
                return
            if not messagebox.askyesno(
                "QA Problems",
                "The QA gate flagged problems:\n\n"
                + "\n".join(f"• {p}" for p in res_prev.qa_problems)
                + "\n\nGenerate the spreadsheet anyway? Balances will NOT "
                  "be persisted.",
            ):
                return
        else:
            action = ("generate the spreadsheet AND email it to Ken"
                      if email else "generate the spreadsheet")
            if not messagebox.askyesno(
                "Confirm Weekly Run",
                f"Week '{res_prev.week_label}': {action}?\n\n"
                f"This writes the Excel file to the Desktop"
                + (", persists balances for next week, and clears the "
                   "applied pending queues." if res_prev.qa_passed else "."),
            ):
                return

        week_ending = self._wk_week_ending_var.get().strip() or None
        balances, _ = self._get_team_balances()
        reclass = [{"team": t, "player": p, "label": lbl}
                   for (t, p), lbl in self._reclass.items()]
        exclusions = set(self._exclusions)
        cached = res_prev.all_transactions or None

        self._weekly_busy = True
        self._wk_email_btn.configure(state="disabled")
        self._wk_gen_btn.configure(state="disabled")
        self._wk_status.configure(text="Generating...", text_color=FG_DIM)

        def _thread():
            try:
                _ensure_ayrl_path()
                import weekly
                res = weekly.run_weekly(
                    week_ending=week_ending,
                    reclass=reclass,
                    exclusions=exclusions,
                    dry_run=False,
                    balances=balances,
                    transactions=cached,
                    refresh_side_data=False,
                )
                if res.status == weekly.STATUS_NO_CBS:
                    raise RuntimeError(
                        "CBS session unavailable. Open Chrome, log into CBS, "
                        "then Retry.")
                if res.status == weekly.STATUS_NO_DATA:
                    raise RuntimeError(res.message)

                emailed = False
                persisted = False
                if res.qa_passed:
                    if email:
                        weekly.send_report_email(res)
                        emailed = True
                    cfg = weekly.persist_balances(res)
                    persisted = True
                    self._cfg = cfg

                self.after(0, lambda: self._weekly_execute_done(
                    res, emailed, persisted))
            except Exception as e:
                import traceback
                tb = traceback.format_exc()
                self.after(0, lambda: self._weekly_execute_failed(e, tb))

        threading.Thread(target=_thread, daemon=True).start()

    def _weekly_execute_done(self, res, emailed: bool, persisted: bool):
        self._weekly_busy = False
        self._wk_preview_btn.configure(state="normal")

        if persisted:
            # Roll UI balances forward, reload the (now cleared) queues, and
            # reset the preview so a stale one cannot be re-confirmed.
            for team, v in res.final_balances.items():
                if team in self._balance_vars:
                    self._balance_vars[team]["units"].set(str(v["units"]))
                    self._balance_vars[team]["deposit"].set(f"{v['deposit']:.0f}")
            self._reload_queue_trees()
            self._exclusions.clear()
            self._reclass.clear()
            self._weekly_result = None
            self._wk_iid_src.clear()
            for item in self._wk_tree.get_children():
                self._wk_tree.delete(item)
            for item in self._wk_sum_tree.get_children():
                self._wk_sum_tree.delete(item)
            self._wk_adj_label.configure(text="")
            self._wk_qa_bar.configure(fg_color=NAVY)
            self._wk_qa_label.configure(
                text="Run a preview to see the QA checks.", text_color=FG_DIM)
        else:
            # QA-fail generate-only path: keep the preview live so the user
            # can adjust exclusions or reclassifications and re-run.
            self._wk_gen_btn.configure(state="normal")

        if not res.qa_passed:
            self._wk_status.configure(
                text=f"Sheet written with QA problems: {res.xlsx_path}. "
                     f"Balances were NOT persisted.",
                text_color=RED)
            messagebox.showwarning(
                "Generated With QA Problems",
                f"Spreadsheet written:\n{res.xlsx_path}\n\n"
                "QA problems:\n"
                + "\n".join(f"• {p}" for p in res.qa_problems)
                + "\n\nBalances were NOT persisted and nothing was emailed.")
        else:
            what = "generated and emailed to Ken" if emailed else "generated"
            self._wk_status.configure(
                text=f"Done: week '{res.week_label}' {what}. "
                     f"Balances rolled forward.",
                text_color=POSITIVE)
            messagebox.showinfo(
                "All Done",
                f"Spreadsheet {what}:\n\n{res.xlsx_path.name}\n\n"
                f"${res.total_fees:.0f} in fees. Team balances updated "
                f"for next week.")
        if res.xlsx_path:
            os.system(f'open "{res.xlsx_path}"')

    def _weekly_execute_failed(self, e, tb):
        self._weekly_busy = False
        self._wk_preview_btn.configure(state="normal")
        self._wk_status.configure(text=f"Run failed: {e}", text_color=RED)
        messagebox.showerror(
            "Weekly Run Failed",
            f"The weekly run did not complete.\n\nError: {e}\n\n"
            f"Nothing was emailed. Details:\n{tb}")

    # ── Schedule (launchd) ─────────────────────────────────────────────

    def _refresh_schedule_label(self):
        if _PLIST_PATH.exists():
            self._sched_label.configure(
                text=f"Scheduled: {_PLIST_PATH}\n"
                     f"Runs run_weekly_auto.py every Monday at 3:00 AM. "
                     f"Log: {_AYRL_DIR / 'logs' / 'weekly-auto.log'}")
            self._sched_var.set(True)
        else:
            self._sched_label.configure(
                text="Not scheduled. Turn the switch on to install a launchd "
                     "job that runs the weekly report every Monday at 3:00 AM.")
            self._sched_var.set(False)

    def _toggle_schedule(self):
        try:
            if self._sched_var.get():
                self._install_schedule()
            else:
                self._remove_schedule()
        except Exception as e:
            messagebox.showerror(
                "Schedule Error",
                f"Could not update the launchd schedule.\n\nError: {e}")
        self._refresh_schedule_label()

    def _install_schedule(self):
        _PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        (_AYRL_DIR / "logs").mkdir(exist_ok=True)
        _PLIST_PATH.write_text(_launchd_plist_xml())
        uid = os.getuid()
        # Clear any stale registration first, then bootstrap (load fallback).
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{_LAUNCHD_LABEL}"],
                       capture_output=True)
        r = subprocess.run(
            ["launchctl", "bootstrap", f"gui/{uid}", str(_PLIST_PATH)],
            capture_output=True, text=True)
        if r.returncode != 0:
            r2 = subprocess.run(["launchctl", "load", str(_PLIST_PATH)],
                                capture_output=True, text=True)
            if r2.returncode != 0:
                _PLIST_PATH.unlink(missing_ok=True)
                raise RuntimeError(
                    f"launchctl bootstrap failed ({r.stderr.strip()}); "
                    f"load fallback failed ({r2.stderr.strip()})")

    def _remove_schedule(self):
        uid = os.getuid()
        r = subprocess.run(
            ["launchctl", "bootout", f"gui/{uid}/{_LAUNCHD_LABEL}"],
            capture_output=True, text=True)
        if r.returncode != 0:
            subprocess.run(["launchctl", "unload", str(_PLIST_PATH)],
                           capture_output=True, text=True)
        _PLIST_PATH.unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # Manual Range tab (same engine, explicit window)
    # ------------------------------------------------------------------

    def _build_manual_tab(self, parent: ctk.CTkFrame):
        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent",
                                        corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=0, pady=0)
        pad = {"padx": 16, "pady": 8}

        # ── Step 1: Connection status ─────────────────────────────────
        s1 = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        s1.pack(fill="x", **pad)
        _accent_bar(s1, BLUE)
        body1 = ctk.CTkFrame(s1, fg_color="transparent")
        body1.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(body1, text="Step 1: Connect to CBS Sports",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        self._step1_detail = ctk.CTkLabel(
            body1,
            text="Open the Settings tab and connect (password, browser window, "
                 "or pasted cookies). The manual path uses that loaded session.",
            font=FONT_SMALL, text_color=FG_DIM,
        )
        self._step1_detail.pack(anchor="w", pady=(2, 0))

        # ── Step 2: Date range ────────────────────────────────────────
        s2 = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        s2.pack(fill="x", **pad)
        _accent_bar(s2, BLUE)
        body2 = ctk.CTkFrame(s2, fg_color="transparent")
        body2.pack(side="left", fill="both", expand=True, padx=14, pady=12)

        ctk.CTkLabel(body2, text="Step 2: Choose the Date Range",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(body2,
                     text="An explicit from/to range instead of the standard Monday batch window.",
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

        ctk.CTkLabel(body3, text="Step 3: Preview Transactions",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            body3,
            text="Runs the same engine as Run Weekly in preview mode. Pending "
                 "deposits and trade units from the Pending Queues tab are applied.",
            font=FONT_SMALL, text_color=FG_DIM, wraplength=620, justify="left",
        ).pack(anchor="w", pady=(2, 10))

        ctk.CTkButton(
            body3, text="Preview Transactions",
            font=FONT_BODY, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_PRIMARY, corner_radius=8, height=34, width=180,
            command=self._do_manual_preview,
        ).pack(anchor="w")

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

        ctk.CTkLabel(body4, text="Step 4: Generate the Spreadsheet",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            body4,
            text="Creates the Excel file and opens it. If the QA gate passes, "
                 "balances are saved for next week and applied queues are cleared.",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", pady=(2, 10))

        ctk.CTkButton(
            body4, text="Generate Excel Spreadsheet",
            font=FONT_SUBHEADER, fg_color=POSITIVE, hover_color="#2CB872",
            text_color="#0A1A0F", corner_radius=8, height=38, width=260,
            command=self._do_manual_generate,
        ).pack(anchor="w")

        # ── Status bar ────────────────────────────────────────────────
        self._status_var = ctk.StringVar(
            value="Welcome. Open Settings to connect to CBS Sports."
        )
        ctk.CTkLabel(
            parent, textvariable=self._status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(fill="x", padx=16, pady=(0, 8), side="bottom")

    def _manual_run(self, dry_run: bool, output_path=None):
        """Shared manual-range runner over weekly.run_weekly."""
        if not self._all_transactions:
            messagebox.showinfo(
                "Not Connected",
                "Please connect to CBS Sports first (Settings tab).",
            )
            return None

        try:
            start, end = self._get_date_range()
        except ValueError as e:
            messagebox.showerror("Date Error", str(e))
            return None

        week_label = self._week_label_var.get().strip() or end.strftime("%B %-d")
        balances, bad_teams = self._get_team_balances()
        self._warn_bad_balances(bad_teams)

        _ensure_ayrl_path()
        import weekly
        return dict(
            window=(start, end),
            week_label=week_label,
            balances=balances,
            transactions=self._all_transactions,
            dry_run=dry_run,
            output_path=output_path,
            refresh_side_data=False,
        )

    def _do_manual_preview(self):
        kwargs = self._manual_run(dry_run=True)
        if kwargs is None:
            return
        self._set_status("Building preview...")

        def _thread():
            try:
                _ensure_ayrl_path()
                import weekly
                res = weekly.run_weekly(**kwargs)
                self.after(0, lambda: self._render_manual_preview(res))
            except Exception as e:
                self.after(0, lambda: self._set_status(f"Preview failed: {e}"))
                self.after(0, lambda: messagebox.showerror(
                    "Preview Failed", f"Error: {e}"))

        threading.Thread(target=_thread, daemon=True).start()

    def _render_manual_preview(self, res):
        _ensure_ayrl_path()
        import weekly

        for item in self._preview_tree.get_children():
            self._preview_tree.delete(item)

        if res.status == weekly.STATUS_NO_DATA:
            self._preview_summary.configure(text="No moves found in this range.")
            self._set_status(res.message)
            return

        for i, r in enumerate(res.rows):
            cost_str = (
                f"+${r['deposit_amount']:.0f}" if r.get("is_deposit")
                else (f"${r['deposit_cost']:.0f}" if r["deposit_cost"] else "-")
            )
            bid_str = str(r["units_bid"]) if r["units_bid"] else "-"
            tag = "alt" if i % 2 else ""
            self._preview_tree.insert("", "end", tags=(tag,), values=(
                r.get("effective_str") or r.get("date_str", ""),
                r["team"],
                r["move_type"],
                r.get("player_acquired") or "",
                r.get("player_dropped") or "",
                bid_str,
                cost_str,
            ))

        n_moves = len(res.rows)
        n_dep = len(res.applied_deposits)
        qa_txt = ("QA passed" if res.qa_passed
                  else f"QA problems: {'; '.join(res.qa_problems)}")
        self._preview_summary.configure(
            text=f"{n_moves} moves"
                 + (f"  +  {n_dep} pending deposit(s)" if n_dep else "")
                 + f"    [{qa_txt}]"
        )
        self._set_status(
            f"Preview ready: {n_moves} moves, week '{res.week_label}'. {qa_txt}."
        )

    def _do_manual_generate(self):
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

        kwargs = self._manual_run(dry_run=False, output_path=out_path)
        if kwargs is None:
            return
        self._set_status("Generating spreadsheet, please wait...")

        def _thread():
            try:
                _ensure_ayrl_path()
                import weekly
                res = weekly.run_weekly(**kwargs)
                if res.status == weekly.STATUS_NO_DATA:
                    raise RuntimeError(res.message)

                persisted = False
                if res.qa_passed:
                    cfg = weekly.persist_balances(res)
                    persisted = True
                    self._cfg = cfg

                def _update_ui():
                    if persisted:
                        for team, v in res.final_balances.items():
                            if team in self._balance_vars:
                                self._balance_vars[team]["units"].set(str(v["units"]))
                                self._balance_vars[team]["deposit"].set(
                                    f"{v['deposit']:.0f}")
                        self._reload_queue_trees()
                        self._set_status(
                            f"Done! Saved: {Path(out_path).name}. Balances "
                            f"updated for next week.")
                        messagebox.showinfo(
                            "All Done!",
                            f"Spreadsheet saved and opened:\n\n"
                            f"{Path(out_path).name}\n\n"
                            f"Team balances updated automatically.\n"
                            f"Next week they will be pre-filled.")
                    else:
                        self._set_status(
                            f"Saved with QA problems: {Path(out_path).name}. "
                            f"Balances NOT persisted.")
                        messagebox.showwarning(
                            "Generated With QA Problems",
                            f"Spreadsheet written:\n{out_path}\n\n"
                            "QA problems:\n"
                            + "\n".join(f"• {p}" for p in res.qa_problems)
                            + "\n\nBalances were NOT persisted.")
                    os.system(f'open "{out_path}"')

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

    # ------------------------------------------------------------------
    # Pending Queues tab (JSON files shared with the headless run)
    # ------------------------------------------------------------------

    def _build_queues_tab(self, parent: ctk.CTkFrame):
        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent",
                                        corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=0, pady=0)

        top = ctk.CTkFrame(scroll, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 0))
        ctk.CTkLabel(top, text="Pending Queues",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            top,
            text="Money and units CBS cannot see. Entries here apply to the NEXT "
                 "generated report (weekly or manual, scheduled or one-click) and "
                 "clear automatically once it is generated. Stored in the same "
                 "files the Monday auto-run reads.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left", wraplength=680,
        ).pack(anchor="w", pady=(4, 10))

        # ── Deposits panel ────────────────────────────────────────────
        dep_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        dep_card.pack(fill="x", padx=16, pady=(0, 12))
        dep_body = ctk.CTkFrame(dep_card, fg_color="transparent")
        dep_body.pack(fill="x", padx=14, pady=12)

        ctk.CTkLabel(dep_body, text="Deposit Payments",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            dep_body,
            text="When a team pays escrow money outside CBS, queue it here. It "
                 "shows as a green '+$amount' row and grows the season pool.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left",
        ).pack(anchor="w", pady=(2, 8))

        form_row = ctk.CTkFrame(dep_body, fg_color="transparent")
        form_row.pack(fill="x")
        ctk.CTkLabel(form_row, text="Team:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._dep_team_var = ctk.StringVar()
        ctk.CTkComboBox(
            form_row, values=KNOWN_TEAMS, variable=self._dep_team_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            button_color=BLUE, button_hover_color="#1557B0",
            dropdown_fg_color=BG_PANEL, dropdown_text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=170,
        ).pack(side="left", padx=(4, 14))
        ctk.CTkLabel(form_row, text="Amount ($):", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._dep_amount_var = ctk.StringVar()
        ctk.CTkEntry(
            form_row, textvariable=self._dep_amount_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=80,
        ).pack(side="left", padx=(4, 14))
        ctk.CTkLabel(form_row, text="Note:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._dep_note_var = ctk.StringVar(value="Deposit payment")
        ctk.CTkEntry(
            form_row, textvariable=self._dep_note_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=170,
        ).pack(side="left", padx=(4, 14))
        ctk.CTkButton(
            form_row, text="Add",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=30, width=80,
            command=self._add_deposit_payment,
        ).pack(side="left")

        dep_list = ctk.CTkFrame(dep_body, fg_color="transparent")
        dep_list.pack(fill="x", pady=(8, 0))
        cols = ("team", "amount", "note")
        self._dep_tree = ttk.Treeview(
            dep_list, columns=cols, show="headings", height=4,
            style="AyrlDark.Treeview",
        )
        self._dep_tree.heading("team",   text="Team")
        self._dep_tree.heading("amount", text="Amount")
        self._dep_tree.heading("note",   text="Note")
        self._dep_tree.column("team",   width=200, anchor="w")
        self._dep_tree.column("amount", width=100, anchor="center")
        self._dep_tree.column("note",   width=300, anchor="w")
        self._dep_tree.pack(side="left", fill="x", expand=True)

        dep_btns = ctk.CTkFrame(dep_body, fg_color="transparent")
        dep_btns.pack(fill="x", pady=(6, 0))
        ctk.CTkButton(
            dep_btns, text="Remove Selected",
            font=FONT_SMALL, fg_color=RED, hover_color="#A01E25",
            corner_radius=6, height=28, width=140,
            command=self._remove_deposit_payment,
        ).pack(side="left")

        # ── Trade units panel ─────────────────────────────────────────
        tu_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        tu_card.pack(fill="x", padx=16, pady=(0, 12))
        tu_body = ctk.CTkFrame(tu_card, fg_color="transparent")
        tu_body.pack(fill="x", padx=14, pady=12)

        ctk.CTkLabel(tu_body, text="Traded FAAB Units",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            tu_body,
            text="CBS records only the player side of a trade. When FAAB units "
                 "change hands, queue the transfer here: the giver is the team "
                 "sending units (usually the team that received the player). "
                 "Both sides pay the $5 trade fee.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left", wraplength=680,
        ).pack(anchor="w", pady=(2, 8))

        tu_form = ctk.CTkFrame(tu_body, fg_color="transparent")
        tu_form.pack(fill="x")
        ctk.CTkLabel(tu_form, text="Units from:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._tu_from_var = ctk.StringVar()
        ctk.CTkComboBox(
            tu_form, values=KNOWN_TEAMS, variable=self._tu_from_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            button_color=BLUE, button_hover_color="#1557B0",
            dropdown_fg_color=BG_PANEL, dropdown_text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=150,
        ).pack(side="left", padx=(4, 10))
        ctk.CTkLabel(tu_form, text="to:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._tu_to_var = ctk.StringVar()
        ctk.CTkComboBox(
            tu_form, values=KNOWN_TEAMS, variable=self._tu_to_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            button_color=BLUE, button_hover_color="#1557B0",
            dropdown_fg_color=BG_PANEL, dropdown_text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=150,
        ).pack(side="left", padx=(4, 10))
        ctk.CTkLabel(tu_form, text="Units:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._tu_units_var = ctk.StringVar()
        ctk.CTkEntry(
            tu_form, textvariable=self._tu_units_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=50,
        ).pack(side="left", padx=(4, 10))
        ctk.CTkLabel(tu_form, text="Player the giver got:", font=FONT_BODY,
                     text_color=FG_PRIMARY).pack(side="left")
        self._tu_player_var = ctk.StringVar()
        ctk.CTkEntry(
            tu_form, textvariable=self._tu_player_var,
            font=FONT_BODY, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            border_width=0, corner_radius=6, width=160,
        ).pack(side="left", padx=(4, 10))
        ctk.CTkButton(
            tu_form, text="Add",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=30, width=80,
            command=self._add_trade_units,
        ).pack(side="left")

        tu_list = ctk.CTkFrame(tu_body, fg_color="transparent")
        tu_list.pack(fill="x", pady=(8, 0))
        tu_cols = ("from", "to", "units", "player")
        self._tu_tree = ttk.Treeview(
            tu_list, columns=tu_cols, show="headings", height=4,
            style="AyrlDark.Treeview",
        )
        self._tu_tree.heading("from",   text="Units From")
        self._tu_tree.heading("to",     text="Units To")
        self._tu_tree.heading("units",  text="Units")
        self._tu_tree.heading("player", text="Player The Giver Got")
        self._tu_tree.column("from",   width=160, anchor="w")
        self._tu_tree.column("to",     width=160, anchor="w")
        self._tu_tree.column("units",  width=70,  anchor="center")
        self._tu_tree.column("player", width=220, anchor="w")
        self._tu_tree.pack(side="left", fill="x", expand=True)

        tu_btns = ctk.CTkFrame(tu_body, fg_color="transparent")
        tu_btns.pack(fill="x", pady=(6, 0))
        ctk.CTkButton(
            tu_btns, text="Remove Selected",
            font=FONT_SMALL, fg_color=RED, hover_color="#A01E25",
            corner_radius=6, height=28, width=140,
            command=self._remove_trade_units,
        ).pack(side="left")

        self._reload_queue_trees()

    def _reload_queue_trees(self):
        """Re-read both queue JSON files and redraw their lists."""
        _ensure_ayrl_path()
        import weekly
        self._pending_deposits = weekly.load_pending_deposits()
        self._pending_trade_units = weekly.load_pending_trade_units()

        for item in self._dep_tree.get_children():
            self._dep_tree.delete(item)
        for d in self._pending_deposits:
            self._dep_tree.insert("", "end", values=(
                d.get("team", ""), f"+${float(d.get('amount', 0)):.0f}",
                d.get("note", "")))

        for item in self._tu_tree.get_children():
            self._tu_tree.delete(item)
        for t in self._pending_trade_units:
            self._tu_tree.insert("", "end", values=(
                t.get("from", ""), t.get("to", ""),
                int(t.get("units", 0)), t.get("player", "")))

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

        _ensure_ayrl_path()
        import weekly
        self._pending_deposits.append(
            {"team": team, "amount": amount, "note": note})
        weekly.save_pending_deposits(self._pending_deposits)
        self._reload_queue_trees()
        self._dep_amount_var.set("")
        self._dep_team_var.set("")

    def _remove_deposit_payment(self):
        selected = self._dep_tree.selection()
        if not selected:
            messagebox.showinfo("Nothing Selected",
                                "Click a payment row first, then click Remove.")
            return
        _ensure_ayrl_path()
        import weekly
        idxs = sorted((self._dep_tree.index(item) for item in selected),
                      reverse=True)
        for idx in idxs:
            if idx < len(self._pending_deposits):
                self._pending_deposits.pop(idx)
        weekly.save_pending_deposits(self._pending_deposits)
        self._reload_queue_trees()

    def _add_trade_units(self):
        frm    = self._tu_from_var.get().strip()
        to     = self._tu_to_var.get().strip()
        player = self._tu_player_var.get().strip()
        try:
            units = int(self._tu_units_var.get().strip())
            if units <= 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Invalid Units",
                                   "Please enter a positive whole number of units.")
            return
        if not frm or not to or frm == to:
            messagebox.showwarning(
                "Missing Teams", "Please pick two different teams.")
            return
        if not player:
            messagebox.showwarning(
                "Missing Player",
                "Please enter the player the giver received in the trade.")
            return

        _ensure_ayrl_path()
        import weekly
        self._pending_trade_units.append(
            {"from": frm, "to": to, "units": units, "player": player})
        weekly.save_pending_trade_units(self._pending_trade_units)
        self._reload_queue_trees()
        self._tu_units_var.set("")
        self._tu_player_var.set("")

    def _remove_trade_units(self):
        selected = self._tu_tree.selection()
        if not selected:
            messagebox.showinfo("Nothing Selected",
                                "Click a row first, then click Remove.")
            return
        _ensure_ayrl_path()
        import weekly
        idxs = sorted((self._tu_tree.index(item) for item in selected),
                      reverse=True)
        for idx in idxs:
            if idx < len(self._pending_trade_units):
                self._pending_trade_units.pop(idx)
        weekly.save_pending_trade_units(self._pending_trade_units)
        self._reload_queue_trees()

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
        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent",
                                        corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=0, pady=0)

        top = ctk.CTkFrame(scroll, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 0))

        ctk.CTkLabel(top, text="CBS Sports Login",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            top,
            text="Enter your CBS Sports email and password. They are saved on this Mac.",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", pady=(4, 14))

        cred = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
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

        conn_row = ctk.CTkFrame(scroll, fg_color="transparent")
        conn_row.pack(fill="x", padx=16)
        ctk.CTkButton(
            conn_row, text="Connect to CBS Sports",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=38, width=200,
            command=self._do_login,
        ).pack(side="left")
        ctk.CTkButton(
            conn_row, text="Log In with Browser",
            font=FONT_BODY, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_PRIMARY, corner_radius=8, height=38, width=180,
            command=self._do_webview_login,
        ).pack(side="left", padx=(8, 0))
        self._conn_status_lbl = ctk.CTkLabel(
            conn_row, text="", font=FONT_BODY, text_color=FG_DIM,
        )
        self._conn_status_lbl.pack(side="left", padx=16)

        # ── Paste-cookies fallback ────────────────────────────────────
        fb_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
        fb_card.pack(fill="x", padx=16, pady=(12, 0))
        fb = ctk.CTkFrame(fb_card, fg_color="transparent")
        fb.pack(fill="x", padx=20, pady=14)

        ctk.CTkLabel(fb, text="Alternative: Paste Browser Cookies",
                     font=FONT_SUBHEADER, text_color=FG_PRIMARY).pack(anchor="w")
        ctk.CTkLabel(
            fb,
            text="If the buttons above fail, log into CBS Sports in any browser, "
                 "navigate to ayrl.baseball.cbssports.com, then open DevTools "
                 "(Option-Cmd-I) > Network > click any request > copy the full "
                 "'Cookie:' header value.",
            font=FONT_SMALL, text_color=FG_DIM, justify="left", wraplength=640,
        ).pack(anchor="w", pady=(4, 8))
        ctk.CTkButton(
            fb, text="Paste Browser Cookies",
            font=FONT_BODY, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_PRIMARY, corner_radius=8, height=34, width=200,
            command=self._do_paste_cookies,
        ).pack(anchor="w")

        # Year selector
        yr_card = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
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
        about = ctk.CTkFrame(scroll, fg_color=BG_MAIN, corner_radius=8)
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
        txt = f"● Connected: {n_tx} transactions loaded ({year})"
        self._conn_label.configure(text=txt, text_color=POSITIVE)
        self._conn_status_lbl.configure(text="Connected!", text_color=POSITIVE)
        self._step1_detail.configure(
            text=f"Connected to CBS Sports. {n_tx} transactions loaded for {year}.",
            text_color=POSITIVE,
        )

    def _set_this_week(self):
        # Include the full prior 7 days so mid-week trades are captured;
        # label by the most recent Sunday (the week-ending date).
        today  = datetime.now()
        from_date = today - timedelta(days=7)
        days_since_sunday = (today.weekday() + 1) % 7
        sunday = today - timedelta(days=days_since_sunday)
        self._date_from_var.set(from_date.strftime("%m/%d/%Y"))
        self._date_to_var.set(today.strftime("%m/%d/%Y"))
        self._week_label_var.set(sunday.strftime("%B %-d"))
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
            "Only do this at the start of a new season. Saving afterwards also "
            "clears every team's one-time $25 first-pickup flag and resets the "
            "season deposit pool to the new deposits. Edit any team that "
            "starts with a different deposit before you save.",
        ):
            return
        for v in self._balance_vars.values():
            v["units"].set("100")
            v["deposit"].set("175")
        self._season_reset_pending = True
        self._set_status("Season defaults loaded. Adjust any team, then Save to apply.")

    def _save_balances(self):
        # Preserve the season-persistent has_paid_25 flag (the UI has no
        # field for it) so a manual save cannot wipe it from the config.
        # After "Reset All to Season Defaults" the flag and the season pool
        # start over: last season's $25 payments must not carry into the new
        # season, and the pool becomes the sum of the new starting deposits.
        new_season = getattr(self, "_season_reset_pending", False)
        saved = self._cfg.get("balances", {})
        balances = {
            team: {"units": v["units"].get(), "deposit": v["deposit"].get(),
                   "has_paid_25": (False if new_season else
                                   bool(saved.get(team, {}).get("has_paid_25", False)))}
            for team, v in self._balance_vars.items()
        }
        self._cfg["balances"] = balances
        if new_season:
            try:
                self._cfg["season_deposit_pool"] = round(
                    sum(float(b["deposit"]) for b in balances.values()), 2)
            except ValueError:
                self._cfg.pop("season_deposit_pool", None)
            self._season_reset_pending = False
        _save_config(self._cfg)
        self._balances_saved_lbl.configure(text="Saved!")
        self.after(2500, lambda: self._balances_saved_lbl.configure(text=""))
        self._set_status("Team balances saved.")

    # ------------------------------------------------------------------
    # Login (password, saved cookies, Chrome cookies, webview, pasted)
    # ------------------------------------------------------------------

    def _finish_login(self, session, save_cookies: bool = True):
        """Shared post-auth step: fetch the season's transactions and update
        the UI. Runs on the worker thread; only touches the UI via after()."""
        _ensure_ayrl_path()
        from scraper import fetch_transactions, parse_transactions, get_session_cookies

        self._session = session
        year = int(self._year_var.get() or datetime.now().year)
        self.after(0, lambda: self._set_status(
            f"Connected! Loading {year} transactions..."))
        html = fetch_transactions(session, year)
        self._all_transactions = parse_transactions(html)

        if save_cookies:
            try:
                self._cfg["session_cookies"] = get_session_cookies(session)
                _save_config(self._cfg)
            except Exception:
                pass

        self.after(0, lambda: self._set_connected(
            len(self._all_transactions), year))
        self.after(0, lambda: self._set_status(
            f"Ready! {len(self._all_transactions)} transactions loaded for {year}."))

    def _do_login_silent(self):
        """Auto-login on launch: saved cookies, then Chrome cookies, then
        password (if saved). Never pops dialogs."""
        def _try_restore():
            try:
                _ensure_ayrl_path()
                from scraper import (session_from_saved_cookies,
                                     session_from_browser, verify_session)

                saved_cookies = self._cfg.get("session_cookies")
                if saved_cookies:
                    try:
                        session = session_from_saved_cookies(saved_cookies)
                        if verify_session(session):
                            self._finish_login(session, save_cookies=False)
                            return
                    except Exception:
                        pass

                try:
                    session = session_from_browser()
                    if session is not None:
                        self._finish_login(session)
                        return
                except Exception:
                    pass

                if (self._cfg.get("save_password")
                        and self._cfg.get("username")
                        and self._cfg.get("password")):
                    self._do_login(silent=True)
            except Exception:
                pass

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

        self._conn_label.configure(text="● Connecting...", text_color=GOLD)
        self._conn_status_lbl.configure(text="Connecting...", text_color=GOLD)
        self._set_status("Connecting to CBS Sports, please wait...")

        def _thread():
            try:
                _ensure_ayrl_path()
                from scraper import login
                session = login(username, password)

                self._cfg["username"]      = username
                self._cfg["save_password"] = True
                self._cfg["password"]      = password
                _save_config(self._cfg)

                self._finish_login(session)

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

    def _do_webview_login(self):
        """Open an embedded browser window for the user to log in to CBS."""
        self._conn_label.configure(text="● Opening browser...", text_color=GOLD)
        self._conn_status_lbl.configure(text="Opening browser...", text_color=GOLD)
        self._set_status("Opening login window. Sign in, then the app connects automatically.")

        def _thread():
            try:
                _ensure_ayrl_path()
                from scraper import session_from_webview
                session = session_from_webview()
                if session is None:
                    self.after(0, lambda: self._conn_label.configure(
                        text="● Not connected", text_color=RED))
                    self.after(0, lambda: self._conn_status_lbl.configure(
                        text="Login window closed without signing in.",
                        text_color=RED))
                    self.after(0, lambda: self._set_status(
                        "Login window closed without completing sign-in."))
                    return
                self._finish_login(session)
            except Exception as e:
                msg = str(e)
                self.after(0, lambda: self._conn_label.configure(
                    text="● Login failed", text_color=RED))
                self.after(0, lambda: self._conn_status_lbl.configure(
                    text=f"Failed: {msg}", text_color=RED))
                self.after(0, lambda: self._set_status(f"Browser login failed: {msg}"))

        threading.Thread(target=_thread, daemon=True).start()

    def _do_paste_cookies(self):
        """Open a dialog for pasting browser cookies as an auth fallback."""
        dlg = ctk.CTkToplevel(self)
        dlg.title("Paste Browser Cookies")
        dlg.geometry("680x340")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()

        ctk.CTkLabel(
            dlg,
            text="Paste the full Cookie header value from Chrome DevTools below.\n"
                 "It looks like:  cbss_sid=abc123; another_cookie=xyz...",
            font=FONT_SMALL, text_color=FG_DIM, justify="left",
        ).pack(padx=20, pady=(14, 0), anchor="w")

        txt = ctk.CTkTextbox(
            dlg, font=FONT_MONO, fg_color=BG_INPUT, text_color=FG_PRIMARY,
            corner_radius=6, height=140, wrap="word",
        )
        txt.pack(padx=20, pady=10, fill="both", expand=True)

        status_lbl = ctk.CTkLabel(dlg, text="", font=FONT_SMALL,
                                  text_color=FG_DIM)
        status_lbl.pack(padx=20, anchor="w")

        btn_row = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_row.pack(padx=20, pady=(4, 14), anchor="w")

        def _apply():
            raw = txt.get("1.0", "end").strip()
            if not raw:
                status_lbl.configure(text="Please paste cookie text first.",
                                     text_color=GOLD)
                return
            status_lbl.configure(text="Verifying cookies...", text_color=GOLD)

            def _thread():
                try:
                    _ensure_ayrl_path()
                    from scraper import session_from_cookies
                    session = session_from_cookies(raw)
                    self._finish_login(session)
                    self.after(0, lambda: status_lbl.configure(
                        text=f"Connected! {len(self._all_transactions)} "
                             f"transactions loaded.",
                        text_color=POSITIVE))
                    self.after(800, dlg.destroy)
                except Exception as e:
                    self.after(0, lambda: status_lbl.configure(
                        text=f"Failed: {e}", text_color=RED))

            threading.Thread(target=_thread, daemon=True).start()

        ctk.CTkButton(
            btn_row, text="Apply Cookies",
            font=FONT_BODY, fg_color=BLUE, hover_color="#1557B0",
            corner_radius=8, height=32, width=150, command=_apply,
        ).pack(side="left")
        ctk.CTkButton(
            btn_row, text="Cancel",
            font=FONT_SMALL, fg_color=NAVY, hover_color=BG_SIDE,
            text_color=FG_DIM, corner_radius=8, height=32, width=90,
            command=dlg.destroy,
        ).pack(side="left", padx=10)


# ---------------------------------------------------------------------------
# Layout helper
# ---------------------------------------------------------------------------

def _accent_bar(parent: ctk.CTkFrame, color: str):
    """Vertical 4px accent bar on the left of a card frame."""
    ctk.CTkFrame(parent, width=4, corner_radius=0, fg_color=color).pack(
        side="left", fill="y",
    )
