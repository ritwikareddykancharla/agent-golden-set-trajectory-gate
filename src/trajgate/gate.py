"""Offline regression gate.

A pull request that changes the agent (prompt, tool definitions, executor, loop) carries a
recording of the agent on the golden set, made with the changed code (``make gate-record``,
the one step that needs model access). CI then, with no credentials:

1. replays every recorded task through the current code. Each request the code builds must
   hash to the recorded request; if not, the recording is stale for this code and the gate
   fails with "re-record" (a recording cannot be reused across a prompt change);
2. re-executes every tool call against fresh environments and grades the trajectory with the
   step-level grader;
3. compares tool-call accuracy (share of tasks whose trajectory passes) with the committed
   baseline, the mean over repeated recordings of the main branch, and blocks the merge when
   it is lower by more than ``max_drop_pts`` points.

    uv run python -m trajgate.gate check --candidate bench/gate/candidate.jsonl.gz
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .agent import recorded_responses, run_task
from .grading import grade, ground_truth_rollout
from .llm import ReplayClient, ReplayMismatch
from .prompts import ACTIVE_PROMPT
from .runs import read_runs
from .task import Task, load_tasks

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "bench" / "dataset" / "golden.jsonl"
BASELINE_SCORES = ROOT / "bench" / "gate" / "baseline_scores.json"
MAX_DROP_PTS = 2.0


@dataclass
class ReplayResult:
    task_id: str
    stale: bool
    stale_reason: str | None = None
    passed: bool = False
    failure: str = ""
    trajectory: dict[str, Any] | None = None


@dataclass
class GateReport:
    decision: str  # pass | block | stale
    candidate_accuracy: float
    baseline_accuracy: float
    drop_pts: float
    max_drop_pts: float
    tasks: int
    stale_tasks: list[str] = field(default_factory=list)
    newly_failing: list[str] = field(default_factory=list)
    newly_passing: list[str] = field(default_factory=list)
    failures_by_category: dict[str, int] = field(default_factory=dict)
    message: str = ""


def replay_one(task: Task, recorded: dict[str, Any], prompt_name: str, gt=None) -> ReplayResult:
    client = ReplayClient(recorded["model"], recorded_responses(recorded))
    try:
        traj = run_task(task, client, prompt_name, run_index=recorded.get("run", 0))
    except ReplayMismatch as exc:
        return ReplayResult(task.id, True, str(exc))
    if client.position != len(client.recorded):
        return ReplayResult(
            task.id, True, f"replay used {client.position} of {len(client.recorded)} recorded responses"
        )
    g = grade(task, traj, gt)
    return ReplayResult(task.id, False, None, g.step, g.failure, traj)


def replay_file(path: Path, prompt_name: str, tasks: dict[str, Task]) -> list[ReplayResult]:
    out = []
    for rec in read_runs(path):
        task = tasks[rec["task_id"]]
        out.append(replay_one(task, rec, prompt_name, ground_truth_rollout(task, keep_envs=True)))
    return out


def check(
    candidate: Path, prompt_name: str, baseline_path: Path = BASELINE_SCORES, max_drop_pts: float = MAX_DROP_PTS
) -> GateReport:
    tasks = {t.id: t for t in load_tasks(GOLDEN)}
    base = json.loads(baseline_path.read_text())
    per_task_base: dict[str, float] = base["per_task_pass_rate"]
    results = replay_file(candidate, prompt_name, tasks)
    stale = [r.task_id for r in results if r.stale]
    covered = {r.task_id for r in results}
    missing = sorted(set(per_task_base) - covered)
    base_acc = 100.0 * sum(per_task_base.values()) / len(per_task_base)
    if stale or missing:
        msg = (
            f"{len(stale)} recorded tasks do not replay under this code and {len(missing)} golden tasks have "
            "no recording: re-record with `make gate-record`."
        )
        return GateReport("stale", float("nan"), base_acc, float("nan"), max_drop_pts, len(results), stale, message=msg)
    passed = {r.task_id: r.passed for r in results}
    cand_acc = 100.0 * sum(passed.values()) / len(passed)
    drop = base_acc - cand_acc
    cats: dict[str, int] = {}
    for r in results:
        if not r.passed:
            cats[r.failure] = cats.get(r.failure, 0) + 1
    newly_failing = sorted(t for t, p in passed.items() if not p and per_task_base[t] >= 0.999)
    newly_passing = sorted(t for t, p in passed.items() if p and per_task_base[t] <= 0.001)
    decision = "block" if drop > max_drop_pts else "pass"
    msg = (
        f"tool-call accuracy {cand_acc:.1f}% vs baseline {base_acc:.1f}% "
        f"(drop {drop:+.1f} pts, limit {max_drop_pts:.1f}): {decision.upper()}"
    )
    return GateReport(
        decision,
        cand_acc,
        base_acc,
        drop,
        max_drop_pts,
        len(results),
        [],
        newly_failing,
        newly_passing,
        dict(sorted(cats.items())),
        msg,
    )


def baseline_scores(run_files: list[Path], prompt_name: str) -> dict[str, Any]:
    """Replay the main-branch recordings and store per-task pass rates (mean over runs)."""
    tasks = {t.id: t for t in load_tasks(GOLDEN)}
    per_run: list[dict[str, bool]] = []
    for p in run_files:
        res = replay_file(p, prompt_name, tasks)
        stale = [r.task_id for r in res if r.stale]
        if stale:
            raise SystemExit(f"{p.name}: {len(stale)} tasks do not replay; baseline recordings are stale")
        per_run.append({r.task_id: r.passed for r in res})
    common = sorted(set.intersection(*(set(r) for r in per_run)))
    rate = {t: sum(r[t] for r in per_run) / len(per_run) for t in common}
    return {
        "prompt": prompt_name,
        "runs": [p.name for p in run_files],
        "tasks": len(common),
        "accuracy_per_run": [100.0 * sum(r[t] for t in common) / len(common) for r in per_run],
        "accuracy": 100.0 * sum(rate.values()) / len(rate),
        "per_task_pass_rate": rate,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="trajgate.gate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--candidate", type=Path, required=True)
    c.add_argument("--prompt", default=ACTIVE_PROMPT)
    c.add_argument("--baseline", type=Path, default=BASELINE_SCORES)
    c.add_argument("--max-drop", type=float, default=MAX_DROP_PTS)
    c.add_argument(
        "--expect",
        choices=["pass", "block", "stale"],
        default=None,
        help="for demonstrations: exit 0 only if the decision equals this",
    )
    c.add_argument("--report", type=Path, default=None)
    b = sub.add_parser("baseline")
    b.add_argument("runs", type=Path, nargs="+")
    b.add_argument("--prompt", default=ACTIVE_PROMPT)
    b.add_argument("--out", type=Path, default=BASELINE_SCORES)
    args = ap.parse_args(argv)
    if args.cmd == "baseline":
        data = baseline_scores(args.runs, args.prompt)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
        print(f"baseline {data['accuracy']:.2f}% over {data['tasks']} tasks, runs {data['accuracy_per_run']}")
        return 0
    rep = check(args.candidate, args.prompt, args.baseline, args.max_drop)
    print(rep.message)
    if rep.failures_by_category:
        print("failures:", rep.failures_by_category)
    if rep.newly_failing:
        print(
            f"{len(rep.newly_failing)} tasks that passed on every baseline run now fail, e.g. {rep.newly_failing[:5]}"
        )
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(asdict(rep), indent=1) + "\n")
    if args.expect is not None:
        ok = rep.decision == args.expect
        print(f"expected {args.expect}: {'ok' if ok else 'MISMATCH'}")
        return 0 if ok else 1
    return 0 if rep.decision == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
