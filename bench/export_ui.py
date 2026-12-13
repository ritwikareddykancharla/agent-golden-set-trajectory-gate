"""Copy results into ui/data/ and build the trajectory viewer's data.

    uv run python -m bench.export_ui

viewer.json holds a fixed selection of tasks (every failure category, passes, and the
right-answer-wrong-path runs) with, per task, the ground-truth path and each recorded run
aligned against it turn by turn.
"""

from __future__ import annotations

import json
import random
import shutil
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from trajgate.grading import ExecCall, agent_rollout, grade, ground_truth_rollout, gt_view
from trajgate.runs import MODEL_SHORT, read_runs
from trajgate.task import Task, load_tasks

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui" / "data"
RES = ROOT / "bench" / "results"
RUNS = RES / "runs"
GOLDEN = ROOT / "bench" / "dataset" / "golden.jsonl"
RUN_FILES = {
    "haiku55 r0": RUNS / "haiku55__baseline__r0.jsonl.gz",
    "novalite r0": RUNS / "novalite__baseline__r0.jsonl.gz",
    "haiku55 proactive": RUNS / "haiku55__proactive__r0.jsonl.gz",
}
PER_CATEGORY = 5


def short(s: Any, n: int = 260) -> str:
    s = str(s)
    return s if len(s) <= n else s[:n] + "..."


def align(gt: list[ExecCall], ag: list[ExecCall]) -> list[dict[str, Any]]:
    """Rows pairing ground-truth and agent calls of one turn (difflib on call keys)."""
    rows: list[dict[str, Any]] = []
    sm = SequenceMatcher(a=[c.key for c in gt], b=[c.key for c in ag], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        n = max(i2 - i1, j2 - j1)
        for k in range(n):
            gi = i1 + k if i1 + k < i2 else None
            ai = j1 + k if j1 + k < j2 else None
            rows.append({"g": gi, "a": ai, "tag": tag})
    return rows


def run_view(task: Task, traj: dict[str, Any], gt_roll) -> dict[str, Any]:
    g = grade(task, traj, gt_roll)
    ag = agent_rollout(task, traj)
    turns = []
    for t in range(len(task.turns)):
        calls = ag.calls[t] if t < len(ag.calls) else []
        reply = traj["turns"][t]["final_text"] if t < len(traj["turns"]) else ""
        turns.append({
            "calls": [{"call": c.key, "output": short(c.output), "mutated": c.mutated, "error": c.error} for c in calls],
            "rows": align(gt_roll.calls[t], calls),
            "reply": short(reply, 900),
        })
    return {
        "model": traj["model"],
        "prompt": traj["prompt"],
        "state": g.state,
        "bfcl": g.bfcl,
        "step": g.step,
        "failure": g.failure,
        "failure_turn": g.failure_turn,
        "divergence": g.divergence,
        "unrequested": g.checks["unrequested_mutations"],
        "order": g.checks["order_violations"],
        "cost_usd": round(traj["cost_usd"], 5),
        "wall_s": round(traj["wall_ms"] / 1000, 1),
        "turns": turns,
    }


def main() -> None:
    UI.mkdir(parents=True, exist_ok=True)
    results = json.loads((RES / "results.json").read_text())
    (UI / "results.json").write_text(json.dumps(results, sort_keys=True, default=float) + "\n")
    arch = ROOT / "doc" / "architecture.svg"
    if arch.exists():
        shutil.copy(arch, UI / "architecture.svg")

    tasks = {t.id: t for t in load_tasks(GOLDEN)}
    runs = {k: {r["task_id"]: r for r in read_runs(p)} for k, p in RUN_FILES.items() if p.exists()}
    gts = {}

    def gt_of(tid: str):
        if tid not in gts:
            gts[tid] = ground_truth_rollout(tasks[tid], keep_envs=True)
        return gts[tid]

    # selection: per run set and failure category, a few tasks; plus right answer, wrong path
    by_cat: dict[str, list[str]] = defaultdict(list)
    for key, rs in runs.items():
        for tid in sorted(rs):
            g = grade(tasks[tid], rs[tid], gt_of(tid))
            by_cat[f"{key}|{g.failure}"].append(tid)
    rng = random.Random(11)
    chosen: list[str] = []
    for cat in sorted(by_cat):
        ids = by_cat[cat][:]
        rng.shuffle(ids)
        for tid in ids[:PER_CATEGORY]:
            if tid not in chosen:
                chosen.append(tid)
    for row in results.get("graders", {}).values():
        for tid in row.get("rawp_ids", [])[:8]:
            if tid not in chosen:
                chosen.append(tid)
    judge = {}
    for key, p in RUN_FILES.items():
        jp = RES / "judge" / p.name
        if jp.exists():
            judge[key] = {r["task_id"]: r["pass"] for r in read_runs(jp)}

    items = []
    for tid in sorted(chosen, key=lambda x: (tasks[x].variant, int(x.rsplit("_", 1)[1]))):
        t = tasks[tid]
        view = {
            "id": tid,
            "variant": t.variant,
            "domain": t.domain,
            "difficulty": t.difficulty,
            "users": [t.user_text(i) for i in range(len(t.turns))],
            "holdout": t.holdout,
            "gt": gt_view(t),
            "runs": {},
        }
        for key, rs in runs.items():
            if tid in rs:
                v = run_view(t, rs[tid], gt_of(tid))
                v["final_answer"] = judge.get(key, {}).get(tid)
                view["runs"][key] = v
        items.append(view)
    labels = {k: MODEL_SHORT.get(k, k) for k in runs}
    (UI / "viewer.json").write_text(json.dumps({"run_sets": list(runs), "labels": labels, "tasks": items}) + "\n")
    print(f"ui/data: results.json, viewer.json ({len(items)} tasks)")


if __name__ == "__main__":
    main()
