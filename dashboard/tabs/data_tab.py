"""
data_tab.py -- Data Refresh tab (Phase 6).

Placeholder for Phase 1. Full implementation in Phase 6:
  - Fangraphs projection CSV imports (full-season + RoS)
  - CBS roster scrape + team profile rebuild
  - Injury / PA confidence model retraining
  - Bid model retraining
Wires to move_evaluator/data_fetcher.py, fangraphs_importer.py,
roster.py, team_profile.py, bid_model.py backends.
"""

from __future__ import annotations

import customtkinter as ctk
from dashboard.theme import (
    BG_PANEL, BG_MAIN, BLUE, GOLD, FG_PRIMARY, FG_DIM,
    FONT_HEADER, FONT_BODY, FONT_SUBHEADER,
)


class DataTab(ctk.CTkFrame):
    """Data Refresh — projection imports, roster scrape, model retraining."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        self._build()

    def _build(self):
        header = ctk.CTkLabel(
            self,
            text="Data Refresh",
            font=FONT_HEADER,
            text_color=GOLD,
        )
        header.pack(anchor="w", padx=30, pady=(28, 4))

        subtitle = ctk.CTkLabel(
            self,
            text="Import Fangraphs projections, refresh CBS rosters, and retrain models.",
            font=FONT_BODY,
            text_color=FG_DIM,
        )
        subtitle.pack(anchor="w", padx=30, pady=(0, 24))

        card = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=12)
        card.pack(fill="both", expand=True, padx=30, pady=(0, 30))

        ctk.CTkLabel(
            card,
            text="🔄  Coming in Phase 6",
            font=FONT_SUBHEADER,
            text_color=FG_DIM,
        ).place(relx=0.5, rely=0.5, anchor="center")
