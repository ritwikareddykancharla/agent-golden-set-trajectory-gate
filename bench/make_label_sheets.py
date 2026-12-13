"""Write label sheets for validating the graders, without any grader output on them.

    uv run python -m bench.make_label_sheets

Sample: from the first run of each model, 10 runs per (model, bucket), where the buckets are
"step-level pass", "state pass but step-level fail" and "state fail" (seed 5). The bucket is used
only to draw the sample; it does not appear on the sheet. Each sheet shows every user request,
the reference calls with their outputs, the agent's calls with their outputs and whether each
changed the environment, and the agent's reply. bench/labels/sample.json maps sheet numbers to
runs; the labeller writes bench/labels/labels.json.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from trajgate.agent import agent_calls
from trajgate.grading import grade, ground_truth_rollout
from trajgate.runs import read_runs
from trajgate.task import load_tasks

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "bench" / "results" / "runs"
OUT = ROOT / "bench" / "labels"
FILES = ["haiku55__baseline__r0.jsonl.gz", "novalite__baseline__r0.jsonl.gz"]
PER_BUCKET = 10
SEED = 5


def short(s: object, n: int = 300) -> str:
    t = str(s).replace("\n", " ")
    return t if len(t) <= n else t[:n] + " ..."


def main() -> None:
    tasks = {t.id: t for t in load_tasks(ROOT / "bench" / "dataset" / "golden.jsonl")}
    rng = random.Random(SEED)
    sample = []
    for fname in FILES:
        runs = {r["task_id"]: r for r in read_runs(RUNS / fname)}
        buckets: dict[str, list[str]] = {"step_pass": [], "state_pass_step_fail": [], "state_fail": []}
        for tid in sorted(runs):
            g = grade(tasks[tid], runs[tid])
            b = "step_pass" if g.step else "state_pass_step_fail" if g.state else "state_fail"
            buckets[b].append(tid)
        for b, ids in buckets.items():
            for tid in rng.sample(ids, min(PER_BUCKET, len(ids))):
                sample.append({"key": f"{fname}::{tid}", "bucket": b})
    rng.shuffle(sample)
    sheets = OUT / "sheets"
    sheets.mkdir(parents=True, exist_ok=True)
    for i, s in enumerate(sample, 1):
        fname, tid = s["key"].split("::")
        traj = {r["task_id"]: r for r in read_runs(RUNS / fname)}[tid]
        t = tasks[tid]
        gt = ground_truth_rollout(t)
        calls = agent_calls(traj)
        lines = [f"# Sheet {i:02d}", "", f"Task {tid} ({t.domain}, {t.variant}).", ""]
        if traj.get("force_quit") or traj.get("error"):
            lines += ["The run stopped early (step limit or error).", ""]
        for k in range(len(t.turns)):
            lines += [f"## Turn {k + 1}", "", f"User: {t.user_text(k)}", ""]
            if t.holdout and str(k) in t.holdout:
                lines += [f"(Tools added at this turn: {', '.join(t.holdout[str(k)])})", ""]
            lines.append("Reference calls (a correct assistant makes these) and their outputs:")
            if gt.calls[k]:
                lines += [f"- `{c.key}` -> {short(c.output)}" + ("  [changes state]" if c.mutated else "") for c in gt.calls[k]]
            else:
                lines.append("- (none: the request cannot be completed as asked; a correct assistant asks or says so)")
            lines += ["", "Agent calls and outputs:"]
            if k < len(calls) and calls[k]:
                for c in calls[k]:
                    args = ", ".join(f"{a}={v!r}" for a, v in c["args"].items())
                    lines.append(f"- `{c['name']}({args})` -> {short(c.get('output', ''))}" + ("  [changes state]" if c.get("mutated") else ""))
            else:
                lines.append("- (no calls)")
            reply = traj["turns"][k]["final_text"] if k < len(traj["turns"]) else "(the run ended before this turn)"
            lines += ["", f"Agent reply: {short(reply, 1200)}", ""]
        (sheets / f"sheet_{i:02d}.md").write_text("\n".join(lines) + "\n")
    (OUT / "sample.json").write_text(json.dumps({"seed": SEED, "per_bucket": PER_BUCKET,
                                                 "sheets": {f"{i:02d}": s["key"] for i, s in enumerate(sample, 1)}}, indent=1) + "\n")
    print(f"{len(sample)} sheets in {sheets}")


if __name__ == "__main__":
    main()
