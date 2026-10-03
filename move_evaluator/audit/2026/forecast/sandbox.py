"""Build a throwaway copy of the code at one commit with data from another, so
the forecast can be re-run as of a past date without touching the repo."""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from common import PY, REPO, AUDIT_DIR

SANDBOX_ROOT = Path(tempfile.gettempdir()) / "tw_forecast_audit_sandboxes"


def _extract(commit: str, path: str, dest: Path) -> None:
    data = subprocess.run(["git", "-C", str(REPO), "archive", commit, path],
                          capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(dest, filter="data")


def build(name: str, code_commit: str, data_commit: str,
          rosters: dict[str, list[dict]], aliases: dict | None = None) -> Path:
    root = SANDBOX_ROOT / name
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    _extract(code_commit, "move_evaluator", root)
    if data_commit != code_commit:
        shutil.rmtree(root / "move_evaluator" / "data")
        _extract(data_commit, "move_evaluator/data", root)
    rdir = root / "move_evaluator" / "data" / "rosters"
    rdir.mkdir(parents=True, exist_ok=True)
    for f in rdir.glob("*.json"):
        f.unlink()
    (rdir / "rosters_2026.json").write_text(json.dumps(rosters))
    if aliases:
        ap = root / "move_evaluator" / "data" / "player_aliases.json"
        cur = json.loads(ap.read_text()) if ap.exists() else {}
        cur.update(aliases)
        ap.write_text(json.dumps(cur, indent=1))
    return root / "move_evaluator"


def run_driver(me_dir: Path, args: dict, timeout: int = 1800,
               driver: str = "driver_asof.py") -> dict:
    """Run a driver script inside the sandbox; returns its JSON output."""
    shutil.copy(AUDIT_DIR / driver, me_dir / "_audit_driver.py")
    (me_dir / "_audit_out.json").unlink(missing_ok=True)
    out = me_dir / "_audit_out.json"
    (me_dir / "_audit_args.json").write_text(json.dumps(args))
    p = subprocess.run([PY, "_audit_driver.py"], cwd=me_dir, capture_output=True,
                       text=True, timeout=timeout)
    if p.returncode != 0 or not out.exists():
        raise RuntimeError(f"driver failed in {me_dir}:\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}")
    return json.loads(out.read_text())
