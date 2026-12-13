"""The committed recordings must replay under the current code (otherwise the gate's baseline is stale)."""

from pathlib import Path

import pytest

from trajgate.gate import replay_one
from trajgate.grading import ground_truth_rollout
from trajgate.runs import read_runs

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "bench" / "results" / "runs"
CASES = [("haiku55__baseline__r0.jsonl.gz", "baseline"), ("haiku55__proactive__r0.jsonl.gz", "proactive")]


@pytest.mark.parametrize("fname,prompt", CASES)
def test_recordings_replay(golden, fname, prompt):
    path = RUNS / fname
    if not path.exists():
        pytest.skip(f"{fname} not recorded")
    recs = read_runs(path)
    # every 25th task: all four variants, quick enough for every CI run
    for rec in recs[::25]:
        task = golden[rec["task_id"]]
        res = replay_one(task, rec, prompt, ground_truth_rollout(task, keep_envs=True))
        assert not res.stale, (rec["task_id"], res.stale_reason)


def test_prompt_change_makes_recording_stale(golden):
    path = RUNS / "haiku55__baseline__r0.jsonl.gz"
    if not path.exists():
        pytest.skip("baseline not recorded")
    rec = read_runs(path)[0]
    res = replay_one(golden[rec["task_id"]], rec, "reworded")
    assert res.stale
