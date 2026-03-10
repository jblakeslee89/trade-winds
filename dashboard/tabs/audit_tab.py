"""
audit_tab.py -- Roster Audit tab (Phase 4).

Placeholder for Phase 1. Full implementation in Phase 4:
  - Trade Winds category strength/weakness profile
  - Full roster view with projected stat lines
  - IL tracking
Wires to move_evaluator/roster.py and team_profile.py backends.
"""

from __future__ import annotations

import customtkinter as ctk
from dashboard.theme import (
    BG_PANEL, BG_MAIN, BLUE, GOLD, FG_PRIMARY, FG_DIM,
    FONT_HEADER, FONT_BODY, FONT_SUBHEADER,
)


class AuditTab(ctk.CTkFrame):
    """Roster Audit — category standings and Trade Winds roster review."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, fg_color=BG_MAIN, corner_radius=0, **kwargs)
        self._build()

    def _build(self):
        header = ctk.CTkLabel(
            self,
            text="Roster Audit",
            font=FONT_HEADER,
            text_color=GOLD,
        )
        header.pack(anchor="w", padx=30, pady=(28, 4))

        subtitle = ctk.CTkLabel(
            self,
            text="Category standings profile and Trade Winds roster with projected stat lines.",
            font=FONT_BODY,
            text_color=FG_DIM,
        )
        subtitle.pack(anchor="w", padx=30, pady=(0, 24))

        card = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=12)
        card.pack(fill="both", expand=True, padx=30, pady=(0, 30))

        ctk.CTkLabel(
            card,
            text="🔍  Coming in Phase 4",
            font=FONT_SUBHEADER,
            text_color=FG_DIM,
        ).place(relx=0.5, rely=0.5, anchor="center")
