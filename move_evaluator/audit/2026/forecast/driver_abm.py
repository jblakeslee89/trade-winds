"""Runs INSIDE a sandbox copy. Re-runs the agent-based simulation as of a
past date. The live inputs the ABM normally reads (FAAB balances in the home
config, the CBS free-agent cache) do not exist historically, so they are
replaced: budgets come from the transaction log, and the wire is every
unrostered player in the Steamer ROS feed."""
import json
import sys
import warnings
from datetime import date
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
args = json.loads((HERE / "_audit_args.json").read_text())

import projections  # noqa: E402
projections._refresh_steamer_ros_if_stale = lambda *a, **k: None
import season_forecast as sf  # noqa: E402
import roster  # noqa: E402
import abm  # noqa: E402

asof = date.fromisoformat(args["asof"])
budgets = args["budgets"]
abm._load_budgets = lambda teams: np.array([int(budgets.get(t, 0)) for t in teams])

rosters = sf.load_fantasy_rosters(2026)
taken = {sf._clean_name(sf._strip_cbs_qualifiers(n)) for v in rosters.values() for n in v}
bat = projections._true_ros_batting()
pit = projections._true_ros_pitching()
wire = []
for df, pos in ((bat, "U"), (pit, "P")):
    for _, r in df.iterrows():
        nm = r.get("player_name")
        if not isinstance(nm, str) or sf._clean_name(nm) in taken:
            continue
        wire.append({"player_name": nm, "position": pos, "mlb_team": str(r.get("team", "")),
                     "on_il": False})
roster.load_available_players = lambda year: wire

inputs = abm.build_sim_inputs(2026, today=asof, verbose=False)
res = {}
for label, trades in (("abm_no_trades", False), ("abm_trades", True)):
    s = abm.run_rollouts(inputs, n_rollouts=args.get("n", 300), seed=42, trades=trades)
    res[label] = {"teams": s.teams, "exp_pts": s.exp_pts.tolist(), "p_first": s.p_first.tolist(),
                  "p10": np.percentile(s.points, 10, axis=0).tolist(),
                  "p90": np.percentile(s.points, 90, axis=0).tolist(),
                  "elapsed": s.elapsed_seconds}
st = abm.static_forecast(inputs, n_draws=3000)
res["abm_static"] = {"teams": st["team"].tolist(), "exp_pts": st["exp_pts"].tolist(),
                     "p_first": st["p_first"].tolist()}
(HERE / "_audit_out.json").write_text(json.dumps(res))
print("ok")
