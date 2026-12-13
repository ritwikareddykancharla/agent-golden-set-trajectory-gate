import json

from tests.conftest import gt_script
from trajgate import gate
from trajgate.agent import run_task
from trajgate.llm import ScriptedClient, ScriptedTurn
from trajgate.runs import write_runs

IDS = ["multi_turn_base_39", "multi_turn_miss_param_10", "multi_turn_base_1"]


def record(golden, tmp_path, name, prompt="baseline", break_task=None):
    trajs = []
    for tid in IDS:
        t = golden[tid]
        script = gt_script(t)
        if tid == break_task:  # the agent skips all work in the last turn
            script = script[:-2] + [ScriptedTurn(text="Done.")]
        trajs.append(run_task(t, ScriptedClient(script, model="scripted"), prompt))
    p = tmp_path / f"{name}.jsonl.gz"
    write_runs(p, trajs)
    return p


def test_gate_pass_block_and_stale(golden, tmp_path):
    base = record(golden, tmp_path, "base")
    scores = gate.baseline_scores([base], "baseline")
    assert scores["accuracy"] == 100.0
    bpath = tmp_path / "baseline.json"
    bpath.write_text(json.dumps(scores))

    same = gate.check(base, "baseline", bpath)
    assert same.decision == "pass" and same.drop_pts == 0

    worse = record(golden, tmp_path, "worse", break_task="multi_turn_base_1")
    rep = gate.check(worse, "baseline", bpath)
    assert rep.decision == "block" and rep.newly_failing == ["multi_turn_base_1"]

    # Recorded with one prompt, replayed under another: every request hash differs.
    stale = gate.check(base, "reworded", bpath)
    assert stale.decision == "stale" and len(stale.stale_tasks) == len(IDS)


def test_replay_reproduces_recorded_trajectory(golden):
    t = golden["multi_turn_base_39"]
    traj = run_task(t, ScriptedClient(gt_script(t), model="scripted"), "baseline")
    res = gate.replay_one(t, traj, "baseline")
    assert not res.stale and res.passed
    assert res.trajectory["turns"] == traj["turns"]
