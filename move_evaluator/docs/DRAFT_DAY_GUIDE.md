# AYRL Draft Tracker: How to Use

A quick-reference guide for the Trade Winds draft tool. Covers every button, column, and tab so you can run it confidently on draft day.

---

## 1. Quick Start

Double-click the **Trade Winds Dashboard** icon on your desktop (or the **AYRL Draft Tracker** shortcut if you set one up). The app loads projections in the background (takes a few seconds). Navigate to the **Draft Tool** tab in the left sidebar. When the status bar says "Ready," you're set.

If you have a GitHub connection, the app automatically pulls the latest updates on launch. No manual steps needed.

If launching from the command line instead:

```bash
cd "Trade Winds"
python3 dashboard/main.py
```

The app auto-saves every pick to a JSON file (`data/draft_log/draft_2026.json`). If the app crashes or you close it, reopen it and your picks will reload automatically.

---

## 2. The Three Tabs

The Draft Tool lives inside the Trade Winds Dashboard. The dashboard sidebar has six tabs; the Draft Tool is one of them. Within the Draft Tool tab:

| Section | Purpose |
|---------|---------|
| **Best Available** (main area) | The ranked player list with all columns, position filters, search, and sort controls. |
| **Bid Recorder** (bottom left) | Draft input form: select a player, enter the winning team and price, click Draft. |
| **Budget Tracker** (bottom center) | 13-team grid showing each team's spent/remaining dollars and pick count. |
| **Draft Log** (right panel) | Running list of all picks with pick number, player, team, bid, unit value, and +/- diff. |

The **Standings Forecast** tab is a separate tab in the dashboard sidebar. It shows projected roto standings for all 12 teams based on who has drafted whom so far.

---

## 3. Reading the Best Available Table

Each row in the Best Available list represents one undrafted player. Here is what the columns mean:

| Column | What It Shows |
|--------|---------------|
| **Player** | Name, preceded by a consensus grade in brackets (e.g., `[A] Juan Soto`, `[C+] Corbin Carroll`). |
| **Role** | Special status flags. `IL` = currently on the injured list. `CL` = team's closer. `CL2` = first in line if the closer loses the job. `CL3` = second in line. `SLP` = closer sleeper. `ILS` = IL stash closer. An asterisk (`CL*`) means a committee situation. Multiple flags can appear together (e.g., `IL CL`). |
| **Pos** | Fielding position (C, 1B, 2B, SS, 3B, OF, DH, SP, RP). |
| **Team** | MLB team abbreviation. |
| **$Val** | What the player is worth to your team in auction dollars. This is the fair-value price in a perfectly rational auction, based on SGP, scarcity, and the volatility discount. Calibrated to AYRL's specific category tightness and eligible-team universe. |
| **Mkt $** | What the player would cost in a generic 12-team roto league using consensus SGP denominators (not AYRL-specific). Useful as a comparison point: if $Val is higher than Mkt $, AYRL's category weights or scarcity make this player more valuable here than elsewhere. If lower, the player's value is being discounted by AYRL-specific volatility or position depth. |
| **$Fcst** | What the player is likely to cost at the AYRL auction, calibrated from past AYRL draft prices. This adjusts in real time for inflation as the draft progresses. |
| **Stat columns** | The five projected roto stats for that player. For hitters: HR, R, RBI, SB, AVG. For pitchers: W, K, SV, ERA, WHIP. Column headers update automatically based on what you're viewing. |
| **SGP** | Total Standings Gain Points across all 10 categories. Higher is better. |

### Sorting

Click any column header to sort by that column. Click again to reverse the sort direction. An arrow (up or down) appears next to the active sort column.

### Filtering

Use the filter bar above the table:

- **Search**: Type part of a player's name to narrow the list.
- **Position**: Filter to a single position (C, 1B, SP, CL, etc.).
- **Show**: Toggle between All, Hitters, and Pitchers.

### Color coding

- White text = hitters.
- Light blue text = pitchers.
- Red text = players currently on the injured list.

---

## 4. How to Draft a Player

1. Find the player in the Best Available list. You can scroll, search by name, or filter by position.
2. **Double-click** the player's row. This fills the Player field in the draft input form at the bottom.
3. Select the **Team** that won the bidding from the dropdown.
4. Type the winning **price** in the $ field.
5. Click **Draft** (or press Return).

The player disappears from Best Available, the team's budget updates, and the pick appears in the Draft Log on the right.

You are recording every team's picks, not just your own. This is what powers the standings forecast and inflation tracking.

---

## 5. How to Undo a Mistake

