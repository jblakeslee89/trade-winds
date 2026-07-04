"""Ensure ayrl_tool modules import from anywhere pytest is launched."""

import sys
from pathlib import Path

AYRL_DIR = Path(__file__).resolve().parent.parent
if str(AYRL_DIR) not in sys.path:
    sys.path.insert(0, str(AYRL_DIR))
