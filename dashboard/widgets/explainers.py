"""
explainers.py -- shared widgets that make tabs self-explanatory.

Two pieces, used together on every tab that shows coded colors or model
numbers:

  Legend      a compact row of color chips + labels ("what does red mean"),
              placed directly under the table it explains.
  InfoButton  a small circled-i button that opens a scrollable plain-English
              explainer ("how these numbers work") for the tab.

Keep legend labels to 2-4 words and explainer bodies to short bullet lines;
the goal is a key, not documentation.
"""

from __future__ import annotations

import customtkinter as ctk

from dashboard.theme import (
    BG_MAIN, BG_PANEL, BG_HOVER, NAVY, GOLD,
    FG_PRIMARY, FG_DIM,
    FONT_BODY, FONT_SMALL, FONT_SUBHEADER,
)


class Legend(ctk.CTkFrame):
    """A horizontal color key: Legend(parent, [(color, "label"), ...]).

    Renders as:  ● On IL   ● Below replacement   ● Both
    Pass None as the color for a plain text note appended at the end.
    """

    def __init__(self, parent, items: list[tuple[str | None, str]], **kwargs):
        super().__init__(parent, fg_color="transparent", **kwargs)
        for color, label in items:
            cell = ctk.CTkFrame(self, fg_color="transparent")
            cell.pack(side="left", padx=(0, 14))
            if color:
                ctk.CTkLabel(cell, text="●", font=FONT_SMALL,
                             text_color=color).pack(side="left", padx=(0, 4))
            ctk.CTkLabel(cell, text=label, font=FONT_SMALL,
                         text_color=FG_DIM).pack(side="left")


class InfoButton(ctk.CTkButton):
    """A small "i" button that pops a scrollable explainer window.

    InfoButton(parent, title="Move Evaluator", body="• line\n• line")
    Body text is plain; use "• " bullets and blank lines between sections.
    Reuses one window per button; closing it is safe.
    """

    def __init__(self, parent, title: str, body: str, **kwargs):
        super().__init__(
            parent, text="ⓘ key", width=52, height=24,
            font=FONT_SMALL, fg_color="transparent", hover_color=BG_HOVER,
            text_color=FG_DIM, border_width=1, border_color=BG_HOVER,
            corner_radius=12, command=self._open, **kwargs,
        )
        self._title = title
        self._body = body
        self._win: ctk.CTkToplevel | None = None

    def _open(self):
        if self._win is not None and self._win.winfo_exists():
            self._win.lift()
            self._win.focus_force()
            return
        win = ctk.CTkToplevel(self)
        win.title(f"{self._title} — how these numbers work")
        win.geometry("620x520")
        win.configure(fg_color=BG_MAIN)
        self._win = win

        ctk.CTkLabel(
            win, text=f"{self._title}: how these numbers work",
            font=FONT_SUBHEADER, text_color=GOLD, anchor="w",
        ).pack(fill="x", padx=18, pady=(14, 6))

        box = ctk.CTkTextbox(
            win, font=FONT_BODY, fg_color=BG_PANEL, text_color=FG_PRIMARY,
            border_width=0, corner_radius=8, wrap="word",
        )
        box.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        box.insert("0.0", self._body.strip() + "\n")
        box.configure(state="disabled")

        ctk.CTkButton(
            win, text="Close", width=80, font=FONT_BODY,
            fg_color=NAVY, hover_color=BG_HOVER, text_color=FG_PRIMARY,
            command=win.destroy,
        ).pack(pady=(0, 14))