Click the **Undo** button, or press **Cmd+Z** (Mac) or **Ctrl+Z** (Windows). This reverses the most recent pick: the player returns to Best Available, the team's budget is restored, and the pick is removed from the log.

You can undo multiple times by clicking Undo (or pressing Cmd+Z) repeatedly. Each click removes the most recent remaining pick.

---

## 6. Understanding Inflation

The inflation percentage appears in the top bar once picks start accumulating. It tells you whether the room is overpaying or underpaying relative to model values.

| Inflation | What It Means |
|-----------|---------------|
| **+5%** (green) | The room has been getting bargains overall. Remaining dollars are stretched; your money goes further. |
| **-5%** (red) | The room has been overpaying overall. Remaining dollars chase fewer players; expect prices to stay high. |
| **0%** | Spending is tracking model values. |

### Live recalibration

After 15 picks, the app begins recalibrating $Fcst values using real prices from the current draft (not just historical data). The status bar shows "Live recal." when this is active. Before 15 picks, it shows how many picks remain until recalibration starts.

This means $Fcst becomes increasingly accurate as the draft progresses. Early in the draft, $Fcst relies on historical AYRL pricing. By mid-draft, it blends historical patterns with the room's actual behavior today.

---

## 7. The My Team Tab

This tab tracks only the Trade Winds roster.

### Summary bar (top)

| Field | Meaning |
|-------|---------|
| **Budget** | Dollars remaining out of $260. Color shifts from green to yellow to red as it shrinks. |
| **Roster** | Slots filled out of 23. |
| **Surplus** | The difference between what you paid and what your players are worth. Positive (green) means you're getting bargains. Negative (red) means you've been overpaying. |
| **Total SGP** | Sum of SGP across your entire roster. Higher is better. |

### Roster tables

Your hitters and pitchers are listed separately, each showing:

- Player name (with consensus grade)
- Position
- Price you paid
- Model value ($Val)
- +/- (overpay or underpay: green = bargain, red = overpay)
- Projected stats (same five columns as Best Available)
- SGP for that player

### Projected Team Totals (bottom)

Sums up your roster's projected counting stats (HR, R, RBI, SB, W, K, SV) and rate stats (AVG, ERA, WHIP), plus total PA and IP. Below that, the SGP breakdown shows your standings gain in each individual category. Use this to spot holes: if your SB SGP is low, prioritize speed.

---

## 8. The Standings Forecast Tab

Two tables show the projected roto standings for all 12 teams:

### Projected Standings (top table)

Each team's rank (1st through 12th) in every roto category, based on the players they've drafted so far. The "Pts" column is the total roto points (sum of all 10 category ranks; 12 points for first place in a category, 1 point for last).

- Trade Winds is highlighted in gold.
- Top 3 teams are green.
- Bottom 3 are red.

### Raw Stat Projections (bottom table)

The actual projected stat totals behind those ranks. Use this to compare your team's HR total to the field, or to see whether your ERA is competitive.

**Important caveat:** Early in the draft, these standings are incomplete. Teams with fewer picks will look weaker simply because their roster is half-empty. The forecast becomes meaningful once most rosters are filled (roughly pick 200+).

---

## 9. Refreshing Data

Click **Refresh Projections** (top right) to re-import projection data from Fangraphs CSVs and update IL status and closer roles. Use this if:

- You imported new projection CSVs from Fangraphs before the draft.
- A player's IL status changed (e.g., placed on IL the morning of the draft).
- You want updated closer depth charts from Closer Monkey.

Refreshing does not lose any draft picks. Your recorded picks stay intact.

---

## 10. Exporting the Cheat Sheet

Click **Export Cheat Sheet** (top right). This creates an Excel file (`cheat_sheet_2026.xlsx`) in the `data/draft_log/` folder and opens Finder to show you the file.

The cheat sheet contains the full Best Available list with all columns, sorted by dollar value. Print it or keep it open on a second screen as a reference during the draft.

---

## 11. Resetting for a Practice Draft

Click **Reset Draft** (top right). A confirmation dialog asks: "Clear ALL picks and reset to $260 per team?" Click Yes to wipe all picks and start fresh. Every team returns to $260 and an empty roster.

Use this for practice drafts before the real thing. The JSON save file is also cleared, so there is nothing to undo once you confirm.

---

## 12. Draft Day Tips

### $Val vs. $Fcst: when to use which

- **$Val** answers: "Is this player worth bidding on?" If the current bid is below $Val, the player is still a good deal for you.
- **$Fcst** answers: "What will the room probably pay?" Use this to anticipate when to stop bidding if you're in a bidding war.
- The gap between them is where edges live. A player with $Val $28 and $Fcst $22 is someone the league tends to underprice. You can bid confidently up to $28 knowing competitors will likely drop out around $22.

