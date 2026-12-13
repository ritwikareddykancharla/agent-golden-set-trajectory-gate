"""Final-answer grading of recorded runs with an LLM judge (Bedrock).

    uv run python -m bench.run_judge bench/results/runs/haiku55__baseline__r0.jsonl.gz ...

The judge is Qwen3-235B, a different model family from both agents, at temperature 0.
Writes bench/results/judge/<run file name>; resumable.
"""

from __future__ import annotations

import argparse
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bench.run_bench import total_spend
from trajgate.grading import ground_truth_rollout
from trajgate.judge import judge_run
from trajgate.llm import BedrockClient
from trajgate.runs import append_runs, read_runs
from trajgate.task import load_tasks

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "bench" / "dataset" / "golden.jsonl"
OUT = ROOT / "bench" / "results" / "judge"
JUDGE_MODEL = "qwen.qwen3-235b-a22b-2507-v1:0"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", type=Path, nargs="+")
    ap.add_argument("--budget", type=float, default=14.5)
    args = ap.parse_args()
    tasks = {t.id: t for t in load_tasks(GOLDEN)}
    client = BedrockClient(JUDGE_MODEL)
    lock = threading.Lock()
    for run_file in args.runs:
        out = OUT / run_file.name
        done = {r["task_id"] for r in read_runs(out)}
        todo = [r for r in read_runs(run_file) if r["task_id"] not in done]
        if total_spend() >= args.budget:
            print("budget reached; stopping")
            return
        print(f"{run_file.name}: judging {len(todo)}")

        def one(traj, out=out):
            t = tasks[traj["task_id"]]
            v = judge_run(client, t, traj, ground_truth_rollout(t))
            with lock:
                append_runs(out, [v])

        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(one, todo))
        rows = read_runs(out)
        print(f"  pass {sum(r['pass'] for r in rows)}/{len(rows)}, parse errors {sum(r['parse_error'] for r in rows)}")


if __name__ == "__main__":
    main()
