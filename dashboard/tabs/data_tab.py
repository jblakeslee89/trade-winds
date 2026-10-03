"""
data_tab.py -- Data Refresh tab.

Simplified UI with three clear steps:
  Step 1  ▸  Update Projections  (Fangraphs)
  Step 2  ▸  Update CBS Data     (rosters + transactions)
  Step 3  ▸  Publish & Share     (push to GitHub so both owners see the same numbers)

Advanced options (stats refresh, force re-download, ROS projections)
are tucked into a collapsible section at the bottom.
"""

from __future__ import annotations

import datetime as _dt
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
    FONT_HEADER, FONT_SUBHEADER, FONT_BODY, FONT_SMALL, FONT_MONO,
)
from dashboard.widgets.explainers import InfoButton
from league_config import current_year

# ── Paths ─────────────────────────────────────────────────────────────────────

_ROOT     = Path(__file__).parent.parent.parent
_ME_DIR   = _ROOT / "move_evaluator"
_AYRL_DIR = _ROOT / "ayrl_tool"
_CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"

# ── Explainer copy ────────────────────────────────────────────────────────────

_DATA_INFO = """\
What each data source feeds, and how fresh it needs to be:

• Full-season projections (Step 1): ATC, Steamer, ZiPS, and Fangraphs Depth Charts (8 CSV files). They drive the player rankings, the 45/35/20 projection blend, and draft values. Refresh occasionally; weekly is plenty.

• Rest-of-season projections (Advanced: Import ROS Projections): Steamer ROS, ZiPS DC ROS, and Depth Charts ROS (6 files). These feed the rest-of-season half of the season forecast. Stale ROS files (older than about 48 hours) distort the forecast, usually inflating it. If the forecast looks off, suspect these first.

• Season actuals (fetched automatically): year-to-date batting and pitching lines from Fangraphs. They feed the banked half of the forecast and re-download on their own whenever the cache is older than 18 hours; a failed fetch leaves the forecast leaning on old numbers.

• CBS rosters and transactions (Step 2): feed everything team-related (team profiles, opponent impact, the Cut Advisor, and the bid model, which retrains after each fetch). Refresh after any league moves.

• Stats caches (Advanced: Refresh Stats Data): Statcast, batting order history, IL history, NFBC ADP, and FAAB market data. The summary also flags any missing projection files.

• FAAB market (Advanced): NFBC AWB clearing prices from Fangraphs; updates weekly.

• Publish (Step 3): commits and pushes data files only (never code) so both owners see the same numbers.
"""


def _ensure_me_path():
    for p in (str(_ME_DIR), str(_AYRL_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)


def _load_config() -> dict:
    if _CONFIG_PATH.exists():
        try:
            return json.loads(_CONFIG_PATH.read_text())
        except Exception:
            pass
    return {}


def _save_config(cfg: dict):
    _CONFIG_PATH.write_text(json.dumps(cfg, indent=2))


# ── Step card builder ────────────────────────────────────────────────────────

def _step_card(parent, step_num: int, title: str, subtitle: str) -> ctk.CTkFrame:
    """
    Return a themed card with a step number badge, title, and subtitle.
    """
    card = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=10)
    card.pack(fill="x", padx=0, pady=(0, 12))

    header = ctk.CTkFrame(card, fg_color="transparent")
    header.pack(fill="x", padx=16, pady=(14, 4))

    # Step badge
    badge = ctk.CTkLabel(
        header, text=f" {step_num} ",
        font=("SF Pro Display", 13, "bold"),
        fg_color=GOLD, text_color="#1B2A5E",
        corner_radius=12, width=28, height=28,
    )
    badge.pack(side="left", padx=(0, 10))

    # Title + subtitle stacked
    text_frame = ctk.CTkFrame(header, fg_color="transparent")
    text_frame.pack(side="left", fill="x", expand=True)
    ctk.CTkLabel(
        text_frame, text=title,
        font=FONT_SUBHEADER, text_color=FG_PRIMARY, anchor="w",
    ).pack(anchor="w")
    ctk.CTkLabel(
        text_frame, text=subtitle,
        font=FONT_SMALL, text_color=FG_DIM, anchor="w",
    ).pack(anchor="w")

    return card