### How to use the grades

| Grade | Bidding approach |
|-------|-----------------|
| **A** | Bid confidently up to $Fcst. The price is well-grounded. |
| **B** | Normal risk. Bid up to $Fcst; don't stretch much beyond. |
| **C** | Price may be generous. If someone pushes past $Fcst, let them. |
| **D** | Real downside risk. Let someone else overpay unless you can get them well below $Fcst. |

The **+** suffix means one projection system sees more upside than the others. For A+ and B+ players, this is mildly encouraging. For C+ and D+ players, be cautious: part of the dollar value is built on one system's optimistic outlier.

### Category awareness

Check the My Team tab periodically. If your SGP in saves is near zero, prioritize a closer. If your SB SGP is strong, you can skip the next speed guy and spend elsewhere.

### Late-draft inflation

Watch the inflation number. If the room has been overpaying all day, $1-5 players in the final rounds become real bargains because everyone else is running low on cash.

---

## 13. Troubleshooting

| Problem | Fix |
|---------|-----|
| **No players showing in Best Available** | Projections failed to load. Check the status bar for an error message. You likely need to import Fangraphs CSVs first (use the Data Refresh tab in the main dashboard). |
| **App won't start** | Make sure Python 3.11+ is installed. Run `python3 dashboard/main.py` from the Trade Winds directory to see the error message. |
| **Player name not found when drafting** | The name must match projections. Try the search bar to find the exact spelling. Double-clicking from the list avoids typos entirely. |
| **Wrong pick recorded** | Click Undo immediately. Re-enter the correct information. |
| **Inflation seems wrong** | Inflation is based on all recorded picks. If you missed recording a few picks, the calculation will be off. Record every pick for accurate tracking. |
| **$Fcst column shows same values as $Val** | No historical draft data is available for calibration. The app falls back to $Val when it cannot find past draft CSVs in `data/draft_log/`. |
| **Closer roles not showing** | Closer Monkey data requires an internet connection. If the Role column is empty for relievers, the fetch may have failed silently. Click Refresh Projections to retry. |
| **App froze during loading** | The background thread is still fetching data (projections, IL list, closer roles). Wait 10-15 seconds. If it stays frozen, force-quit and relaunch. |

---

## 14. Setup Instructions (First Time Only)

Ken, if you're setting this up on your own machine, here's what you need. John can walk you through this over the phone, but these are the steps for reference.

### Step 1: Install Python

Open Terminal (search "Terminal" in Spotlight) and type:
```
python3 --version
```
If it says Python 3.11 or higher, you're good. If it says "command not found" or shows an older version, download Python from [python.org/downloads](https://www.python.org/downloads/) and run the installer.

### Step 2: Install packages

In Terminal, paste this and press Return:
```
pip3 install pandas numpy scikit-learn openpyxl requests customtkinter Pillow
```
Wait for it to finish. You'll see a bunch of text scrolling. When it's done and you see the prompt again, you're set.

### Step 3: Clone the project

In Terminal, paste these two lines one at a time:
```
cd ~/Desktop
git clone https://github.com/jblakeslee89/trade-winds.git
```
This creates a `trade-winds` folder on your Desktop with all the code and data.

### Step 4: Create the desktop shortcut

In Terminal, paste this:
```
python3 ~/Desktop/trade-winds/move_evaluator/setup_shortcut.py
```
This creates a **Trade Winds Dashboard** icon on your Desktop. Double-click it to launch the app. Every time you open it, it automatically pulls the latest updates from John. Navigate to the Draft Tool tab in the left sidebar to access the draft rankings.

### Step 5: Verify it works

Double-click the new icon. Wait a few seconds for the dashboard to load. Click "Draft Tool" in the sidebar. When the status bar says "Ready" and you see players in the table, you're done.

### If projections are missing

The app needs Fangraphs projection CSV files in the `data/projections/` folder. John pre-loads these and pushes them to GitHub before sending you the link. If the Best Available table is empty and the status bar shows a projection error, the CSVs are missing or outdated. Ask John to refresh them (he pushes an update, and your app picks it up next time you launch).

### Updating the app

Just close and reopen it. The desktop shortcut runs `git pull` automatically on every launch. Your draft picks are saved separately and never get overwritten by updates.

### Draft day checklist

Before the draft starts:

1. Make sure your laptop is charged and connected to WiFi (needed for IL data and closer roles).
2. Double-click the AYRL Draft Tracker icon. Wait for "Ready."
3. Click "Refresh Projections" to pull the latest IL status and closer data.
4. Optional: click "Export Cheat Sheet" and print it as a backup in case the laptop dies.
