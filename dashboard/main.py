"""
main.py -- Trade Winds Dashboard entry point.

Run with:
    python3 dashboard/main.py
or from the project root:
    python3 -m dashboard.main
"""

import sys
from pathlib import Path

# Ensure the project root is on sys.path so all packages resolve correctly.
_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from dashboard.app import TradeWindsApp


def main():
    app = TradeWindsApp()
    app.mainloop()


if __name__ == "__main__":
    main()
