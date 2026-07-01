"""
app.py -- Trade Winds Dashboard main application window.

Layout:
  ┌─────────────┬────────────────────────────────────────┐
  │  S I D E B  │                                        │
  │  A  R       │         Content Area                   │
  │  Logo       │         (active tab frame)             │
  │  ─────      │                                        │
  │  Nav items  │                                        │
  │             │                                        │
  └─────────────┴────────────────────────────────────────┘

Sidebar width: 210px (fixed).
Content area: expands to fill remaining space.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from PIL import Image, ImageDraw

# ---------------------------------------------------------------------------
# Path setup: make move_evaluator and ayrl_tool importable
# ---------------------------------------------------------------------------

_ROOT = Path(__file__).parent.parent   # Trade Winds/
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "move_evaluator") not in sys.path:
    sys.path.insert(0, str(_ROOT / "move_evaluator"))
if str(_ROOT / "ayrl_tool") not in sys.path:
    sys.path.insert(0, str(_ROOT / "ayrl_tool"))

# Dashboard-local imports
from dashboard.theme import (
    configure_theme,
    BG_MAIN, BG_PANEL, BG_SIDE, BG_HOVER, BLUE, GOLD, NAVY,
    FG_PRIMARY, FG_DIM, FG_DISABLED, WHITE,
    FONT_APP_TITLE, FONT_NAV, FONT_NAV_ACTIVE, FONT_BODY, FONT_SMALL,
    SIDEBAR_WIDTH, NAV_BTN_HEIGHT, LOGO_HEIGHT,
    WINDOW_W, WINDOW_H, WINDOW_MIN_W, WINDOW_MIN_H,
)
from dashboard.tabs.moves_tab    import MovesTab
from dashboard.tabs.ayrl_tab     import AyrlTab
from dashboard.tabs.audit_tab    import AuditTab
from dashboard.tabs.data_tab     import DataTab
from dashboard.tabs.forecast_tab import ForecastTab
from dashboard.tabs.strategy_tab import StrategyTab
from dashboard.tabs.roster_advisor_tab import RosterAdvisorTab
from dashboard.updater           import UpdateBanner, get_current_version


# ---------------------------------------------------------------------------
# Nav item definitions
# ---------------------------------------------------------------------------

_NAV_ITEMS = [
    ("move_evaluator", "⚾  Move Evaluator",    MovesTab),
    ("ayrl",           "📋  Moves & Money",     AyrlTab),
    ("audit",          "🔍  Roster Audit",      AuditTab),
    ("forecast",       "📈  Season Forecast",   ForecastTab),
    ("strategy",       "♟️  Strategy",           StrategyTab),
    ("cut_advisor",    "✂️  Cut Advisor",        RosterAdvisorTab),
    ("data",           "🔄  Data Refresh",      DataTab),
]

_DEFERRED_ITEMS = [
    ("claude",         "✦   Ask Claude",      None),   # Phase 7 — deferred
]


# ---------------------------------------------------------------------------
# Main application class
# ---------------------------------------------------------------------------

class TradeWindsApp(ctk.CTk):
    """Top-level application window for Trade Winds Dashboard."""

    def __init__(self):
        super().__init__()
        configure_theme()

        self.title("Trade Winds Dashboard")
        self.geometry(f"{WINDOW_W}x{WINDOW_H}")
        self.minsize(WINDOW_MIN_W, WINDOW_MIN_H)

        # macOS dock / title bar icon (best-effort)
        _set_app_icon(self)

        # Active tab key
        self._active_key: str = _NAV_ITEMS[0][0]

        # References to nav buttons keyed by nav key
        self._nav_btns: dict[str, ctk.CTkButton] = {}

        # References to instantiated tab frames (lazy)
        self._tab_frames: dict[str, ctk.CTkFrame] = {}

        self._build_layout()
        self._show_tab(self._active_key)

        # Check for updates from GitHub (non-blocking, 3s delay)
        self._update_banner.check_for_updates()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build_layout(self):
        """Create sidebar and content area."""
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Sidebar
        self._sidebar = ctk.CTkFrame(
            self,
            width=SIDEBAR_WIDTH,
            corner_radius=0,
            fg_color=BG_SIDE,
        )
        self._sidebar.grid(row=0, column=0, sticky="nsew")
        self._sidebar.grid_propagate(False)   # keep fixed width
        self._sidebar.grid_rowconfigure(99, weight=1)  # push footer down

        # Content area
        self._content = ctk.CTkFrame(
            self,
            corner_radius=0,
            fg_color=BG_MAIN,
        )
        self._content.grid(row=0, column=1, sticky="nsew")
        self._content.grid_rowconfigure(0, weight=1)
        self._content.grid_columnconfigure(0, weight=1)

        self._build_sidebar()

    def _build_sidebar(self):
        """Populate the sidebar: logo, team name, divider, nav buttons, footer."""
        sb = self._sidebar

        # ── Logo ──────────────────────────────────────────────────────
        logo_path = Path(__file__).parent / "assets" / "logo.jpg"
        if logo_path.exists():
            try:
                pil_img = Image.open(logo_path).convert("RGBA")
                # Maintain aspect ratio, fit within (SIDEBAR_WIDTH-20) × LOGO_HEIGHT
                max_w = SIDEBAR_WIDTH - 20
                max_h = LOGO_HEIGHT
                pil_img.thumbnail((max_w, max_h), Image.LANCZOS)
                pil_img = _round_corners(pil_img, radius=18)
                ctk_img = ctk.CTkImage(
                    light_image=pil_img,
                    dark_image=pil_img,
                    size=pil_img.size,
                )
                logo_label = ctk.CTkLabel(sb, image=ctk_img, text="")
                logo_label.grid(row=0, column=0, padx=10, pady=(18, 4), sticky="ew")
            except Exception:
                self._sidebar_text_logo(sb, row=0)
        else:
            self._sidebar_text_logo(sb, row=0)

        # ── Team name subtitle ─────────────────────────────────────────
        ctk.CTkLabel(
            sb,
            text="AYRL Dashboard",
            font=FONT_SMALL,
            text_color=FG_DIM,
        ).grid(row=1, column=0, padx=10, pady=(0, 14), sticky="ew")

        # ── Update banner (hidden until updates detected) ─────────────
        self._update_banner = UpdateBanner(sb)
        # Not packed/gridded yet; updater.check_for_updates() will show it
        # Reserve row 2 for it; it packs itself when updates are found

        # ── Thin divider ───────────────────────────────────────────────
        divider = ctk.CTkFrame(sb, height=1, fg_color=NAVY, corner_radius=0)
        divider.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 10))

        # ── Nav buttons ───────────────────────────────────────────────
        for i, (key, label, _tab_cls) in enumerate(_NAV_ITEMS):
            btn = ctk.CTkButton(
                sb,
                text=label,
                height=NAV_BTN_HEIGHT,
                corner_radius=8,
                anchor="w",
                font=FONT_NAV,
                fg_color="transparent",
                text_color=FG_DIM,
                hover_color=BG_HOVER,
                command=lambda k=key: self._show_tab(k),
            )
            btn.grid(row=4 + i, column=0, padx=10, pady=2, sticky="ew")
            self._nav_btns[key] = btn

        # ── Deferred nav buttons (greyed out) ─────────────────────────
        deferred_start = 4 + len(_NAV_ITEMS)
        for i, (key, label, _) in enumerate(_DEFERRED_ITEMS):
            btn = ctk.CTkButton(
                sb,
                text=label,
                height=NAV_BTN_HEIGHT,
                corner_radius=8,
                anchor="w",
                font=FONT_NAV,
                fg_color=BG_SIDE,
                text_color=FG_DISABLED,
                hover_color=BG_SIDE,
                state="disabled",
            )
            btn.grid(row=deferred_start + i, column=0, padx=10, pady=2, sticky="ew")

        # Spacer row pushes footer to bottom
        sb.grid_rowconfigure(99, weight=1)

        # ── Footer ────────────────────────────────────────────────────
        version = get_current_version()
        ctk.CTkLabel(
            sb,
            text=f"Trade Winds  ·  {version}",
            font=FONT_SMALL,
            text_color=FG_DISABLED,
        ).grid(row=100, column=0, padx=10, pady=(0, 14), sticky="ew")

    def _sidebar_text_logo(self, sb: ctk.CTkFrame, row: int):
        """Fallback: render team name as text when logo image is missing."""
        ctk.CTkLabel(
            sb,
            text="TRADE\nWINDS",
            font=FONT_APP_TITLE,
            text_color=GOLD,
            justify="center",
        ).grid(row=row, column=0, padx=10, pady=(24, 4), sticky="ew")

    # ------------------------------------------------------------------
    # Tab routing
    # ------------------------------------------------------------------

    def _show_tab(self, key: str):
        """Show the tab identified by key, hiding the current one."""
        # Deactivate old button style
        old_btn = self._nav_btns.get(self._active_key)
        if old_btn:
            old_btn.configure(
                fg_color="transparent",
                text_color=FG_DIM,
                font=FONT_NAV,
            )

        self._active_key = key

        # Activate new button style
        new_btn = self._nav_btns.get(key)
        if new_btn:
            new_btn.configure(
                fg_color=BG_HOVER,
                text_color=GOLD,
                font=FONT_NAV_ACTIVE,
            )

        # Hide all existing tab frames
        for frame in self._tab_frames.values():
            frame.grid_remove()

        # Lazily instantiate or retrieve tab frame
        if key not in self._tab_frames:
            tab_cls = self._tab_cls_for_key(key)
            if tab_cls is None:
                return
            frame = tab_cls(self._content)
            frame.grid(row=0, column=0, sticky="nsew")
            self._tab_frames[key] = frame
        else:
            self._tab_frames[key].grid()

    def _tab_cls_for_key(self, key: str):
        """Return the tab class for a given nav key."""
        for k, _label, cls in _NAV_ITEMS:
            if k == key:
                return cls
        return None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _round_corners(img: Image.Image, radius: int = 18) -> Image.Image:
    """Apply rounded corners to a PIL image with transparency."""
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([0, 0, w, h], radius=radius, fill=255)
    img.putalpha(mask)
    return img


def _set_app_icon(root: ctk.CTk):
    """Best-effort: set .icns or .png as the app/dock icon on macOS."""
    try:
        import platform
        if platform.system() != "Darwin":
            return
        icon_path = Path(__file__).parent / "assets" / "logo.jpg"
        if not icon_path.exists():
            return
        img = Image.open(icon_path)
        # Tkinter iconphoto works with PNG-like objects; save temp PNG
        import tempfile, os
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        img.save(tmp.name)
        tmp.close()
        from tkinter import PhotoImage
        photo = PhotoImage(file=tmp.name)
        root.iconphoto(True, photo)
        os.unlink(tmp.name)
    except Exception:
        pass   # icon is cosmetic — never crash on failure
