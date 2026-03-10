"""
draft_tab.py -- Draft Tool tab (Phase 5).

Placeholder for Phase 1. Full implementation in Phase 5:
  - Pre-draft player rankings sorted by blended unit value
  - Position and stat filters
  - Live bid recorder (team + amount per player)
  - Budget tracker (12-team units spent/remaining)
  - Export bid log for bid model training
Wires to move_evaluator/projections.py and sgp_engine.py backends.
"""

from __future__ import annotations

import customtkinter as ctk
from dashboard.theme import (
    BG_PANEL, BG_MAIN, BLUE, GOLD, FG_PRIMARY, FG_DIM,
    FONT_HEADER, FONT_BODY, FONT_SUBHEADER,
)


class DraftTab(ctk.CTkFrame):
    """Draft Tool — pre-draft rankings and live auction bid recorder."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        self._build()

    def _build(self):
        header = ctk.CTkLabel(
            self,
            text="Draft Tool",
            font=FONT_HEADER,
            text_color=GOLD,
        )
        header.pack(anchor="w", padx=30, pady=(28, 4))

        subtitle = ctk.CTkLabel(
            self,
            text="Pre-draft player rankings and live auction bid recorder. "
                 "Bid log trains the auction economy model for next year.",
            font=FONT_BODY,
            text_color=FG_DIM,
            wraplength=680,
            justify="left",
        )
        subtitle.pack(anchor="w", padx=30, pady=(0, 24))

        card = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=12)
        card.pack(fill="both", expand=True, padx=30, pady=(0, 30))

        ctk.CTkLabel(
            card,
            text="🏆  Coming in Phase 5",
            font=FONT_SUBHEADER,
            text_color=FG_DIM,
        ).place(relx=0.5, rely=0.5, anchor="center")
