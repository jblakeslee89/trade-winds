#!/bin/bash
# ============================================================================
# Trade Winds Dashboard - First-Time Setup
#
# Ken: run this script once to get everything installed.
#   1. Open Terminal (Cmd+Space, type "Terminal", press Enter)
#   2. Paste this command and press Enter:
#
#      curl -sSL https://raw.githubusercontent.com/YOUR_USERNAME/trade-winds/main/setup.sh | bash
#
#   Or if you already cloned the repo:
#      cd ~/trade-winds && bash setup.sh
#
# After setup, double-click the "Trade Winds Dashboard" shortcut on your
# Desktop to launch the app.
# ============================================================================

set -e

REPO_URL="${TRADE_WINDS_REPO_URL:-https://github.com/jblakeslee89/trade-winds.git}"
INSTALL_DIR="$HOME/trade-winds"

echo ""
echo "  ⚾  Trade Winds Dashboard - Setup"
echo "  ─────────────────────────────────"
echo ""

# ── Step 1: Check for Python 3 ──────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
    echo "  ❌  Python 3 not found."
    echo "     Install it from https://www.python.org/downloads/"
    echo "     or run: brew install python3"
    exit 1
fi

PYVER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
echo "  ✓  Python $PYVER found"

# ── Step 2: Check for git ───────────────────────────────────────────────────
if ! command -v git &>/dev/null; then
    echo "  ❌  Git not found."
    echo "     macOS should prompt to install Xcode Command Line Tools."
    echo "     Or run: xcode-select --install"
    exit 1
fi
echo "  ✓  Git found"

# ── Step 3: Clone or update the repo ────────────────────────────────────────
if [ -d "$INSTALL_DIR/.git" ]; then
    echo "  ✓  Repository already exists at $INSTALL_DIR"
    cd "$INSTALL_DIR"
    git pull --ff-only origin main 2>/dev/null || true
else
    if [ -z "$REPO_URL" ]; then
        echo ""
        echo "  Enter the repository URL (ask John for this):"
        read -r REPO_URL
    fi
    echo "  Cloning repository..."
    git clone "$REPO_URL" "$INSTALL_DIR"
    cd "$INSTALL_DIR"
fi

echo "  ✓  Repository ready at $INSTALL_DIR"

# ── Step 4: Install Python dependencies ─────────────────────────────────────
echo "  Installing Python packages..."
pip3 install --quiet -r requirements.txt 2>/dev/null || \
    pip3 install --quiet --user -r requirements.txt
echo "  ✓  Dependencies installed"

# ── Step 5: Create Desktop shortcut ─────────────────────────────────────────
SHORTCUT="$HOME/Desktop/Trade Winds Dashboard.command"
cat > "$SHORTCUT" << 'LAUNCHER'
#!/bin/bash
cd "$HOME/trade-winds"

# --- Auto-update (like updating an app on your phone) ---
echo "Checking for updates..."
PULL_OUTPUT=$(git pull --ff-only origin main 2>&1) || true

if echo "$PULL_OUTPUT" | grep -q "Already up to date"; then
    echo "Up to date."
elif echo "$PULL_OUTPUT" | grep -q "files changed\|insertions\|deletions"; then
    echo "Updated! Installing any new dependencies..."
    pip3 install --quiet -r requirements.txt 2>/dev/null || \
        pip3 install --quiet --user -r requirements.txt 2>/dev/null || true
    echo "Ready."
else
    echo "Offline or no remote configured. Running local version."
fi

python3 -m dashboard.main
LAUNCHER
chmod +x "$SHORTCUT"
echo "  ✓  Dashboard shortcut created"

# Draft Tracker shortcut
DRAFT_SHORTCUT="$HOME/Desktop/AYRL Draft Tracker.command"
cat > "$DRAFT_SHORTCUT" << 'LAUNCHER2'
#!/bin/bash
cd "$HOME/trade-winds"

# --- Auto-update ---
echo "Checking for updates..."
PULL_OUTPUT=$(git pull --ff-only origin main 2>&1) || true

if echo "$PULL_OUTPUT" | grep -q "Already up to date"; then
    echo "Up to date."
elif echo "$PULL_OUTPUT" | grep -q "files changed\|insertions\|deletions"; then
    echo "Updated! Installing any new dependencies..."
    pip3 install --quiet -r requirements.txt 2>/dev/null || \
        pip3 install --quiet --user -r requirements.txt 2>/dev/null || true
    echo "Ready."
else
    echo "Offline or no remote configured. Running local version."
fi

cd move_evaluator
python3 app_draft.py
LAUNCHER2
chmod +x "$DRAFT_SHORTCUT"
echo "  ✓  Draft Tracker shortcut created"

# ── Step 6: Set up CBS credentials (if not already configured) ──────────────
CONFIG="$HOME/.ayrl_tool_config.json"
if [ ! -f "$CONFIG" ]; then
    echo ""
    echo "  ── CBS Sports Login (for live roster/transaction data) ──"
    echo "  Your credentials are stored locally and never shared."
    echo ""
    echo "  Enter your CBS Sports username (email):"
    read -r CBS_USER
    echo "  Enter your CBS Sports password:"
    read -rs CBS_PASS
    echo ""

    cat > "$CONFIG" << CREDENTIALS
{
    "username": "$CBS_USER",
    "password": "$CBS_PASS",
    "team_balances": {}
}
CREDENTIALS
    chmod 600 "$CONFIG"
    echo "  ✓  CBS credentials saved to $CONFIG"
else
    echo "  ✓  CBS credentials already configured"
fi

# ── Done ────────────────────────────────────────────────────────────────────
echo ""
echo "  ═══════════════════════════════════════"
echo "  ✅  Setup complete!"
echo ""
echo "  Two shortcuts on your Desktop:"
echo "    1. Trade Winds Dashboard  (main app)"
echo "    2. AYRL Draft Tracker     (draft day)"
echo ""
echo "  Or run manually:"
echo "    cd ~/trade-winds && python3 -m dashboard.main"
echo "    cd ~/trade-winds/move_evaluator && python3 app_draft.py"
echo "  ═══════════════════════════════════════"
echo ""
