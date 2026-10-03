"""Regenerate every table and chart behind FINDINGS.md.

    /opt/anaconda3/bin/python3 move_evaluator/audit/2026/forecast/run_audit.py [--skip-reruns]

Reads only committed data (snapshots, final standings, git history) and
re-runs the forecast/ABM in throwaway sandbox copies under the system temp
directory. Nothing in the repo outside this folder is modified.
Outputs land in tables/ (CSV + markdown) and accuracy_over_time.png.
Run time: about 5 minutes with the re-runs, a few seconds without.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

import backtest  # noqa: E402
from common import AUDIT_DIR, TABLE_DIR  # noqa: E402


def plot(acc: pd.DataFrame) -> None:
    a = acc[acc.primary].copy()
    a["date"] = pd.to_datetime(a["date"])
    fig, ax = plt.subplots(figsize=(8, 4.2))
    ax.plot(a["date"], a["mae_fc"], marker="o", color="#1f5f99", label="Forecast")
    ax.plot(a["date"], a["mae_carry"], marker="s", color="#888888",
            label="Standings carried forward")
    bad = a[a.corrupt != ""]
    ax.scatter(bad["date"], bad["mae_fc"], s=120, facecolors="none", edgecolors="#c00000",
               label="Corrupt run (Bombers line empty)")
    ax.axvline(pd.Timestamp("2026-07-01"), color="#bbbbbb", lw=0.8, ls="--")
    ax.text(pd.Timestamp("2026-07-02"), ax.get_ylim()[1] * 0.92, "rebase on banked totals",
            fontsize=8, color="#666666")
    ax.set_ylabel("Mean absolute error vs final (roto points)")
    ax.set_title("2026 standings forecast: error by snapshot date")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8, frameon=False)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(AUDIT_DIR / "accuracy_over_time.png", dpi=130)


def main() -> None:
    r = backtest.run()
    plot(r["acc"])
    print("[audit] Q1-Q3 tables written")
    if "--skip-reruns" not in sys.argv:
        import reruns
        reruns.run()
        print("[audit] Q4/Q5/Q7 re-runs written")
    print(f"[audit] tables in {TABLE_DIR}")


if __name__ == "__main__":
    main()
