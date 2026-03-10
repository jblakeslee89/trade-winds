"""
moves_tab.py -- Move Evaluator tab (Phase 2).

Placeholder for Phase 1. Full implementation in Phase 2:
  - Pickup / Drop evaluation
  - Trade evaluation
Wires to move_evaluator/evaluator.py backend.
"""

from __future__ import annotations

import customtkinter as ctk
from dashboard.theme import (
    BG_PANEL, BG_MAIN, BLUE, GOLD, FG_PRIMARY, FG_DIM,
    FONT_HEADER, FONT_BODY, FONT_SUBHEADER,
)


class MovesTab(ctk.CTkFrame):
    """Move Evaluator — pickup, drop, and trade analysis."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        self._build()

    def _build(self):
        # Header
        header = ctk.CTkLabel(
            self,
            text="Move Evaluator",
            font=FONT_HEADER,
            text_color=GOLD,
        )
        header.pack(anchor="w", padx=30, pady=(28, 4))

        subtitle = ctk.CTkLabel(
            self,
            text="Evaluate pickups, drops, and trades using SGP-calibrated unit values.",
            font=FONT_BODY,
            text_color=FG_DIM,
        )
        subtitle.pack(anchor="w", padx=30, pady=(0, 24))

        # Coming soon placeholder
        card = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=12)
        card.pack(fill="both", expand=True, padx=30, pady=(0, 30))

        ctk.CTkLabel(
            card,
            text="⚾  Coming in Phase 2",
            font=FONT_SUBHEADER,
            text_color=FG_DIM,
        ).place(relx=0.5, rely=0.5, anchor="center")
