"""
updater.py -- Git-based auto-update checker for Trade Winds Dashboard.

On app launch, checks if the remote (origin/main) has newer commits.
If so, shows a banner offering one-click update (git pull + restart).
All git operations run in background threads to avoid blocking the UI.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import customtkinter as ctk

from dashboard.theme import (
    BG_PANEL, BG_HOVER, BLUE, GOLD, RED,
    FG_PRIMARY, FG_DIM,
    FONT_SMALL, FONT_BODY,
)

# Repository root (two levels up from this file: dashboard/updater.py -> Trade Winds/)
REPO_ROOT = Path(__file__).parent.parent

# How many seconds after app launch to check for updates
_CHECK_DELAY_MS = 3000


def _run_git(*args: str, timeout: int = 15) -> tuple[int, str]:
    """Run a git command in the repo root. Returns (returncode, stdout+stderr)."""
    try:
        result = subprocess.run(
            ["git"] + list(args),
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return result.returncode, (result.stdout + result.stderr).strip()
    except FileNotFoundError:
        return -1, "git not found"
    except subprocess.TimeoutExpired:
        return -1, "git command timed out"
    except Exception as e:
        return -1, str(e)


def _has_remote() -> bool:
    """Check if a remote named 'origin' is configured."""
    code, out = _run_git("remote")
    return code == 0 and "origin" in out.split()


def _fetch_and_check() -> tuple[bool, str]:
    """
    Fetch from origin and check if local is behind.
    Returns (updates_available: bool, description: str).
    """
    if not _has_remote():
        return False, "No remote configured"

    # Fetch latest from origin (quiet, no merge)
    code, _ = _run_git("fetch", "origin", "--quiet")
    if code != 0:
        return False, "Could not reach remote"

    # Compare local HEAD vs origin/main
    code, local_hash = _run_git("rev-parse", "HEAD")
    if code != 0:
        return False, "Could not read local HEAD"

    code, remote_hash = _run_git("rev-parse", "origin/main")
    if code != 0:
        # Try origin/master as fallback
        code, remote_hash = _run_git("rev-parse", "origin/master")
        if code != 0:
            return False, "Could not read remote HEAD"

    if local_hash.strip() == remote_hash.strip():
        return False, "Up to date"

    # Check if local is behind (remote has commits we don't have)
    code, count = _run_git(
        "rev-list", "--count", f"HEAD..origin/main"
    )
    if code != 0:
        # Try master
        code, count = _run_git(
            "rev-list", "--count", f"HEAD..origin/master"
        )

    if code == 0 and count.strip().isdigit() and int(count.strip()) > 0:
        n = int(count.strip())
        s = "s" if n > 1 else ""
        return True, f"{n} update{s} available"

    return False, "Up to date"


def _pull_updates() -> tuple[bool, str]:
    """
    Pull latest changes from origin. Returns (success, message).
    Uses --ff-only to avoid merge conflicts.
    """
    # Stash local changes so the pull can fast-forward. Only stash when the
    # tree is actually dirty: a no-op stash creates no entry, and popping
    # afterward would pop an unrelated older stash.
    code, status = _run_git("status", "--porcelain")
    stashed = False
    if code == 0 and status.strip():
        code, _ = _run_git("stash", "push", "--quiet", "-m", "trade-winds-updater")
        stashed = code == 0

    code, out = _run_git("pull", "--ff-only", "origin", "main", timeout=30)
    if code != 0:
        # Try master
        code, out = _run_git("pull", "--ff-only", "origin", "master", timeout=30)

    pulled = code == 0

    if stashed:
        pop_code, pop_out = _run_git("stash", "pop", "--quiet")
        if pop_code != 0:
            # Local changes are still safe in the stash; do not lose them silently.
            if pulled:
                return True, (
                    "Updated, but local changes could not be reapplied; "
                    "they are saved in git stash"
                )
            return False, f"Update failed and local changes are in git stash: {out}"

    if pulled:
        return True, "Updated successfully"
    return False, f"Update failed: {out}"


def _restart_app():
    """Restart the current Python process."""
    python = sys.executable
    os.execv(python, [python] + sys.argv)


class UpdateBanner(ctk.CTkFrame):
    """
    A slim banner that appears at the top of the sidebar when updates
    are available. Shows message + "Update Now" button.
    """

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=GOLD, corner_radius=6, height=0, **kwargs)
        self._visible = False

        self._label = ctk.CTkLabel(
            self,
            text="",
            font=FONT_SMALL,
            text_color="#1B2A5E",
            anchor="w",
        )
        self._label.pack(side="left", padx=(8, 4), pady=4)

        self._btn = ctk.CTkButton(
            self,
            text="Update",
            font=("SF Pro Text", 10, "bold"),
            width=60, height=22,
            fg_color="#1B2A5E",
            hover_color=BLUE,
            text_color="white",
            corner_radius=4,
            command=self._do_update,
        )
        self._btn.pack(side="right", padx=(4, 8), pady=4)

    def check_for_updates(self):
        """Run the update check in a background thread. Call after app launch."""
        def worker():
            available, msg = _fetch_and_check()
            if available:
                self.after(0, lambda: self._show(msg))

        # Delay the check so the app finishes loading first
        self.after(_CHECK_DELAY_MS, lambda: threading.Thread(
            target=worker, daemon=True,
        ).start())

    def _show(self, message: str):
        self._label.configure(text=f"  {message}")
        self.pack(fill="x", padx=6, pady=(4, 2))
        self._visible = True

    def _hide(self):
        self.pack_forget()
        self._visible = False

    def _do_update(self):
        self._btn.configure(state="disabled", text="...")
        self._label.configure(text="  Updating...")

        def worker():
            success, msg = _pull_updates()
            if success:
                self.after(0, lambda: self._on_update_success(msg))
            else:
                self.after(0, lambda: self._on_update_fail(msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_update_success(self, msg: str):
        self._label.configure(text="  Restarting...")
        self.after(500, _restart_app)

    def _on_update_fail(self, msg: str):
        self._label.configure(text=f"  {msg}")
        self.configure(fg_color=RED)
        self._btn.configure(state="normal", text="Retry")


def get_current_version() -> str:
    """Return a short version string from the latest git commit."""
    code, out = _run_git("log", "-1", "--format=%h %cd", "--date=short")
    if code == 0 and out:
        return out.strip()
    return "dev"