class DataTab(ctk.CTkFrame):
    """Data Refresh: three simple steps to keep projections current."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        _ensure_me_path()
        self._cfg: dict = _load_config()
        self._build()

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self):
        # ── Header ────────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=30, pady=(22, 2))
        ctk.CTkLabel(
            hdr, text="Data Refresh",
            font=FONT_HEADER, text_color=GOLD,
        ).pack(side="left")
        InfoButton(hdr, "Data Refresh", _DATA_INFO).pack(side="left", padx=(12, 0))

        ctk.CTkLabel(
            self, text="Keep projections and rosters up to date in three steps.",
            font=FONT_SMALL, text_color=FG_DIM,
        ).pack(anchor="w", padx=30, pady=(0, 12))

        # ── Scrollable body ───────────────────────────────────────────
        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=30, pady=(0, 6))

        self._build_step1_projections(scroll)
        self._build_step2_cbs(scroll)
        self._build_step3_publish(scroll)
        self._build_advanced(scroll)

        # ── Log output ────────────────────────────────────────────────
        self._output = ctk.CTkTextbox(
            self, font=FONT_MONO,
            fg_color=BG_PANEL, text_color=FG_DIM,
            border_width=0, corner_radius=0,
            wrap="word", state="disabled", height=110,
        )
        self._output.pack(fill="x", padx=30, pady=(0, 12))

    # ══════════════════════════════════════════════════════════════════════════
    # STEP 1: Update Projections
    # ══════════════════════════════════════════════════════════════════════════

    def _build_step1_projections(self, parent):
        card = _step_card(
            parent, 1,
            "Update Projections",
            "Import the latest player projections from Fangraphs.",
        )

        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="x", padx=16, pady=(4, 14))

        # fg_uuid setup row (simplified)
        cookie_row = ctk.CTkFrame(body, fg_color="transparent")
        cookie_row.pack(fill="x", pady=(0, 8))

        saved_uuid = self._cfg.get("fg_uuid", "")
        if saved_uuid:
            cookie_hint = "Fangraphs cookie saved  ✓"
            cookie_color = POSITIVE
        else:
            cookie_hint = "Paste your Fangraphs cookie below (one-time setup):"
            cookie_color = GOLD

        self._cookie_hint_label = ctk.CTkLabel(
            cookie_row, text=cookie_hint,
            font=FONT_SMALL, text_color=cookie_color, anchor="w",
        )
        self._cookie_hint_label.pack(anchor="w", pady=(0, 2))

        input_row = ctk.CTkFrame(body, fg_color="transparent")
        input_row.pack(fill="x", pady=(0, 8))

        self._uuid_var = ctk.StringVar(value=saved_uuid)
        self._uuid_entry = ctk.CTkEntry(
            input_row, textvariable=self._uuid_var,
            font=FONT_SMALL, show="*",
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
            placeholder_text="fg_uuid from Chrome > DevTools > Application > Cookies",
        )
        self._uuid_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))

        ctk.CTkButton(
            input_row, text="Save Cookie",
            width=100, height=30, font=FONT_SMALL,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_DIM,
            command=self._save_fg_uuid,
        ).pack(side="left")

        # Import button
        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", pady=(0, 0))

        self._btn_fg_import = ctk.CTkButton(
            btn_row, text="⬇  Import Projections",
            width=220, height=38, font=FONT_BODY,
            fg_color="#2e7d32", hover_color="#1b5e20", text_color="white",
            command=self._run_fg_import,
        )
        self._btn_fg_import.pack(side="left", padx=(0, 16))

        self._fg_status_var = ctk.StringVar(value=self._projection_status())
        ctk.CTkLabel(
            btn_row, textvariable=self._fg_status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(side="left")

    @staticmethod
    def _projection_status() -> str:
        """Show how current the projection files are."""
        try:
            import time as _t
            proj_dir = _ME_DIR / "data" / "projections"
            csvs = list(proj_dir.glob("*.csv"))
            if not csvs:
                return "No projections imported yet."
            newest = max(csvs, key=lambda f: f.stat().st_mtime)
            days = int((_t.time() - newest.stat().st_mtime) // 86400)
            n = len(csvs)
            if days == 0:
                return f"{n} projection files (updated today)"
            elif days == 1:
                return f"{n} projection files (updated yesterday)"
            else:
                return f"{n} projection files (updated {days} days ago)"
        except Exception:
            return ""

    def _save_fg_uuid(self):
        uuid = self._uuid_var.get().strip()
        if not uuid:
            return
        self._cfg["fg_uuid"] = uuid
        _save_config(self._cfg)
        self._cookie_hint_label.configure(text="Fangraphs cookie saved  ✓", text_color=POSITIVE)
        self._append_log("Fangraphs cookie saved.\n")

    def _run_fg_import(self):
        uuid = self._uuid_var.get().strip()
        if not uuid:
            self._fg_status_var.set("Paste your Fangraphs cookie first.")
            return
        self._cfg["fg_uuid"] = uuid
        _save_config(self._cfg)
        self._btn_fg_import.configure(state="disabled")
        self._fg_status_var.set("Importing...")
        self._set_log("Connecting to Fangraphs...\n")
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
                    self.after(0, lambda res=_r: self._on_fg_file_done(res))
                    _time.sleep(0.3)
                self.after(0, lambda: self._on_fg_import_complete(results))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self._append_log(f"Import error: {err}\n"))
                self.after(0, lambda: self._btn_fg_import.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_fg_file_done(self, result):
        if result.success:
            self._append_log(f"  ✓  {result.filename} ({result.rows} players)\n")
        else:
            self._append_log(f"  ✗  {result.filename}: {result.error}\n")

    def _on_fg_import_complete(self, results):
        failed = [r for r in results if not r.success]
        if not failed:
            self._fg_status_var.set(f"All {len(results)} files imported  ✓")
            self._append_log(f"\nDone! All {len(results)} projection files updated.\n")
        else:
            self._fg_status_var.set(f"{len(failed)} file(s) failed.")
            self._append_log(f"\n{len(failed)} file(s) failed. Check the log above.\n")
        self._btn_fg_import.configure(state="normal")
        # Invalidate caches
        try:
            from sgp_engine import invalidate_rate_baseline_cache
            invalidate_rate_baseline_cache()
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════════════════════
    # STEP 2: Update CBS Data (rosters + transactions)
    # ══════════════════════════════════════════════════════════════════════════

    def _build_step2_cbs(self, parent):
        card = _step_card(
            parent, 2,
            "Update CBS Data",
            "Fetch current rosters and transactions from CBS Sports.",
        )

        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="x", padx=16, pady=(4, 14))

        # CBS credentials status
        cbs_user = self._cfg.get("username", "")
        if cbs_user:
            creds_text = f"Logged in as: {cbs_user}"
            creds_color = POSITIVE
        else:
            creds_text = "No CBS credentials. Run setup.sh or enter them in Moves & Money settings."
            creds_color = GOLD

        ctk.CTkLabel(
            body, text=creds_text,
            font=FONT_SMALL, text_color=creds_color, anchor="w",
        ).pack(anchor="w", pady=(0, 8))

        # Two buttons side by side: Rosters + Transactions
        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", pady=(0, 4))

        self._btn_cbs_all = ctk.CTkButton(
            btn_row, text="⬇  Update Rosters & Transactions",
            width=280, height=38, font=FONT_BODY,
            fg_color="#00695c", hover_color="#004d40", text_color="white",
            command=self._run_cbs_all,
        )
        self._btn_cbs_all.pack(side="left", padx=(0, 16))

        self._cbs_status_var = ctk.StringVar(value=self._cbs_data_status())
        ctk.CTkLabel(
            btn_row, textvariable=self._cbs_status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(side="left")

    def _cbs_data_status(self) -> str:
        """Summarize how current the CBS data is."""
        parts = []
        try:
            import time as _t
            from roster import ROSTER_DIR
            files = sorted(ROSTER_DIR.glob("rosters_*.json"), reverse=True)
            if files:
                days = int((_t.time() - files[0].stat().st_mtime) // 86400)
                if days == 0:
                    parts.append("Rosters: today")
                elif days == 1:
                    parts.append("Rosters: yesterday")
                else:
                    parts.append(f"Rosters: {days}d ago")
            else:
                parts.append("Rosters: not fetched")
        except Exception:
            pass

        try:
            import time as _t
            from bid_history import HISTORY_DIR
            cur_yr = _dt.datetime.now().year
            txn_file = HISTORY_DIR / f"transactions_{cur_yr}.json"
            if txn_file.exists():
                days = int((_t.time() - txn_file.stat().st_mtime) // 86400)
                if days == 0:
                    parts.append("Transactions: today")
                elif days == 1:
                    parts.append("Transactions: yesterday")
                else:
                    parts.append(f"Transactions: {days}d ago")
            else:
                parts.append("Transactions: not fetched")
        except Exception:
            pass

        return "  |  ".join(parts) if parts else ""

    def _run_cbs_all(self):
        """One button: fetch rosters + current-year transactions + retrain bid model."""
        cbs_user = self._cfg.get("username", "")
        cbs_pass = self._cfg.get("password", "")

        if not cbs_user or not cbs_pass:
            self._cbs_status_var.set("No CBS credentials. Run setup.sh first.")
            return

        try:
            year = int(self._get_year())
        except ValueError:
            year = current_year()

        self._btn_cbs_all.configure(state="disabled")
        self._cbs_status_var.set("Updating...")
        self._set_log("Logging into CBS Sports...\n")

        def worker():
            try:
                from scraper import login as cbs_login, fetch_transactions, parse_transactions
                from bid_history import save_transactions

                session = cbs_login(cbs_user, cbs_pass)
                self.after(0, lambda: self._append_log("Logged in.\n\n"))

                # ── Fetch rosters ──────────────────────────────────────────
                self.after(0, lambda: self._cbs_status_var.set("Fetching rosters..."))
                self.after(0, lambda: self._append_log("Fetching team rosters...\n"))

                try:
                    from roster import fetch_all_rosters, save_rosters
                    rosters = fetch_all_rosters(session, year)
                    if rosters:
                        out_path = save_rosters(rosters, year)
                        n_teams = len(rosters)
                        n_players = sum(len(p) for p in rosters.values())
                        self.after(0, lambda: self._append_log(
                            f"  ✓  {n_teams} teams, {n_players} players saved.\n"
                        ))

                        # Build profiles
                        self.after(0, lambda: self._append_log("  Building team profiles...\n"))
                        from standings_context import load_current_standings
                        standings = load_current_standings(year)
                        from team_profile import build_all_profiles, save_profiles
                        profiles = build_all_profiles(year, rosters, standings)
                        save_profiles(profiles, year)
                        self.after(0, lambda: self._append_log(
                            f"  ✓  Profiles built for {len(profiles)} teams.\n\n"
                        ))
                        try:
                            from evaluator import invalidate_roster_profile_cache
                            invalidate_roster_profile_cache()
                        except Exception:
                            pass
                    else:
                        self.after(0, lambda: self._append_log(
                            "  ✗  No roster data returned.\n\n"
                        ))
                except Exception as exc:
                    self.after(0, lambda: self._append_log(
                        f"  ✗  Roster fetch failed: {exc}\n\n"
                    ))

                # ── Fetch transactions ─────────────────────────────────────
                self.after(0, lambda: self._cbs_status_var.set("Fetching transactions..."))
                self.after(0, lambda: self._append_log("Fetching transactions...\n"))

                try:
                    html = fetch_transactions(session, year=year)
                    txns = parse_transactions(html)
                    if txns:
                        save_transactions(txns, year)
                        self.after(0, lambda: self._append_log(
                            f"  ✓  {len(txns)} transactions saved for {year}.\n"
                        ))
                    else:
                        self.after(0, lambda: self._append_log(
                            f"  No transactions found for {year} (season may not have started).\n"
                        ))
                except Exception as exc:
                    self.after(0, lambda: self._append_log(
                        f"  ✗  Transaction fetch failed: {exc}\n"
                    ))

                # ── Retrain bid model ──────────────────────────────────────
                self.after(0, lambda: self._cbs_status_var.set("Training bid model..."))
                self.after(0, lambda: self._append_log("\nRetraining bid model...\n"))
                self._retrain_bid_model_sync()

                self.after(0, lambda: self._cbs_status_var.set(self._cbs_data_status()))
                self.after(0, lambda: self._append_log("\nCBS data update complete.\n"))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._append_log(f"CBS error: {err}\n"))
                self.after(0, lambda: self._cbs_status_var.set("Update failed."))
            finally:
                self.after(0, lambda: self._btn_cbs_all.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _retrain_bid_model_sync(self):
        """Retrain bid model. Call from a background thread (not the main thread)."""
        try:
            from bid_history import build_bid_training_frame
            from bid_model import BidModel, invalidate_bid_model_cache
            df = build_bid_training_frame()
            if df.empty or len(df) < 30:
                msg = f"  {len(df)} bid rows (need 30+). Using heuristic fallback.\n"
                self.after(0, lambda: self._append_log(msg))
            else:
                BidModel.train_and_save(df)
                invalidate_bid_model_cache()
                msg = f"  ✓  Bid model trained on {len(df)} transactions.\n"
                self.after(0, lambda: self._append_log(msg))
        except Exception as exc:
            err = str(exc)
            self.after(0, lambda: self._append_log(f"  ✗  Bid model training failed: {err}\n"))

    # ══════════════════════════════════════════════════════════════════════════
    # STEP 3: Publish & Share
    # ══════════════════════════════════════════════════════════════════════════

    def _build_step3_publish(self, parent):
        card = _step_card(
            parent, 3,
            "Publish & Share",
            "Push your refreshed data so both owners see the same numbers.",
        )

        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="x", padx=16, pady=(4, 14))

        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x")

        self._btn_share = ctk.CTkButton(
            btn_row, text="⬆  Publish Data",
            width=180, height=38, font=FONT_BODY,
            fg_color=GOLD, hover_color="#D4911F", text_color="#1B2A5E",
            command=self._run_share,
        )
        self._btn_share.pack(side="left", padx=(0, 16))

        self._share_status_var = ctk.StringVar(value=self._share_info())
        ctk.CTkLabel(
            btn_row, textvariable=self._share_status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(side="left")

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
                return f"Last published: {result.stdout.strip()}"
            return "Not published yet."
        except Exception:
            return ""

    def _run_share(self):
        """Commit and push only data files (projections, league history, draft log)."""
        self._btn_share.configure(state="disabled")
        self._share_status_var.set("Publishing...")
        self._append_log("\nPublishing data...\n")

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
                    "move_evaluator/data/rosters/",
                ]
                for path in data_paths:
                    _git("add", path)

                # Check if there's anything to commit
                code, diff = _git("diff", "--cached", "--stat")
                if not diff.strip():
                    self.after(0, lambda: self._share_done("Already up to date."))
                    return

                self.after(0, lambda: self._append_log(f"Changes:\n{diff}\n"))

                # Commit
                timestamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
                code, out = _git("commit", "-m", f"Data refresh ({timestamp})")
                if code != 0:
                    self.after(0, lambda: self._share_done(f"Commit failed: {out}"))
                    return

                self.after(0, lambda: self._append_log("Pushing to GitHub...\n"))

                # Push (pull first if needed)
                code, out = _git("push", "origin", "main", timeout=30)
                if code != 0:
                    self.after(0, lambda: self._append_log("Syncing with remote first...\n"))
                    _git("pull", "--ff-only", "origin", "main", timeout=30)
                    code, out = _git("push", "origin", "main", timeout=30)

                if code == 0:
                    self.after(0, lambda: self._share_done("Published  ✓"))
                else:
                    self.after(0, lambda: self._share_done(f"Push failed: {out}"))

            except Exception as exc:
                self.after(0, lambda: self._share_done(f"Error: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _share_done(self, msg: str):
        self._btn_share.configure(state="normal")
        self._share_status_var.set(msg)
        self._append_log(f"{msg}\n")

    # ══════════════════════════════════════════════════════════════════════════
    # ADVANCED (collapsible)
    # ══════════════════════════════════════════════════════════════════════════

    def _build_advanced(self, parent):
        # Toggle button
        self._adv_open = False
        self._adv_toggle = ctk.CTkButton(
            parent, text="▸  Advanced Options",
            font=FONT_SMALL, text_color=FG_DIM,
            fg_color="transparent", hover_color=BG_HOVER,
            anchor="w", command=self._toggle_advanced,
        )
        self._adv_toggle.pack(anchor="w", pady=(4, 4))

        # Collapsible frame (hidden by default)
        self._adv_frame = ctk.CTkFrame(parent, fg_color="transparent")
        # Don't pack yet

        self._build_adv_contents()

    def _toggle_advanced(self):
        self._adv_open = not self._adv_open
        if self._adv_open:
            self._adv_toggle.configure(text="▾  Advanced Options")
            self._adv_frame.pack(fill="x", pady=(0, 8))
        else:
            self._adv_toggle.configure(text="▸  Advanced Options")
            self._adv_frame.pack_forget()

    def _build_adv_contents(self):
        f = self._adv_frame

        # ── Season year ───────────────────────────────────────────────
        row1 = ctk.CTkFrame(f, fg_color=BG_PANEL, corner_radius=8)
        row1.pack(fill="x", pady=(0, 8))
        inner1 = ctk.CTkFrame(row1, fg_color="transparent")
        inner1.pack(fill="x", padx=14, pady=10)

        ctk.CTkLabel(inner1, text="Season:", font=FONT_BODY, text_color=FG_DIM).pack(side="left")
        self._year_var = ctk.StringVar(value=str(current_year()))
        ctk.CTkEntry(
            inner1, textvariable=self._year_var, width=64, font=FONT_BODY,
            fg_color=BG_INPUT, border_color=BG_HOVER, text_color=FG_PRIMARY,
        ).pack(side="left", padx=(6, 20))

        self._force_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            inner1, text="Force re-download (ignore cache)",
            variable=self._force_var,
            font=FONT_SMALL, text_color=FG_DIM,
            fg_color=BLUE, hover_color=BG_HOVER, checkmark_color="white",
        ).pack(side="left", padx=(0, 20))

        self._btn_refresh = ctk.CTkButton(
            inner1, text="Refresh Stats Data",
            width=160, font=FONT_BODY,
            fg_color=BG_HOVER, hover_color=BG_PANEL, text_color=FG_PRIMARY,
            command=self._run_refresh,
        )
        self._btn_refresh.pack(side="left")

        # ── ROS Projections ───────────────────────────────────────────
        row2 = ctk.CTkFrame(f, fg_color=BG_PANEL, corner_radius=8)
        row2.pack(fill="x", pady=(0, 8))
        inner2 = ctk.CTkFrame(row2, fg_color="transparent")
        inner2.pack(fill="x", padx=14, pady=10)

        self._btn_ros_import = ctk.CTkButton(
            inner2, text="Import ROS Projections",
            width=200, font=FONT_BODY,
            fg_color="#1565c0", hover_color="#0d47a1", text_color="white",
            command=self._run_ros_import,
        )
        self._btn_ros_import.pack(side="left", padx=(0, 12))

        self._ros_status_var = ctk.StringVar(value="")
        ctk.CTkLabel(
            inner2, textvariable=self._ros_status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(side="left", padx=(0, 12))

        ctk.CTkLabel(
            inner2, text="(Rest-of-season projections. Available once the season starts.)",
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(side="left")

        # ── Backfill historical transactions ──────────────────────────
        row3 = ctk.CTkFrame(f, fg_color=BG_PANEL, corner_radius=8)
        row3.pack(fill="x", pady=(0, 8))
        inner3 = ctk.CTkFrame(row3, fg_color="transparent")
        inner3.pack(fill="x", padx=14, pady=10)

        self._btn_cbs_backfill = ctk.CTkButton(
            inner3, text="Backfill 2021-2025 Transactions",
            width=260, font=FONT_BODY,
            fg_color="#6a1b9a", hover_color="#4a148c", text_color="white",
            command=self._run_cbs_history_fetch_all,
        )
        self._btn_cbs_backfill.pack(side="left", padx=(0, 12))

        self._backfill_status_var = ctk.StringVar(value=self._cbs_model_status())
        ctk.CTkLabel(
            inner3, textvariable=self._backfill_status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(side="left")

        # ── FAAB Market Data (NFBC AWB) ──────────────────────────────
        row4 = ctk.CTkFrame(f, fg_color=BG_PANEL, corner_radius=8)
        row4.pack(fill="x", pady=(0, 8))
        inner4 = ctk.CTkFrame(row4, fg_color="transparent")
        inner4.pack(fill="x", padx=14, pady=10)

        self._btn_faab_market = ctk.CTkButton(
            inner4, text="Refresh FAAB Market Data",
            width=220, font=FONT_BODY,
            fg_color="#00695c", hover_color="#004d40", text_color="white",
            command=self._run_faab_market_refresh,
        )
        self._btn_faab_market.pack(side="left", padx=(0, 12))

        self._faab_market_status_var = ctk.StringVar(value="")
        ctk.CTkLabel(
            inner4, textvariable=self._faab_market_status_var,
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(side="left", padx=(0, 12))

        ctk.CTkLabel(
            inner4, text="(NFBC AWB clearing prices from Fangraphs. Updates weekly.)",
            font=FONT_SMALL, text_color=FG_DIM, anchor="w",
        ).pack(side="left")

    def _get_year(self) -> str:
        """Get year from the advanced field, defaulting to the current season."""
        try:
            return self._year_var.get().strip() or str(current_year())
        except Exception:
            return str(current_year())

    # ── ROS import ────────────────────────────────────────────────────────────

    def _run_ros_import(self):
        uuid = self._uuid_var.get().strip()
        if not uuid:
            self._ros_status_var.set("Paste your fg_uuid cookie first (Step 1).")
            return
        self._btn_ros_import.configure(state="disabled")
        self._ros_status_var.set("Importing ROS...")
        self._append_log("Importing ROS projections from Fangraphs...\n")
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
                    self.after(0, lambda res=_r: self._on_fg_file_done(res))
                    _time.sleep(0.3)
                self.after(0, lambda: self._on_ros_complete(results))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self._append_log(f"ROS import error: {err}\n"))
                self.after(0, lambda: self._btn_ros_import.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_ros_complete(self, results):
        failed = [r for r in results if not r.success]
        if not failed:
            self._ros_status_var.set(f"All {len(results)} ROS files imported  ✓")
        else:
            self._ros_status_var.set(f"{len(failed)} file(s) failed.")
        self._btn_ros_import.configure(state="normal")
        try:
            from sgp_engine import invalidate_rate_baseline_cache
            invalidate_rate_baseline_cache()
        except Exception:
            pass

    # ── Backfill historical transactions ──────────────────────────────────────

    @staticmethod
    def _cbs_model_status() -> str:
        try:
            from bid_model import MODEL_PATH
            if MODEL_PATH.exists():
                import time as _t
                days = int((_t.time() - MODEL_PATH.stat().st_mtime) // 86400)
                return f"Bid model: trained ({days}d ago)"
            return "Bid model: not trained yet"
        except Exception:
            return ""

    def _run_faab_market_refresh(self):
        self._btn_faab_market.configure(state="disabled")
        self._faab_market_status_var.set("Scraping Fangraphs...")
        self._append_log("Refreshing FAAB market data (NFBC AWB)...\n")

        def worker():
            try:
                _ensure_me_path()
                from faab_scraper import refresh_faab_market
                n = refresh_faab_market(force=True)
                msg = f"{n} AWB records"
                self.after(0, lambda: self._faab_market_status_var.set(msg + "  \u2713"))
                self.after(0, lambda: self._append_log(f"FAAB market refresh complete: {msg}\n"))
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self._faab_market_status_var.set(f"Error: {err[:60]}"))
                self.after(0, lambda: self._append_log(f"FAAB market error: {err}\n"))
            finally:
                self.after(0, lambda: self._btn_faab_market.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    def _run_cbs_history_fetch_all(self):
        from bid_history import HISTORY_DIR

        all_years = [2021, 2022, 2023, 2024, 2025]
        missing = [y for y in all_years if not (HISTORY_DIR / f"transactions_{y}.json").exists()]

        cbs_user = self._cfg.get("username", "")
        cbs_pass = self._cfg.get("password", "")

        if missing and (not cbs_user or not cbs_pass):
            self._backfill_status_var.set("No CBS credentials.")
            return

        self._btn_cbs_backfill.configure(state="disabled")

        if not missing:
            self._set_log(
                "All transaction files (2021-2025) already on disk.\n"
                "Retraining bid model...\n"
            )
        else:
            self._backfill_status_var.set(f"Fetching {len(missing)} years...")
            self._set_log(f"Fetching CBS transaction history: {missing}\n\n")

        def worker():
            try:
                total_txns = 0

                if missing:
                    from scraper import login as cbs_login, fetch_transactions, parse_transactions
                    from bid_history import save_transactions

                    session = cbs_login(cbs_user, cbs_pass)
                    self.after(0, lambda: self._append_log("Logged in.\n\n"))

                    for year in missing:
                        self.after(0, lambda y=year: self._backfill_status_var.set(f"Fetching {y}..."))
                        self.after(0, lambda y=year: self._append_log(f"  {y}... "))

                        try:
                            html = fetch_transactions(session, year=year)
                            txns = parse_transactions(html)
                            if txns:
                                save_transactions(txns, year)
                                total_txns += len(txns)
                                self.after(0, lambda n=len(txns): self._append_log(f"{n} saved.\n"))
                            else:
                                self.after(0, lambda: self._append_log("none found.\n"))
                        except Exception as e:
                            self.after(0, lambda err=str(e): self._append_log(f"error: {err}\n"))

                    self.after(0, lambda: self._append_log(
                        f"\n{total_txns} total transactions across {len(missing)} years.\n"
                    ))

                # Retrain
                self.after(0, lambda: self._backfill_status_var.set("Retraining..."))
                self.after(0, lambda: self._append_log("Retraining bid model...\n"))
                self._retrain_bid_model_sync()
                self.after(0, lambda: self._backfill_status_var.set(self._cbs_model_status()))

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._append_log(f"Error: {err}\n"))
                self.after(0, lambda: self._backfill_status_var.set("Fetch failed."))
            finally:
                self.after(0, lambda: self._btn_cbs_backfill.configure(state="normal"))

        threading.Thread(target=worker, daemon=True).start()

    # ── Stats refresh ─────────────────────────────────────────────────────────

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
                    icon = "✓" if result.startswith("ok") else ("!" if "MISSING" in result else "✗")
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
