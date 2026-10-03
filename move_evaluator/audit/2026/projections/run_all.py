"""
run_all.py: regenerate every table behind FINDINGS.md.

    /opt/anaconda3/bin/python3 run_all.py            # use cached inputs
    /opt/anaconda3/bin/python3 run_all.py --fresh    # delete _cache and rebuild

Inputs come only from git history (projection files and code at each
snapshot commit), the committed IL caches in data/il_history/, and public
MLB Stats API totals (cached in _cache/mlbapi/ on first run). No existing
module is modified; the historical code runs from extracted snapshots in
_cache/snap_<sha>/.

Outputs: tables/*.csv and tables/*.md, plus tables/ALL_TABLES.md.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = "/opt/anaconda3/bin/python3"
STEPS = ["base.py", "q1_preseason.py", "q2_weights.py", "q3_ros.py",
         "q4_pa_confidence.py", "q5_injury.py", "q6_bias.py"]


def main() -> None:
    if "--fresh" in sys.argv:
        for p in (HERE / "_cache", HERE / "tables"):
            # keep the MLB API cache so a fresh rebuild does not re-download
            if p.name == "_cache" and p.exists():
                for child in p.iterdir():
                    if child.name != "mlbapi":
                        shutil.rmtree(child) if child.is_dir() else child.unlink()
            elif p.exists():
                shutil.rmtree(p)
    for step in STEPS:
        print(f"\n===== {step} =====", flush=True)
        subprocess.run([PY, step], cwd=HERE, check=True)
    subprocess.run([PY, "-c", "import q6_bias; q6_bias.environment_check()"], cwd=HERE, check=True)
    parts = []
    for md in sorted((HERE / "tables").glob("*.md")):
        if md.name == "ALL_TABLES.md":
            continue
        parts.append(f"## {md.stem}\n\n{md.read_text()}")
    (HERE / "tables" / "ALL_TABLES.md").write_text("# All audit tables\n\n" + "\n".join(parts))
    print("\nDone. Tables in", HERE / "tables")


if __name__ == "__main__":
    main()
