# Trade Winds Dashboard: Setup Instructions

Hey Ken, here's how to get the dashboard running on your Mac. Should take about 10 minutes. Call me if you get stuck on any step.

---

## One-time setup (do this before Saturday)

### Step 1: Install Python

1. Open **Terminal** (press Cmd+Space, type "Terminal", hit Enter).
2. Type this and press Enter:
   ```
   python3 --version
   ```
3. If you see "Python 3.11" or higher, skip to Step 2.
4. If you see "command not found" or a version below 3.11, go to https://www.python.org/downloads/ and download the latest macOS installer. Run it, click through the prompts.

### Step 2: Install the required packages

In Terminal, paste this entire line and press Enter:

```
pip3 install pandas numpy scikit-learn openpyxl requests customtkinter Pillow
```

Wait for it to finish. You'll see a bunch of text scrolling. When it stops and you see the `$` prompt again, you're good.

### Step 3: Download the project

In Terminal, paste this and press Enter:

```
git clone https://github.com/jblakeslee89/trade-winds.git ~/TradeWinds
```

(John will give you the exact URL.)

If your Mac asks to install "developer tools" or "command line tools," click Install and wait for that to finish first, then try the git clone command again.

### Step 4: Test it

```
cd ~/TradeWinds
python3 dashboard/main.py
```

Wait about 5 seconds. The Trade Winds Dashboard should open with a sidebar on the left. Click "Draft Tool" in the sidebar. When you see player names in the Best Available table, it's working. Close the app (Cmd+Q).

---

## On draft morning

### Pull the latest version

Open Terminal and run:

```
cd ~/TradeWinds
git pull
```

This grabs any last-minute updates John pushed (fresh projections, bug fixes). Takes 2 seconds.

### Launch the app

```
cd ~/TradeWinds
python3 dashboard/main.py
```

Or if you set up the shortcut (see below), just double-click it.

### Before we start drafting

1. Click **Draft Tool** in the left sidebar.
2. Click **Refresh Projections** in the top bar. This pulls the latest IL status and closer roles (needs WiFi).
3. Optional: click **Export Cheat Sheet** to print a backup copy.

---

## Creating a desktop shortcut (recommended)

So you never have to open Terminal again after setup:

1. Open **TextEdit**.
2. Go to Format > Make Plain Text.
3. Paste this:
   ```
   #!/bin/bash
   cd ~/TradeWinds
   git pull --quiet 2>/dev/null
   python3 dashboard/main.py
   ```
4. Save it to your Desktop as `TradeWinds.command`
5. Open Terminal and run:
   ```
   chmod +x ~/Desktop/TradeWinds.command
   ```
6. Now you can double-click `TradeWinds.command` on your Desktop to launch the app. It automatically grabs John's latest updates before opening.

---

## Quick reference

| What you want to do | What to type in Terminal |
|----------------------|------------------------|
| Launch the app | `cd ~/TradeWinds && python3 dashboard/main.py` |
| Get John's latest updates | `cd ~/TradeWinds && git pull` |
| Check Python version | `python3 --version` |

---

## Troubleshooting

**"command not found: git"**
Your Mac needs developer tools. Run `xcode-select --install` in Terminal, click Install, wait, then try again.

**"command not found: python3"**
Python isn't installed. Go to https://www.python.org/downloads/ and install it.

**"No module named pandas" (or numpy, sklearn, customtkinter, etc.)**
Run the pip install command from Step 2 again.

**App opens but no players show up in Draft Tool**
The projection files might be missing. Text John.

**App won't open at all**
Copy the error message and text it to John.
