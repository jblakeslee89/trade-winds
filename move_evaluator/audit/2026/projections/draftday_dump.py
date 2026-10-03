"""
draftday_dump.py: run INSIDE an extracted snapshot of move_evaluator (code and
data exactly as committed at that sha) and dump what the tool believed.

Usage (called by step0_snapshots.py):
    python draftday_dump.py <snapshot move_evaluator dir> <out dir>

Writes:
    blend_batting.csv / blend_pitching.csv   get_blended_*() output (all players)
    draft_values.csv                         compute_draft_values() output, which
                                             carries the injury label and the
                                             PA/IP confidence tier the draft
                                             board displayed
"""
import os
import sys
import warnings
from pathlib import Path

snap = Path(sys.argv[1]).resolve()
out = Path(sys.argv[2]).resolve()
out.mkdir(parents=True, exist_ok=True)
os.chdir(snap)
sys.path.insert(0, str(snap))
warnings.filterwarnings("ignore")

# Block any network access: the snapshot must run purely on committed data.
import socket


def _no_net(*a, **k):
    raise OSError("network disabled for audit snapshot run")


socket.socket.connect = _no_net

import projections  # noqa: E402

bat = projections.get_blended_batting()
pit = projections.get_blended_pitching()
bat.to_csv(out / "blend_batting.csv", index=False)
pit.to_csv(out / "blend_pitching.csv", index=False)
print(f"blend: {len(bat)} hitters, {len(pit)} pitchers")

try:
    import draft_values
    dv = draft_values.compute_draft_values(year=2026)
    dv.to_csv(out / "draft_values.csv")
    print(f"draft_values: {len(dv)} rows")
except Exception as exc:  # report, do not hide
    print(f"draft_values FAILED: {type(exc).__name__}: {exc}")
