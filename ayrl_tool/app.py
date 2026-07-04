"""
AYRL Moves & Money Generator - RETIRED standalone app.

The tool moved into the Trade Winds Dashboard (Moves & Money tab), which
runs the same shared engine (weekly.py) with a one-click weekly flow,
QA gate, pending queues, and the Monday auto-run schedule.

This stub exists so the old 'AYRL Tool.app' desktop launcher degrades
gracefully instead of crashing.

Usage:  python3 app.py  (shows a pointer message and exits)
"""

import tkinter as tk
from tkinter import messagebox


def main():
    root = tk.Tk()
    root.withdraw()
    messagebox.showinfo(
        "AYRL Tool",
        "The AYRL Tool moved into the Trade Winds Dashboard "
        "(Moves & Money tab).\n\n"
        "Open the Trade Winds Dashboard from the desktop icon instead.",
    )
    root.destroy()


if __name__ == "__main__":
    main()
