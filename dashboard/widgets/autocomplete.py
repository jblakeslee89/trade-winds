"""
autocomplete.py -- Typeahead autocomplete entry widget for player names.

Displays a dropdown list of matching player names as the user types.
Works with comma-separated entries (autocompletes the segment after the
last comma).

Usage:
    entry = AutocompleteEntry(parent, candidates=["Aaron Judge", ...])
    entry.pack(...)
    # Update candidates later:
    entry.set_candidates(new_list)
"""

from __future__ import annotations

import tkinter as tk
import customtkinter as ctk

from dashboard.theme import (
    BG_PANEL, BG_HOVER, BG_INPUT,
    FG_PRIMARY, FG_DIM,
    FONT_BODY, FONT_SMALL,
)


class AutocompleteEntry(ctk.CTkEntry):
    """CTkEntry with a typeahead dropdown for player name suggestions."""

    MAX_SUGGESTIONS = 8

    def __init__(
        self,
        parent,
        candidates: list[str] | None = None,
        multi: bool = False,
        **kwargs,
    ):
        """
        Args:
            parent: parent widget
            candidates: list of valid player names for matching
            multi: if True, supports comma-separated multi-player input;
                   autocomplete applies to the segment after the last comma
        """
        # Merge default styling
        kwargs.setdefault("font", FONT_BODY)
        kwargs.setdefault("fg_color", BG_INPUT)
        kwargs.setdefault("text_color", FG_PRIMARY)
        kwargs.setdefault("border_width", 0)
        kwargs.setdefault("corner_radius", 6)
        super().__init__(parent, **kwargs)

        self._candidates: list[str] = candidates or []
        self._candidates_lower: list[tuple[str, str]] = [
            (c.lower(), c) for c in self._candidates
        ]
        self._multi = multi
        self._popup: tk.Toplevel | None = None
        self._listbox: tk.Listbox | None = None
        self._selected_idx = 0
        self._suppress_filter = False

        # Bind events on the inner tkinter entry
        inner = self._entry if hasattr(self, "_entry") else self
        inner.bind("<KeyRelease>", self._on_key_release)
        inner.bind("<Down>", self._on_arrow_down)
        inner.bind("<Up>", self._on_arrow_up)
        inner.bind("<Escape>", self._on_escape)
        inner.bind("<FocusOut>", self._on_focus_out)
        # Tab to accept suggestion
        inner.bind("<Tab>", self._on_tab)

    def set_candidates(self, candidates: list[str]):
        """Update the candidate list (e.g. after projections load)."""
        self._candidates = candidates
        self._candidates_lower = [(c.lower(), c) for c in candidates]

    # ── Current segment helpers ─────────────────────────────────────────

    def _current_segment(self) -> tuple[str, int, int]:
        """
        Return (text_of_current_segment, start_index, end_index) within the
        full entry text. In single mode, this is just the whole text.
        In multi mode, it is the segment after the last comma.
        """
        full = self.get()
        if not self._multi:
            return full.strip(), 0, len(full)
        # Find the last comma before cursor
        cursor = self._entry.index(tk.INSERT) if hasattr(self, "_entry") else len(full)
        before_cursor = full[:cursor]
        last_comma = before_cursor.rfind(",")
        start = last_comma + 1
        # Find next comma after cursor (or end)
        next_comma = full.find(",", cursor)
        end = next_comma if next_comma != -1 else len(full)
        segment = full[start:end].strip()
        return segment, start, end

    def _replace_segment(self, replacement: str):
        """Replace the current segment with the chosen candidate."""
        full = self.get()
        segment, start, end = self._current_segment()
        # Preserve spacing
        prefix = full[:start]
        suffix = full[end:]
        # Add space after comma if multi
        if self._multi and prefix and not prefix.endswith(" "):
            prefix = prefix.rstrip() + " "
        new_text = prefix + replacement + suffix
        self._suppress_filter = True
        self.delete(0, tk.END)
        self.insert(0, new_text)
        # Place cursor after the replacement
        cursor_pos = len(prefix) + len(replacement)
        inner = self._entry if hasattr(self, "_entry") else self
        inner.icursor(cursor_pos)
        self._suppress_filter = False

    # ── Filtering ───────────────────────────────────────────────────────

    def _get_matches(self, query: str) -> list[str]:
        """Return candidates matching the query prefix (case-insensitive)."""
        if not query or len(query) < 2:
            return []
        q = query.lower()
        # Prefix match first, then substring match
        prefix_matches = []
        contains_matches = []
        for lower_name, original in self._candidates_lower:
            # Check last name prefix (e.g. "jud" matches "Aaron Judge")
            parts = lower_name.split()
            if any(p.startswith(q) for p in parts):
                prefix_matches.append(original)
            elif q in lower_name:
                contains_matches.append(original)
        return (prefix_matches + contains_matches)[:self.MAX_SUGGESTIONS]

    # ── Popup management ────────────────────────────────────────────────

    def _show_popup(self, matches: list[str]):
        """Show or update the suggestion popup."""
        if not matches:
            self._hide_popup()
            return

        if self._popup is None or not self._popup.winfo_exists():
            self._popup = tk.Toplevel(self.winfo_toplevel())
            self._popup.wm_overrideredirect(True)
            self._popup.wm_attributes("-topmost", True)
            self._listbox = tk.Listbox(
                self._popup,
                bg=BG_PANEL,
                fg=FG_PRIMARY,
                selectbackground=BG_HOVER,
                selectforeground="white",
                font=("SF Pro Text", 11),
                borderwidth=1,
                relief="solid",
                highlightthickness=0,
                activestyle="none",
                exportselection=False,
            )
            self._listbox.pack(fill="both", expand=True)
            self._listbox.bind("<ButtonRelease-1>", self._on_listbox_click)
            self._listbox.bind("<Double-1>", self._on_listbox_click)

        lb = self._listbox
        lb.delete(0, tk.END)
        for m in matches:
            lb.insert(tk.END, m)

        self._selected_idx = 0
        lb.selection_clear(0, tk.END)
        lb.selection_set(0)
        lb.see(0)

        # Position popup below the entry
        self.update_idletasks()
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height()
        w = self.winfo_width()
        h = min(len(matches), self.MAX_SUGGESTIONS) * 22 + 4
        self._popup.wm_geometry(f"{w}x{h}+{x}+{y}")
        self._popup.deiconify()

    def _hide_popup(self):
        if self._popup and self._popup.winfo_exists():
            self._popup.withdraw()

    def _accept_selection(self):
        """Accept the currently highlighted suggestion."""
        if self._listbox and self._listbox.curselection():
            idx = self._listbox.curselection()[0]
            chosen = self._listbox.get(idx)
            self._replace_segment(chosen)
        self._hide_popup()

    # ── Event handlers ──────────────────────────────────────────────────

    def _on_key_release(self, event):
        if self._suppress_filter:
            return
        # Ignore navigation keys
        if event.keysym in ("Up", "Down", "Left", "Right", "Escape",
                            "Return", "Tab", "Shift_L", "Shift_R",
                            "Control_L", "Control_R", "Alt_L", "Alt_R"):
            return

        segment, _, _ = self._current_segment()
        matches = self._get_matches(segment)
        self._show_popup(matches)

    def _on_arrow_down(self, event):
        if self._listbox and self._popup and self._popup.winfo_viewable():
            size = self._listbox.size()
            if size == 0:
                return "break"
            self._selected_idx = min(self._selected_idx + 1, size - 1)
            self._listbox.selection_clear(0, tk.END)
            self._listbox.selection_set(self._selected_idx)
            self._listbox.see(self._selected_idx)
            return "break"

    def _on_arrow_up(self, event):
        if self._listbox and self._popup and self._popup.winfo_viewable():
            self._selected_idx = max(self._selected_idx - 1, 0)
            self._listbox.selection_clear(0, tk.END)
            self._listbox.selection_set(self._selected_idx)
            self._listbox.see(self._selected_idx)
            return "break"

    def _on_tab(self, event):
        if self._popup and self._popup.winfo_viewable():
            self._accept_selection()
            return "break"

    def _on_escape(self, event):
        self._hide_popup()

    def _on_focus_out(self, event):
        # Small delay so listbox click registers before hiding
        self.after(150, self._hide_popup)

    def _on_listbox_click(self, event):
        self._accept_selection()
