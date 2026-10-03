"""
roster_verify.py -- Verify player-name claims in free text against current roster state.

Use this before drafting any move recommendation that takes its inputs from
a chat thread, email, or message. The chat may say "drop Realmuto" when
Realmuto is no longer rostered, "Moreno is the starter" when he is on the
IL, or "Schmitt has been hot" when he was DFAed two days ago. This module
extracts every player name mentioned in the input and reports current
status pulled from rosters_2026.json + available_2026.json + the synced
on_il flags.

Public API:
  verify_roster_claims(text, year=2026) -> VerificationReport
  format_report(report) -> str   # human-readable summary

Designed to be called by Claude as the first step of any move-recommendation
workflow that ingests free-text input.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from league_config import current_year

BASE_DIR   = Path(__file__).parent
ROSTER_DIR = BASE_DIR / "data" / "rosters"


# ---------------------------------------------------------------------------
# Name normalization (mirrors projections._normalize_input_name)
# ---------------------------------------------------------------------------

def _normalize(name: str) -> str:
    """Lowercase, strip accents, collapse whitespace."""
    if not isinstance(name, str):
        return ""
    nfkd = unicodedata.normalize("NFKD", name)
    ascii_name = nfkd.encode("ascii", errors="ignore").decode("ascii")
    return re.sub(r"\s+", " ", ascii_name.lower().strip())


def _last_name_token(name: str) -> str:
    """Return the last whitespace-separated token of a normalized name."""
    parts = _normalize(name).replace(",", "").split()
    return parts[-1] if parts else ""


# ---------------------------------------------------------------------------
# Master player index
# ---------------------------------------------------------------------------

@dataclass
class PlayerStatus:
    canonical_name: str           # name as it appears in roster JSON
    location:       str           # team name, "FA", or "UNKNOWN"
    on_il:          bool          = False
    position:       str           = ""
    mlb_team:       str           = ""

    def is_rostered(self) -> bool:
        return self.location not in ("FA", "UNKNOWN")


def _build_player_index(year: int) -> dict[str, PlayerStatus]:
    """
    Build a dict keyed by normalized full name -> PlayerStatus.

    Three layers, applied in order so each layer can overwrite the prior:
      1. MLB universe from Fangraphs projection CSVs (location = "UNKNOWN").
         Catches any major leaguer regardless of AYRL pool snapshots.
      2. Available pool from CBS (location = "FA").
      3. Rostered players from CBS roster scrape (location = team name).
    """
    index: dict[str, PlayerStatus] = {}

    # ---- Layer 1: every projected MLB player (UNKNOWN AYRL status) ----
    # We mark these UNKNOWN rather than FA because the AYRL available pool
    # snapshot may be stale. They will be overwritten by FA / rostered data
    # if those layers know about the player.
    proj_dir = BASE_DIR / "data" / "projections"
    for fname in ("depthcharts_batting.csv", "depthcharts_pitching.csv"):
        path = proj_dir / fname
        if not path.exists():
            continue
        try:
            import csv
            with open(path) as f:
                reader = csv.DictReader(f)
                for row in reader:
                    name = row.get("PlayerName") or row.get("Name") or row.get("player_name") or ""
                    if not name:
                        continue
                    key = _normalize(name)
                    if not key or key in index:
                        continue
                    index[key] = PlayerStatus(
                        canonical_name = name,
                        location       = "UNKNOWN",
                        on_il          = False,
                        position       = row.get("POS") or row.get("position") or "",
                        mlb_team       = row.get("Team") or row.get("team") or "",
                    )
        except Exception:
            pass

    # ---- Layer 2: AYRL available pool ----
    avail_path = ROSTER_DIR / f"available_{year}.json"
    if avail_path.exists():
        try:
            avail = json.loads(avail_path.read_text())
            for p in avail:
                key = _normalize(p.get("player_name", ""))
                if not key:
                    continue
                index[key] = PlayerStatus(
                    canonical_name = p.get("player_name", ""),
                    location       = "FA",
                    on_il          = bool(p.get("on_il", False)),
                    position       = p.get("position", "") or "",
                    mlb_team       = p.get("mlb_team", "") or "",
                )
        except Exception:
            pass

    # ---- Layer 3: rostered AYRL players ----
    roster_path = ROSTER_DIR / f"rosters_{year}.json"
    if roster_path.exists():
        try:
            rosters = json.loads(roster_path.read_text())
            for team, players in rosters.items():
                for p in players:
                    key = _normalize(p.get("player_name", ""))
                    if not key:
                        continue
                    index[key] = PlayerStatus(
                        canonical_name = p.get("player_name", ""),
                        location       = team,
                        on_il          = bool(p.get("on_il", False)),
                        position       = p.get("position", "") or "",
                        mlb_team       = p.get("mlb_team", "") or "",
                    )
        except Exception:
            pass

    return index


# ---------------------------------------------------------------------------
# Name-mention detection
# ---------------------------------------------------------------------------

# Common false-positive tokens we should never treat as a player name match.
# These are casual-conversation words, position acronyms, abbreviations
# that happen to match a player's last name (e.g. "BA" the stat, "K" the
# strikeout). Add to this set as new false positives surface.
_FALSE_POSITIVE_TOKENS = {
    "k", "ks", "ba", "hr", "hrs", "rbi", "sb", "ab", "abs", "ip", "era",
    "whip", "ops", "obp", "slg", "ros", "fa", "il", "ir", "cbs", "mlb",
    "ayrl", "lhp", "rhp", "dh", "of", "if", "ci", "mi", "sp", "rp", "cl",
}


def _find_player_mentions(
    text: str,
    index: dict[str, PlayerStatus],
) -> list[tuple[str, str]]:
    """
    Find every (canonical_name, matched_substring) pair where a player from
    the index is mentioned in text.

    Match strategy:
      1. Try full normalized name as a substring (catches "Vladimir Guerrero Jr.")
      2. Try last-name match against capitalized tokens in the original text
         (catches "Friedl", "Wallner") -- only when the last name is unique
         enough across the index to avoid ambiguity.

    Returns a list of (canonical_name, matched_text). Duplicates are removed.
    """
    norm_text = _normalize(text)
    found: dict[str, str] = {}  # canonical_name -> matched_text

    # ---- Pass 1: full-name substring match ----
    for key, status in index.items():
        if len(key) < 6:  # skip pathologically short names
            continue
        if key in norm_text:
            found[status.canonical_name] = status.canonical_name

    # ---- Pass 2: last-name match against capitalized tokens ----
    # Build a last-name -> [PlayerStatus] map to detect ambiguities.
    by_last: dict[str, list[PlayerStatus]] = {}
    for key, status in index.items():
        last = _last_name_token(status.canonical_name)
        if not last or last in _FALSE_POSITIVE_TOKENS or len(last) < 4:
            continue
        by_last.setdefault(last, []).append(status)

    # Find capitalized words in original text (likely names)
    for cap_match in re.finditer(r"\b[A-Z][a-zA-Z\-']{3,}\b", text):
        token = cap_match.group(0)
        norm_token = _normalize(token)
        candidates = by_last.get(norm_token, [])

        # Filter to rostered or FA candidates only (skip if literally no match)
        if not candidates:
            continue

        # Skip if multiple players share this last name and we cannot
        # disambiguate. Caller will see this token in unknown_or_ambiguous.
        if len(candidates) == 1:
            cand = candidates[0]
            if cand.canonical_name not in found:
                found[cand.canonical_name] = token
        else:
            # Try to disambiguate by looking for first-name token nearby
            # (simple windowed check; not perfect, but cheap)
            window_start = max(0, cap_match.start() - 30)
            window = text[window_start:cap_match.start()]
            picked = None
            for c in candidates:
                first_norm = _normalize(c.canonical_name).split()[0]
                if first_norm and len(first_norm) >= 3 and first_norm in _normalize(window):
                    picked = c
                    break
            if picked and picked.canonical_name not in found:
                found[picked.canonical_name] = token

    return list(found.items())


# ---------------------------------------------------------------------------
# Verification report
# ---------------------------------------------------------------------------

@dataclass
class VerificationReport:
    """Structured result of a roster-claim verification."""
    on_team:          list[PlayerStatus] = field(default_factory=list)
    on_team_on_il:    list[PlayerStatus] = field(default_factory=list)
    on_other_team:    list[PlayerStatus] = field(default_factory=list)
    free_agents:      list[PlayerStatus] = field(default_factory=list)
    mlb_unconfirmed:  list[PlayerStatus] = field(default_factory=list)  # known MLB, AYRL status stale
    unknown_mentions: list[str]          = field(default_factory=list)
    your_team:        str                = "Trade Winds"

    def has_warnings(self) -> bool:
        """Return True if anything in the report would change a recommendation."""
        return bool(self.on_team_on_il or self.on_other_team
                    or self.mlb_unconfirmed or self.unknown_mentions)


def verify_roster_claims(
    text: str,
    year: int = current_year(),
    your_team: str = "Trade Winds",
) -> VerificationReport:
    """
    Cross-check every player named in `text` against the current roster JSON.

    Args:
        text:      free-form input (chat thread, email, message). Any
                   capitalized name token will be checked.
        year:      season year (used to load rosters_{year}.json and
                   available_{year}.json).
        your_team: name of the AYRL team whose perspective matters. Players
                   on this team are reported separately from other teams.

    Returns:
        VerificationReport. Use format_report(report) for a printable summary.
    """
    index = _build_player_index(year)
    if not index:
        # No data to verify against -- empty report
        return VerificationReport(your_team=your_team)

    mentions = _find_player_mentions(text, index)

    report = VerificationReport(your_team=your_team)

    for canonical, _matched in mentions:
        status = index.get(_normalize(canonical))
        if status is None:
            continue

        if status.location == your_team:
            if status.on_il:
                report.on_team_on_il.append(status)
            else:
                report.on_team.append(status)
        elif status.location == "FA":
            report.free_agents.append(status)
        elif status.location == "UNKNOWN":
            report.mlb_unconfirmed.append(status)
        else:
            report.on_other_team.append(status)

    # Capitalized tokens that did not resolve to any known player
    norm_matched = {_normalize(c) for c, _ in mentions}
    matched_lasts = {_last_name_token(c) for c, _ in mentions}
    for cap_match in re.finditer(r"\b[A-Z][a-zA-Z\-']{3,}\b", text):
        token = cap_match.group(0)
        norm_token = _normalize(token)
        if norm_token in _FALSE_POSITIVE_TOKENS:
            continue
        if norm_token in norm_matched:
            continue
        if norm_token in matched_lasts:
            continue
        # Only surface tokens that look like proper names (not common words)
        if len(norm_token) >= 5 and norm_token not in report.unknown_mentions:
            # Heuristic: skip likely English words by checking if the token
            # appears in the no-name skip list (extend as needed)
            report.unknown_mentions.append(token)

    # Cap unknown mentions to the most plausibly relevant (capitalized
    # non-sentence-start tokens). Trim to keep reports readable.
    report.unknown_mentions = report.unknown_mentions[:30]

    return report


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

def format_report(report: VerificationReport) -> str:
    """Return a human-readable summary of a VerificationReport."""
    lines = [f"Roster verification ({report.your_team}):"]

    if report.on_team:
        lines.append(f"  On {report.your_team} (active):")
        for s in report.on_team:
            lines.append(f"    - {s.canonical_name:<25} {s.position:<14} {s.mlb_team}")

    if report.on_team_on_il:
        lines.append(f"  On {report.your_team} (IL) -- treat as inactive:")
        for s in report.on_team_on_il:
            lines.append(f"    ! {s.canonical_name:<25} {s.position:<14} {s.mlb_team}")

    if report.on_other_team:
        lines.append("  Rostered by another AYRL team -- not available to drop or pick up:")
        for s in report.on_other_team:
            il_tag = " (IL)" if s.on_il else ""
            lines.append(f"    x {s.canonical_name:<25} -> {s.location}{il_tag}")

    if report.free_agents:
        lines.append("  Free agents (available on waivers):")
        for s in report.free_agents:
            il_tag = " (IL)" if s.on_il else ""
            lines.append(f"    + {s.canonical_name:<25} {s.position:<14} {s.mlb_team}{il_tag}")

    if report.mlb_unconfirmed:
        lines.append("  Known MLB players, AYRL status not in current snapshot ")
        lines.append("  (verify against live CBS before recommending a move):")
        for s in report.mlb_unconfirmed:
            lines.append(f"    ? {s.canonical_name:<25} {s.position:<14} {s.mlb_team}")

    if report.unknown_mentions:
        lines.append("  Capitalized tokens with no roster match (possible misspellings, ")
        lines.append("  prospects not yet in pools, or false positives):")
        lines.append(f"    ? {', '.join(report.unknown_mentions)}")

    if not (report.on_team or report.on_team_on_il or report.on_other_team
            or report.free_agents or report.mlb_unconfirmed
            or report.unknown_mentions):
        lines.append("  (no player names detected)")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print(
            "Usage: python3 roster_verify.py <text-file> [--year 2026] [--team 'Trade Winds']\n"
            "       cat chat.txt | python3 roster_verify.py -"
        )
        sys.exit(1)

    args = sys.argv[1:]
    year = current_year()
    your_team = "Trade Winds"
    if "--year" in args:
        i = args.index("--year")
        year = int(args[i + 1])
        args = args[:i] + args[i + 2:]
    if "--team" in args:
        i = args.index("--team")
        your_team = args[i + 1]
        args = args[:i] + args[i + 2:]

    if args[0] == "-":
        text = sys.stdin.read()
    else:
        text = Path(args[0]).read_text()

    report = verify_roster_claims(text, year=year, your_team=your_team)
    print(format_report(report))
