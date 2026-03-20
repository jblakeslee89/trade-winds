"""
data_tab.py -- Data Refresh tab (Phase 6).

Ports all data management actions from move_evaluator/app_eval.py into the
dashboard. Sections:
  1. Stats data refresh (pybaseball / MLB API / NFBC)
  2. Fangraphs full-season projection import (8 CSVs via requests + fg_uuid)
  3. Fangraphs ROS projection import (6 CSVs)
  4. CBS transaction history fetch + bid model retrain
  5. CBS roster scrape + team profile rebuild

All backend calls are lazy-imported inside daemon threads.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import customtkinter as ctk

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_INPUT, BG_HOVER,
    BLUE, GOLD, RED, NAVY,
    FG_PRIMARY, FG_DIM,
    POSITIVE, NEGATIVE,
    FONT_HEADER, FONT_BODY, FONT_SMALL, FONT_MONO,
)

# ── Paths ─────────────────────────────────────────────────────────────────────

_ROOT    = Path(__file__).parent.parent.parent
_ME_DIR  = _ROOT / "move_evaluator"
_AYRL_DIR = _ROOT / "ayrl_tool"
_CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"


def _ensure_me_path():
    for p in (str(_ME_DIR), str(_AYRL_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)

# ── Config helpers ────────────────────────────────────────────────────────────

def _load_config() -> dict:
    if _CONFIG_PATH.exists():
        try:
            return json.loads(_CONFIG_PATH.read_text())
        except Exception:
            pass
    return {}


def _save_config(cfg: dict):
    _CONFIG_PATH.write_text(json.dumps(cfg, indent=2))

# ── Section card builder ──────────────────────────────────────────────────────

def _section_card(parent, title: str) -> ctk.CTkFrame:
    """Return a themed card frame with a blue title label already packed."""
    card = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=10)
    card.pack(fill="x", padx=0, pady=(0, 10))
    ctk.CTkLabel(
        card, text=title,
        font=FONT_SMALL, text_color=BLUE, anchor="w",
    ).pack(anchor="w", padx=14, pady=(10, 4))
    return card


class DataTab(ctk.CTkFrame):
    """Data Refresh — projection imports, roster scrape, model retraining."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        _ensure_me_path()
        self._cfg: dict = _load_config()
        self._build()

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build(self):
        # ── Header ────────────────────────────────────────────────────────
        ctk.CTkLabel(
            self, text="Data Refresh",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(anchor="w", padx=30, pady=(22, 0))

        # ── Top control row: year + force + refresh stats ─────────────────
        ctrl = ctk.CTkFrame(self, fg_color="transparent")
        ctrl.pack(fill="x", padx=30, pady=(10, 8))

        ctk.CTkLabel(ctrl, text="Season:", font=FONT_BODY, text_color=FG_DIM).pack(side="left", padx=(0, 6))
        self._year_var = ctk.StringVar(value="2026")
        ctk.CTkEntry(
            ctrl, textvariable=self._year_var, width=64, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
        ).pack(side="left", padx=(0, 16))

        self._force_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            ctrl, text="Force re-download (ignore cache)",
            variable=self._force_var,
            font=FONT_SMALL, text_color=FG_DIM,
            fg_color=BLUE, hover_color=BG_HOVER, checkmark_color="white",
        ).pack(side="left", padx=(0, 20))

        self._btn_refresh = ctk.CTkButton(
            ctrl, text="Refresh Stats Data",
            width=160, font=FONT_BODY,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_PRIMARY,
            command=self._run_refresh,
        )
        self._btn_refresh.pack(side="left")

        # ── Scrollable body with sections ─────────────────────────────────
        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=30, pady=(0, 6))

        self._build_fg_section(scroll)
        self._build_ros_section(scroll)
        self._build_cbs_history_section(scroll)
        self._build_roster_section(scroll)
        self._build_share_section(scroll)

        # ── Log output ────────────────────────────────────────────────────
        self._output = ctk.CTkTextbox(
            self, font=FONT_MONO,
            fg_color=BG_PANEL, text_color=FG_DIM,
            border_width=0, corner_radius=0,
            wrap="word", state="disabled", height=120,
        )
        self._output.pack(fill="x", padx=30, pady=(0, 12))

    # ── Fangraphs full-season ─────────────────────────────────────────────────

    def _build_fg_section(self, parent):
        card = _section_card(parent, "FANGRAPHS PROJECTIONS  (full-season)")

        # fg_uuid row
        uuid_row = ctk.CTkFrame(card, fg_color="transparent")
        uuid_row.pack(fill="x", padx=14, pady=(0, 8))

        ctk.CTkLabel(
            uuid_row, text="fg_uuid cookie:", font=FONT_SMALL, text_color=FG_DIM,
        ).pack(side="left", padx=(0, 8))
        self._uuid_var = ctk.StringVar(value=self._cfg.get("fg_uuid", ""))
        ctk.CTkEntry(
            uuid_row, textvariable=self._uuid_var,
            width=320, font=FONT_SMALL, show="*",
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
            placeholder_text="paste from Chrome DevTools > Application > Cookies > fangraphs.com",
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            uuid_row, text="Save",
            width=60, height=28, font=FONT_SMALL,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_DIM,
            command=self._save_fg_uuid,
        ).pack(side="left")

        # Import button + status
        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 6))

        self._btn_fg_import = ctk.CTkButton(
            btn_row, text="Import from Fangraphs",
            width=220, font=FONT_BODY,
            fg_color="#2e7d32", hover_color="#1b5e20", text_color="white",
            command=self._run_fg_import,
        )
        self._btn_fg_import.pack(side="left", padx=(0, 16))

        self._fg_status_var = ctk.StringVar(value="")
        ctk.CTkLabel(
            btn_row, textvariable=self._fg_status_var,
            font=FONT_SMALL, text_color=GOLD, anchor="w",
        ).pack(side="left")

        # Per-file progress grid
        self._fg_file_labels: dict[str, ctk.CTkLabel] = {}
        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=14, pady=(0, 12))
        self._fg_grid = grid
        self._build_fg_file_grid()

    def _build_fg_file_grid(self):
        try:
            from fangraphs_importer import describe_targets
            targets = describe_targets()
        except Exception:
            return
        for widget in self._fg_grid.winfo_children():
            widget.destroy()
        self._fg_file_labels = {}
        for i, t in enumerate(targets):
            col = i % 2
            row = i // 2
            text  = ("OK " if t["exists"] else "-- ") + t["filename"]
            color = POSITIVE if t["exists"] else FG_DIM
            lbl = ctk.CTkLabel(
                self._fg_grid, text=text, font=FONT_SMALL,
                text_color=color, anchor="w", width=320,
            )
            lbl.grid(row=row, column=col, sticky="w", padx=(0, 12), pady=1)
            self._fg_file_labels[t["filename"]] = lbl

    def _save_fg_uuid(self):
        uuid = self._uuid_var.get().strip()
        self._cfg["fg_uuid"] = uuid
        _save_config(self._cfg)
        self._append_log("fg_uuid saved to config.\n")

    def _run_fg_import(self):
        uuid = self._uuid_var.get().strip()
        if not uuid:
            self._fg_status_var.set("Paste your fg_uuid first.")
            return
        self._cfg["fg_uuid"] = uuid
        _save_config(self._cfg)
        self._btn_fg_import.configure(state="disabled")
        self._fg_status_var.set("Importing...")
        for lbl in self._fg_file_labels.values():
            lbl.configure(text=".. " + lbl.cget("text").split(" ", 1)[-1], text_color=GOLD)
        self._set_log("Connecting to Fangraphs API...\n")
        cookies = {"fg_uuid": uuid, "fg_is_member": "true"}

        def worker():
            try:
                import requests, time as _time
                from fangraphs_importer import (
                    build_api_url, json_to_csv, save_csv_text,
                    ImportResult, PROJ_DIR, PROJECTION_TARGETS as TARGETS,
                )
                session = requests.Session()
                session.cookies.update(cookies)
                session.headers.update({
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
                    ),
                    "Referer": "https://www.fangraphs.com/",
                    "Accept": "application/json",
                })
                results = []
                for fg_type, stats, filename in TARGETS:
                    dest = PROJ_DIR / filename
                    url  = build_api_url(fg_type, stats)
                    try:
                        resp = session.get(url, timeout=30)
                        resp.raise_for_status()
                        data = resp.json()
                        if not isinstance(data, list) or not data:
                            raise ValueError("Unexpected response format")
                        csv_text = json_to_csv(data) if isinstance(data[0], dict) else resp.text
                        n_rows = save_csv_text(csv_text, dest)
                        r = ImportResult(filename, fg_type, stats, True, n_rows, "", dest)
                    except Exception as exc:
                        r = ImportResult(filename, fg_type, stats, False, 0, str(exc), dest)
                    results.append(r)
                    _r = r
                    self.after(0, lambda res=_r: self._on_fg_file_done(res, full=True))
                    _time.sleep(0.3)
                self.after(0, lambda: self._on_fg_complete(results, full=True))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self._append_log(f"Import error: {err}\n"))
                self.after(0, lambda: self._btn_fg_import.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_fg_file_done(self, result, full: bool):
        labels = self._fg_file_labels if full else self._ros_file_labels
        lbl = labels.get(result.filename)
        if lbl:
            if result.success:
                lbl.configure(text="OK " + result.filename, text_color=POSITIVE)
                self._append_log(f"[OK] {result.filename} ({result.rows} players)\n")
            else:
                lbl.configure(text="!! " + result.filename, text_color=NEGATIVE)
                self._append_log(f"[!!] {result.filename} FAILED: {result.error}\n")

    def _on_fg_complete(self, results, full: bool):
        from fangraphs_importer import format_results_summary
        summary = format_results_summary(results)
        self._append_log("\n" + summary)
        if full:
            self._btn_fg_import.configure(state="normal")
            self._build_fg_file_grid()
            missing = [r for r in results if not r.success]
            self._fg_status_var.set(
                "All 8 files imported." if not missing
                else f"{len(missing)} file(s) failed."
            )
        else:
            self._btn_ros_import.configure(state="normal")
            self._build_ros_file_grid()
            missing = [r for r in results if not r.success]
            self._ros_status_var.set(
                f"All {len(results)} ROS files imported." if not missing
                else f"{len(missing)} file(s) failed."
            )
        # Invalidate rate baseline so next eval uses fresh projections
        try:
            from sgp_engine import invalidate_rate_baseline_cache
            invalidate_rate_baseline_cache()
        except Exception:
            pass

    # ── Fangraphs ROS ─────────────────────────────────────────────────────────

    def _build_ros_section(self, parent):
        card = _section_card(parent, "FANGRAPHS REST-OF-SEASON (ROS) PROJECTIONS")

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 6))

        self._btn_ros_import = ctk.CTkButton(
            btn_row, text="Import ROS from Fangraphs",
            width=240, font=FONT_BODY,
            fg_color="#1565c0", hover_color="#0d47a1", text_color="white",
            command=self._run_ros_import,
        )
        self._btn_ros_import.pack(side="left", padx=(0, 16))

        self._ros_status_var = ctk.StringVar(value="")
        ctk.CTkLabel(
            btn_row, textvariable=self._ros_status_var,
            font=FONT_SMALL, text_color=GOLD, anchor="w",
        ).pack(side="left")

        ctk.CTkLabel(
            card,
            text="Uses the same fg_uuid cookie as above. Available once the season starts.",
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(anchor="w", padx=14, pady=(0, 6))

        self._ros_file_labels: dict[str, ctk.CTkLabel] = {}
        grid = ctk.CTkFrame(card, fg_color="transparent")
        grid.pack(fill="x", padx=14, pady=(0, 12))
        self._ros_grid = grid
        self._build_ros_file_grid()

    def _build_ros_file_grid(self):
        try:
            from fangraphs_importer import describe_ros_targets
            targets = describe_ros_targets()
        except Exception:
            return
        for widget in self._ros_grid.winfo_children():
            widget.destroy()
        self._ros_file_labels = {}
        for i, t in enumerate(targets):
            col = i % 2
            row = i // 2
            text  = ("OK " if t["exists"] else "-- ") + t["filename"]
            color = POSITIVE if t["exists"] else FG_DIM
            lbl = ctk.CTkLabel(
                self._ros_grid, text=text, font=FONT_SMALL,
                text_color=color, anchor="w", width=320,
            )
            lbl.grid(row=row, column=col, sticky="w", padx=(0, 12), pady=1)
            self._ros_file_labels[t["filename"]] = lbl

    def _run_ros_import(self):
        uuid = self._uuid_var.get().strip()
        if not uuid:
            self._ros_status_var.set("Paste your fg_uuid first (in the full-season section above).")
            return
        self._btn_ros_import.configure(state="disabled")
        self._ros_status_var.set("Importing ROS...")
        for lbl in self._ros_file_labels.values():
            lbl.configure(text=".. " + lbl.cget("text").split(" ", 1)[-1], text_color=GOLD)
        self._append_log("Connecting to Fangraphs API (ROS projections)...\n")
        cookies = {"fg_uuid": uuid, "fg_is_member": "true"}

        def worker():
            try:
                import requests, time as _time
                from fangraphs_importer import (
                    build_api_url, json_to_csv, save_csv_text,
                    ImportResult, PROJ_DIR, ROS_PROJECTION_TARGETS as ROS_TARGETS,
                )
                session = requests.Session()
                session.cookies.update(cookies)
                session.headers.update({
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
                    ),
                    "Referer": "https://www.fangraphs.com/",
                    "Accept": "application/json",
                })
                results = []
                for fg_type, stats, filename in ROS_TARGETS:
                    dest = PROJ_DIR / filename
                    url  = build_api_url(fg_type, stats)
                    try:
                        resp = session.get(url, timeout=30)
                        resp.raise_for_status()
                        data = resp.json()
                        if not isinstance(data, list) or not data:
                            raise ValueError("Unexpected response format")
                        csv_text = json_to_csv(data) if isinstance(data[0], dict) else resp.text
                        n_rows = save_csv_text(csv_text, dest)
                        r = ImportResult(filename, fg_type, stats, True, n_rows, "", dest)
                    except Exception as exc:
                        r = ImportResult(filename, fg_type, stats, False, 0, str(exc), dest)
                    results.append(r)
                    _r = r
                    self.after(0, lambda res=_r: self._on_fg_file_done(res, full=False))
                    _time.sleep(0.3)
                self.after(0, lambda: self._on_fg_complete(results, full=False))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self._append_log(f"ROS import error: {err}\n"))
                self.after(0, lambda: self._btn_ros_import.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    # ── CBS Transaction History + Bid Model ───────────────────────────────────

    def _build_cbs_history_section(self, parent):
        card = _section_card(parent, "CBS TRANSACTION HISTORY  (bid model training)")

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 4))

        self._btn_cbs_fetch = ctk.CTkButton(
            btn_row, text="Fetch All History + Retrain",
            width=260, font=FONT_BODY,
            fg_color="#6a1b9a", hover_color="#4a148c", text_color="white",
            command=self._run_cbs_history_fetch_all,
        )
        self._btn_cbs_fetch.pack(side="left", padx=(0, 10))

        import datetime as _dt
        _cur_yr = _dt.datetime.now().year
        self._btn_cbs_refresh = ctk.CTkButton(
            btn_row, text=f"Refresh {_cur_yr} + Retrain",
            width=200, font=FONT_BODY,
            fg_color="#1b5e20", hover_color="#2e7d32", text_color="white",
            command=self._run_cbs_refresh_current,
        )
        self._btn_cbs_refresh.pack(side="left", padx=(0, 16))

        self._cbs_status_var = ctk.StringVar(value=self._cbs_model_status())
        ctk.CTkLabel(
            btn_row, textvariable=self._cbs_status_var,
            font=FONT_SMALL, text_color=GOLD, anchor="w",
        ).pack(side="left")

        ctk.CTkLabel(
            card,
            text=(
                "Fetch All History: backfills 2021-2025 (skips years on disk), retrains.\n"
                f"Refresh {_cur_yr}: fetches current-season transactions, overwrites, retrains on all data."
            ),
            font=FONT_SMALL, text_color=FG_DIM, anchor="w", justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 12))

    @staticmethod
    def _cbs_model_status() -> str:
        try:
            from bid_model import MODEL_PATH
            if MODEL_PATH.exists():
                import time as _t
                days = int((_t.time() - MODEL_PATH.stat().st_mtime) // 86400)
                return f"Bid model: present (updated {days}d ago)"
            return "Bid model: not trained yet"
        except Exception:
            return "Bid model: status unknown"

    def _run_cbs_history_fetch_all(self):
        from bid_history import HISTORY_DIR

        all_years = [2021, 2022, 2023, 2024, 2025]
        missing = [y for y in all_years if not (HISTORY_DIR / f"transactions_{y}.json").exists()]

        cbs_user = self._cfg.get("username", "")
        cbs_pass = self._cfg.get("password", "")

        if missing and (not cbs_user or not cbs_pass):
            self._cbs_status_var.set("No CBS credentials. Enter them in Moves & Money > Settings first.")
            return

        self._btn_cbs_fetch.configure(state="disabled")

        if not missing:
            self._set_log(
                "All transaction files (2021-2025) already on disk.\n"
                "Retraining bid model from all available history...\n"
            )
        else:
            self._cbs_status_var.set(f"Fetching {len(missing)} years...")
            self._set_log(
                f"Fetching CBS transaction history for years: {missing}\n"
                f"(Skipping years with existing data on disk)\n\n"
            )

        def worker():
            try:
                total_txns = 0

                if missing:
                    from scraper import login as cbs_login, fetch_transactions, parse_transactions
                    from bid_history import save_transactions

                    session = cbs_login(cbs_user, cbs_pass)
                    self.after(0, lambda: self._append_log("Logged in to CBS Sports.\n\n"))

                    for year in missing:
                        self.after(0, lambda y=year: self._cbs_status_var.set(f"Fetching {y}..."))
                        self.after(0, lambda y=year: self._append_log(f"Fetching {y}... "))

                        try:
                            html = fetch_transactions(session, year=year)
                            txns = parse_transactions(html)
                            if txns:
                                save_transactions(txns, year)
                                total_txns += len(txns)
                                self.after(0, lambda n=len(txns): self._append_log(
                                    f"{n} transactions saved.\n",
                                ))
                            else:
                                self.after(0, lambda: self._append_log("no transactions found.\n"))
                        except Exception as e:
                            self.after(0, lambda err=str(e): self._append_log(f"error: {err}\n"))

                    msg = f"\nDone. {total_txns} total transactions across {len(missing)} years.\n"
                    self.after(0, lambda: self._append_log(msg))

                # Retrain on everything
                self.after(0, lambda: self._cbs_status_var.set("Retraining bid model..."))
                self.after(0, lambda: self._append_log("Retraining bid model from all history...\n"))
                self._retrain_bid_model_sync()

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._append_log(f"CBS fetch error: {err}\n"))
                self.after(0, lambda: self._cbs_status_var.set("CBS fetch failed."))
            finally:
                self.after(0, lambda: self._btn_cbs_fetch.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _run_cbs_refresh_current(self):
        """Fetch current season's transactions, overwrite JSON, retrain on all data."""
        import datetime as _dt
        current_year = _dt.datetime.now().year

        cbs_user = self._cfg.get("username", "")
        cbs_pass = self._cfg.get("password", "")

        if not cbs_user or not cbs_pass:
            self._cbs_status_var.set("No CBS credentials. Enter them in Moves & Money > Settings first.")
            return

        self._btn_cbs_refresh.configure(state="disabled")
        self._set_log(f"Refreshing {current_year} transactions from CBS...\n")

        def worker():
            try:
                from scraper import login as cbs_login, fetch_transactions, parse_transactions
                from bid_history import save_transactions

                session = cbs_login(cbs_user, cbs_pass)
                self.after(0, lambda: self._append_log("Logged in to CBS Sports.\n"))

                self.after(0, lambda: self._cbs_status_var.set(f"Fetching {current_year}..."))
                html = fetch_transactions(session, year=current_year)
                txns = parse_transactions(html)

                if txns:
                    save_transactions(txns, current_year)
                    msg = f"{len(txns)} transactions saved for {current_year}.\n"
                else:
                    msg = f"No transactions found for {current_year}.\n"

                self.after(0, lambda: self._append_log(msg))

                # Retrain on all available data (historical + current)
                self.after(0, lambda: self._cbs_status_var.set("Retraining bid model..."))
                self.after(0, lambda: self._append_log("Retraining bid model from all history...\n"))
                self._retrain_bid_model_sync()

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._append_log(f"Refresh error: {err}\n"))
                self.after(0, lambda: self._cbs_status_var.set("Refresh failed."))
            finally:
                self.after(0, lambda: self._btn_cbs_refresh.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _retrain_bid_model_sync(self):
        """Retrain bid model. Call from a background thread (not the main thread)."""
        try:
            from bid_history import build_bid_training_frame
            from bid_model import BidModel, invalidate_bid_model_cache
            df = build_bid_training_frame()
            if df.empty or len(df) < 30:
                msg = (
                    f"Only {len(df)} bid rows (need 30+). "
                    "Heuristic fallback active.\n"
                )
                self.after(0, lambda: self._append_log(msg))
                self.after(0, lambda: self._cbs_status_var.set("Bid model: insufficient data."))
            else:
                BidModel.train_and_save(df)
                invalidate_bid_model_cache()
                years = sorted(df["year"].dropna().astype(int).unique().tolist())
                msg = f"Bid model retrained on {len(df)} rows ({', '.join(map(str, years))}).\n"
                self.after(0, lambda: self._append_log(msg))
                self.after(0, lambda: self._cbs_status_var.set(self._cbs_model_status()))
        except Exception as exc:
            err = str(exc)
            self.after(0, lambda: self._append_log(f"Bid model retrain failed: {err}\n"))
            self.after(0, lambda: self._cbs_status_var.set("Bid model: retrain failed."))

    # ── CBS Roster Fetch + Team Profiles ─────────────────────────────────────

    def _build_roster_section(self, parent):
        card = _section_card(parent, "CBS ROSTERS + TEAM PROFILES  (opponent weakness)")

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 4))

        self._btn_roster = ctk.CTkButton(
            btn_row, text="Refresh Rosters + Build Profiles",
            width=260, font=FONT_BODY,
            fg_color="#00695c", hover_color="#004d40", text_color="white",
            command=self._run_roster_fetch,
        )
        self._btn_roster.pack(side="left", padx=(0, 16))

        self._roster_status_var = ctk.StringVar(value=self._roster_status())
        ctk.CTkLabel(
            btn_row, textvariable=self._roster_status_var,
            font=FONT_SMALL, text_color=GOLD, anchor="w",
        ).pack(side="left")

        ctk.CTkLabel(
            card,
            text=(
                "Scrapes active rosters from ayrl.baseball.cbssports.com\n"
                "and builds per-team SGP weakness profiles used in opponent analysis."
            ),
            font=FONT_SMALL, text_color=FG_DIM, anchor="w", justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 12))

    @staticmethod
    def _roster_status() -> str:
        try:
            import re as _re, time as _t
            from roster import ROSTER_DIR
            files = sorted(ROSTER_DIR.glob("rosters_*.json"), reverse=True)
            if not files:
                return "Rosters: not fetched yet"
            newest = files[0]
            m = _re.search(r"rosters_(\d{4})\.json", newest.name)
            yr = m.group(1) if m else "?"
            days = int((_t.time() - newest.stat().st_mtime) // 86400)
            has_profiles = (ROSTER_DIR / f"profiles_{yr}.json").exists()
            note = " + profiles" if has_profiles else " (profiles not built)"
            return f"Rosters {yr}: fetched {days}d ago{note}"
        except Exception:
            return "Rosters: status unknown"

    def _run_roster_fetch(self):
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            self._roster_status_var.set("Invalid year.")
            return

        cbs_user = self._cfg.get("username", "")
        cbs_pass = self._cfg.get("password", "")
        if not cbs_user or not cbs_pass:
            self._roster_status_var.set("No CBS credentials — enter them in Moves & Money > Settings first.")
            return

        self._btn_roster.configure(state="disabled")
        self._roster_status_var.set(f"Fetching rosters for {year}...")
        self._set_log(f"Logging into CBS Sports (year {year})...\n")

        def worker():
            try:
                from scraper import login as cbs_login
                session = cbs_login(cbs_user, cbs_pass)
                self.after(0, lambda: self._append_log("Logged in. Fetching team rosters...\n"))

                from roster import fetch_all_rosters, save_rosters
                rosters = fetch_all_rosters(session, year)
                if not rosters:
                    self.after(0, lambda: self._append_log(
                        "No roster data returned. CBS page format may have changed.\n"
                    ))
                    self.after(0, lambda: self._roster_status_var.set("Roster fetch failed."))
                    self.after(0, lambda: self._btn_roster.configure(state="normal"))
                    return

                out_path = save_rosters(rosters, year)
                n_teams   = len(rosters)
                n_players = sum(len(p) for p in rosters.values())
                msg = (
                    f"Saved {n_teams} team rosters ({n_players} players total) "
                    f"to {out_path.name}\nBuilding team SGP profiles...\n"
                )
                self.after(0, lambda: self._append_log(msg))

                from standings_context import load_current_standings
                standings = load_current_standings(year)
                from team_profile import build_all_profiles, save_profiles
                profiles = build_all_profiles(year, rosters, standings)
                profiles_path = save_profiles(profiles, year)

                try:
                    from evaluator import invalidate_roster_profile_cache
                    invalidate_roster_profile_cache()
                except Exception:
                    pass

                n_with_proj = sum(p.n_players for p in profiles.values())
                done_msg = (
                    f"Team profiles built for {len(profiles)} teams "
                    f"({n_with_proj} players with projections).\n"
                    f"Profiles saved to {profiles_path.name}\n"
                )
                self.after(0, lambda: self._append_log(done_msg))
                self.after(0, lambda: self._roster_status_var.set(self._roster_status()))
                self.after(0, lambda: self._btn_roster.configure(state="normal"))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._append_log(f"Roster fetch error: {err}\n"))
                self.after(0, lambda: self._roster_status_var.set("Roster fetch failed."))
                self.after(0, lambda: self._btn_roster.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    # ── Share Updates (git commit + push data only) ────────────────────────────

    def _build_share_section(self, parent):
        card = _section_card(parent, "SHARE DATA UPDATES")

        ctk.CTkLabel(
            card,
            text=(
                "After refreshing projections, rosters, or transactions, publish\n"
                "the updated data so both owners see the same numbers."
            ),
            font=FONT_SMALL, text_color=FG_DIM, anchor="w", justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 6))

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 4))

        self._btn_share = ctk.CTkButton(
            btn_row, text="Publish Data Updates",
            width=220, font=FONT_BODY,
            fg_color=GOLD, hover_color="#D4911F", text_color="#1B2A5E",
            command=self._run_share,
        )
        self._btn_share.pack(side="left", padx=(0, 16))

        self._share_status_var = ctk.StringVar(value="")
        ctk.CTkLabel(
            btn_row, textvariable=self._share_status_var,
            font=FONT_SMALL, text_color=GOLD, anchor="w",
        ).pack(side="left")

        # Show last sync info
        self._share_info_var = ctk.StringVar(value=self._share_info())
        ctk.CTkLabel(
            card, textvariable=self._share_info_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(anchor="w", padx=14, pady=(0, 12))

    @staticmethod
    def _share_info() -> str:
        """Show when data was last published."""
        try:
            import subprocess
            result = subprocess.run(
                ["git", "log", "-1", "--format=%cd", "--date=relative",
                 "--", "move_evaluator/data/"],
                cwd=str(_ROOT), capture_output=True, text=True, timeout=5,
            )
            if result.returncode == 0 and result.stdout.strip():
                return f"Data last published: {result.stdout.strip()}"
            return "Data has not been published yet."
        except Exception:
            return ""

    def _run_share(self):
        """Commit and push only data files (projections, league history, draft log)."""
        self._btn_share.configure(state="disabled")
        self._share_status_var.set("Publishing...")
        self._append_log("\nPublishing data updates...\n")

        def worker():
            import subprocess

            def _git(*args, timeout=15):
                r = subprocess.run(
                    ["git"] + list(args),
                    cwd=str(_ROOT), capture_output=True, text=True, timeout=timeout,
                )
                return r.returncode, (r.stdout + r.stderr).strip()

            try:
                # Check if remote exists
                code, out = _git("remote")
                if code != 0 or "origin" not in out:
                    self.after(0, lambda: self._share_done(
                        "No remote configured. Ask John to set up GitHub."
                    ))
                    return

                # Stage ONLY data files (never code)
                data_paths = [
                    "move_evaluator/data/projections/",
                    "move_evaluator/data/league_history/",
                    "move_evaluator/data/draft_log/",
                    "move_evaluator/data/il_history/",
                ]
                staged_any = False
                for path in data_paths:
                    code, _ = _git("add", path)
                    if code == 0:
                        staged_any = True

                # Check if there's anything to commit
                code, diff = _git("diff", "--cached", "--stat")
                if not diff.strip():
                    self.after(0, lambda: self._share_done("Already up to date. No new data to publish."))
                    return

                self.after(0, lambda: self._append_log(f"Staged changes:\n{diff}\n"))

                # Commit with descriptive message
                import datetime as _dt
                timestamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
                code, out = _git("commit", "-m", f"Data refresh ({timestamp})")
                if code != 0:
                    self.after(0, lambda: self._share_done(f"Commit failed: {out}"))
                    return

                self.after(0, lambda: self._append_log("Committed. Pushing to GitHub...\n"))

                # Push
                code, out = _git("push", "origin", "main", timeout=30)
                if code != 0:
                    # Try pulling first then pushing (in case other user pushed)
                    self.after(0, lambda: self._append_log("Push failed. Pulling latest first...\n"))
                    _git("pull", "--ff-only", "origin", "main", timeout=30)
                    code, out = _git("push", "origin", "main", timeout=30)

                if code == 0:
                    self.after(0, lambda: self._share_done("Data published successfully."))
                else:
                    self.after(0, lambda: self._share_done(f"Push failed: {out}"))

            except Exception as exc:
                self.after(0, lambda: self._share_done(f"Error: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _share_done(self, msg: str):
        self._btn_share.configure(state="normal")
        self._share_status_var.set(msg)
        self._share_info_var.set(self._share_info())
        self._append_log(f"{msg}\n")

    # ── Stats refresh (pybaseball / MLB API / NFBC) ───────────────────────────

    def _run_refresh(self):
        try:
            year = int(self._year_var.get().strip())
        except ValueError:
            self._append_log("Invalid year.\n")
            return
        force = self._force_var.get()
        self._btn_refresh.configure(state="disabled")
        self._set_log("Starting stats data refresh...\n")

        def worker():
            import io, contextlib
            from data_fetcher import refresh_all
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    status = refresh_all(year=year, force=force)
                log = buf.getvalue()
                lines = [log, "\n--- Summary ---"]
                for src, result in status.items():
                    icon = "OK" if result.startswith("ok") else ("!!" if "MISSING" in result else "XX")
                    lines.append(f"  [{icon}] {src}: {result}")
                self.after(0, lambda: self._set_log("\n".join(lines)))
            except Exception as exc:
                self.after(0, lambda: self._set_log(f"Refresh error: {exc}"))
            finally:
                self.after(0, lambda: self._btn_refresh.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    # ── Log helpers ───────────────────────────────────────────────────────────

    def _set_log(self, text: str):
        self._output.configure(state="normal")
        self._output.delete("0.0", "end")
        self._output.insert("end", text)
        self._output.configure(state="disabled")

    def _append_log(self, text: str):
        self._output.configure(state="normal")
        self._output.insert("end", text)
        self._output.see("end")
        self._output.configure(state="disabled")
