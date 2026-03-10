"""
theme.py -- Trade Winds Dashboard color system and CustomTkinter configuration.

Color palette extracted from the Trade Winds logo:
  - Deep navy border/outline of the ship's wheel
  - Royal blue banner and spokes
  - Amber/gold center medallion
  - Red baseball stitching accents
  - White banner text
"""

import customtkinter as ctk

# ---------------------------------------------------------------------------
# Brand colors
# ---------------------------------------------------------------------------

NAVY      = "#1B2A5E"   # deep navy — wheel border
BLUE      = "#1E6FD9"   # royal blue — banner, primary accent
GOLD      = "#F5A623"   # amber gold — center medallion, active/highlight
RED       = "#CC2936"   # red — baseball stitching, warnings, negative values
WHITE     = "#FFFFFF"   # white — banner text

# ---------------------------------------------------------------------------
# Surface colors (dark theme)
# ---------------------------------------------------------------------------

BG_MAIN   = "#0E1421"   # very dark navy — main content background
BG_PANEL  = "#1A2540"   # navy panel — cards, inner frames
BG_SIDE   = "#111D38"   # darkest navy — sidebar background
BG_HOVER  = "#1E3060"   # sidebar item hover
BG_INPUT  = "#1F3055"   # input field background

FG_PRIMARY  = "#E8EDF5"   # near-white — primary text
FG_DIM      = "#8899BB"   # muted blue-grey — secondary text / labels
FG_DISABLED = "#4A5878"   # dimmer — disabled items

# ---------------------------------------------------------------------------
# Semantic aliases
# ---------------------------------------------------------------------------

POSITIVE = "#3DD68C"    # green — positive delta / value
NEGATIVE = RED          # red — negative delta / warning
NEUTRAL  = FG_DIM       # grey — neutral / unchanged

# ---------------------------------------------------------------------------
# Typography
# ---------------------------------------------------------------------------

FONT_APP_TITLE  = ("SF Pro Display", 15, "bold")
FONT_NAV        = ("SF Pro Text",    13, "normal")
FONT_NAV_ACTIVE = ("SF Pro Text",    13, "bold")
FONT_HEADER     = ("SF Pro Display", 17, "bold")
FONT_SUBHEADER  = ("SF Pro Text",    13, "bold")
FONT_BODY       = ("SF Pro Text",    12, "normal")
FONT_SMALL      = ("SF Pro Text",    11, "normal")
FONT_MONO       = ("SF Mono",        11, "normal")

# Fallback fonts if SF Pro unavailable (e.g. non-Mac or missing font)
_FALLBACK_FONTS = {
    FONT_APP_TITLE:  ("Helvetica Neue", 15, "bold"),
    FONT_NAV:        ("Helvetica Neue", 13, "normal"),
    FONT_NAV_ACTIVE: ("Helvetica Neue", 13, "bold"),
    FONT_HEADER:     ("Helvetica Neue", 17, "bold"),
    FONT_SUBHEADER:  ("Helvetica Neue", 13, "bold"),
    FONT_BODY:       ("Helvetica Neue", 12, "normal"),
    FONT_SMALL:      ("Helvetica Neue", 11, "normal"),
    FONT_MONO:       ("Courier New",    11, "normal"),
}


def _resolve_font(spec: tuple) -> tuple:
    """Return spec as-is on macOS; fall back to Helvetica elsewhere."""
    import platform
    if platform.system() == "Darwin":
        return spec
    return _FALLBACK_FONTS.get(spec, spec)


# ---------------------------------------------------------------------------
# Sidebar geometry
# ---------------------------------------------------------------------------

SIDEBAR_WIDTH  = 210   # px
NAV_BTN_HEIGHT = 42    # px per nav button
NAV_BTN_PAD_X  = 12    # horizontal padding inside nav button
LOGO_HEIGHT    = 130   # px for logo display in sidebar

# ---------------------------------------------------------------------------
# Window defaults
# ---------------------------------------------------------------------------

WINDOW_W = 1100
WINDOW_H = 740
WINDOW_MIN_W = 860
WINDOW_MIN_H = 600


# ---------------------------------------------------------------------------
# Configure CustomTkinter appearance
# ---------------------------------------------------------------------------

def configure_theme() -> None:
    """Apply Trade Winds dark theme to CustomTkinter globals."""
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")  # base theme; overridden by explicit colors
