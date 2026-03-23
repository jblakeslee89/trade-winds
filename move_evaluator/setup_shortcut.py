#!/usr/bin/env python3
"""
setup_shortcut.py -- Creates an "AYRL Draft Tracker" app on the Desktop.

Double-clicking the app will:
  1. Auto-pull the latest code from GitHub (silent, skips if offline)
  2. Launch the draft tracker

Run once after cloning the repo:
    python3 setup_shortcut.py

Works on macOS only.
"""

import os
import shutil
import stat
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

MOVE_EVAL_DIR = Path(__file__).resolve().parent
REPO_DIR = MOVE_EVAL_DIR.parent
RESOURCES_DIR = MOVE_EVAL_DIR / "resources"
ICON_SRC = RESOURCES_DIR / "AppIcon.icns"

DESKTOP = Path.home() / "Desktop"
APP_NAME = "AYRL Draft Tracker.app"
APP_PATH = DESKTOP / APP_NAME

# ---------------------------------------------------------------------------
# Launcher script (bash)
# ---------------------------------------------------------------------------

LAUNCH_SCRIPT = f"""\
#!/bin/bash
#
# AYRL Draft Tracker launcher
# Auto-updates from GitHub, finds python3, and starts the draft app.
#

APP_DIR="{MOVE_EVAL_DIR}"
REPO_DIR="{REPO_DIR}"

# Locate python3
for PYTHON in \\
    "/opt/anaconda3/bin/python3" \\
    "/opt/homebrew/bin/python3" \\
    "/usr/local/bin/python3" \\
    "/usr/bin/python3"; do
    [ -f "$PYTHON" ] && break
done

if [ ! -f "$PYTHON" ]; then
    osascript -e 'display alert "Python not found" message "Could not locate python3. Please install Python 3 and try again." as critical buttons {{"OK"}} default button "OK"'
    exit 1
fi

cd "$APP_DIR" || {{
    osascript -e 'display alert "Project folder not found" message "Cannot find the move_evaluator folder. Has it been moved?" as critical buttons {{"OK"}} default button "OK"'
    exit 1
}}

# Auto-update from GitHub (silent; skips gracefully if offline)
cd "$REPO_DIR" && git pull --quiet 2>/dev/null
cd "$APP_DIR"

exec "$PYTHON" app_draft.py
"""

# ---------------------------------------------------------------------------
# Info.plist
# ---------------------------------------------------------------------------

INFO_PLIST = """\
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>AYRL Draft Tracker</string>
  <key>CFBundleDisplayName</key>
  <string>AYRL Draft Tracker</string>
  <key>CFBundleIdentifier</key>
  <string>com.tradewinds.draft</string>
  <key>CFBundleVersion</key>
  <string>1.0</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleExecutable</key>
  <string>launch</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
</dict>
</plist>
"""

# ---------------------------------------------------------------------------
# Build the .app bundle
# ---------------------------------------------------------------------------

def main():
    print("\n=== AYRL Draft Tracker: Desktop Shortcut Setup ===\n")

    if sys.platform != "darwin":
        print("This script only works on macOS.")
        sys.exit(1)

    # Remove old app if it exists
    if APP_PATH.exists():
        print(f"Removing existing {APP_NAME}...")
        shutil.rmtree(APP_PATH)

    # Create .app bundle structure
    macos_dir = APP_PATH / "Contents" / "MacOS"
    resources_dir = APP_PATH / "Contents" / "Resources"
    macos_dir.mkdir(parents=True)
    resources_dir.mkdir(parents=True)

    # Write Info.plist
    plist_path = APP_PATH / "Contents" / "Info.plist"
    plist_path.write_text(INFO_PLIST)
    print(f"  [OK] Info.plist")

    # Write launcher script
    launch_path = macos_dir / "launch"
    launch_path.write_text(LAUNCH_SCRIPT)
    launch_path.chmod(launch_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"  [OK] Launcher script")

    # Copy icon
    if ICON_SRC.exists():
        shutil.copy2(ICON_SRC, resources_dir / "AppIcon.icns")
        print(f"  [OK] App icon")
    else:
        print(f"  [--] No icon found (app will use default icon)")

    print(f"\n  Created: {APP_PATH}")
    print(f"\n  Double-click 'AYRL Draft Tracker' on your Desktop to launch.")
    print(f"  The app auto-updates from GitHub every time you open it.\n")


if __name__ == "__main__":
    main()
