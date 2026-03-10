"""
ayrl_tab.py -- Moves & Money tab (Phase 3).

Placeholder for Phase 1. Full implementation in Phase 3:
  - CBS Sports login + transaction scrape
  - Fee calculation per AYRL rules
  - Excel spreadsheet generation
Wires to ayrl_tool/ backend (scraper.py, fee_calculator.py, spreadsheet.py).
"""

from __future__ import annotations

import customtkinter as ctk
from dashboard.theme import (
    BG_PANEL, BG_MAIN, BLUE, GOLD, FG_PRIMARY, FG_DIM,
    FONT_HEADER, FONT_BODY, FONT_SUBHEADER,
)


class AyrlTab(ctk.CTkFrame):
    """Moves & Money — weekly CBS scrape and Excel spreadsheet generator."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        self._build()

    def _build(self):
        header = ctk.CTkLabel(
            self,
            text="Moves & Money",
            font=FONT_HEADER,
            text_color=GOLD,
        )
        header.pack(anchor="w", padx=30, pady=(28, 4))

        subtitle = ctk.CTkLabel(
            self,
            text="Scrape weekly CBS transactions and generate the AYRL fee spreadsheet for Ken.",
            font=FONT_BODY,
            text_color=FG_DIM,
        )
        subtitle.pack(anchor="w", padx=30, pady=(0, 24))

        card = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=12)
        card.pack(fill="both", expand=True, padx=30, pady=(0, 30))

        ctk.CTkLabel(
            card,
            text="📋  Coming in Phase 3",
            font=FONT_SUBHEADER,
            text_color=FG_DIM,
        ).place(relx=0.5, rely=0.5, anchor="center")
