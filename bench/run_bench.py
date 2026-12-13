"""Run the agent on the golden set with Bedrock and record every trajectory.

    uv run python -m bench.run_bench --model us.anthropic.claude-haiku-5-5 --prompt baseline --runs 0 1 2
    uv run python -m bench.run_bench --pilot          # 5 tasks x candidate models, cost projection

Resumable: tasks already in a run file are skipped. Stops starting new tasks once total
recorded Bedrock spend (all files under bench/results) reaches --budget.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from trajgate.agent import run_task
from trajgate.llm import BedrockClient
from trajgate.runs import append_runs, read_runs, run_name
from trajgate.task import Task, load_tasks

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "bench" / "dataset" / "golden.jsonl"
RUNS = ROOT / "bench" / "results" / "runs"
RESULTS = ROOT / "bench" / "results"
PILOT_MODELS = ["us.anthropic.claude-haiku-5-5", "qwen.qwen3-32b-v1:0", "us.amazon.nova-lite-v1:0"]


def total_spend() -> float:
    """Bedrock spend recorded in every run, judge and probe file."""
    from trajgate.runs import read_runs as rr

    total = 0.0
    for p in RESULTS.rglob("*.jsonl.gz"):
        total += sum(float(r.get("cost_usd", 0.0)) for r in rr(p))
    return total


def run_set(tasks: list[Task], model: str, prompt: str, run_index: int, budget: float, workers: int = 6,
            tag: str = "", out_dir: Path = RUNS, task_lookup: dict[str, Task] | None = None) -> Path:
    path = out_dir / f"{run_name(model, prompt, run_index, tag)}.jsonl.gz"
    done = {r["task_id"] for r in read_runs(path)}
    todo = [t for t in tasks if t.id not in done]
    if not todo:
        print(f"{path.name}: complete ({len(done)})")
        return path
    spent = total_spend()
    print(f"{path.name}: {len(todo)} to run, spend so far ${spent:.3f} of ${budget:.2f}")
    client = BedrockClient(model)
    lock = threading.Lock()
    stop = threading.Event()
    state = {"spent": spent, "n": 0}

    def work(t: Task) -> None:
        if stop.is_set():
            return
        traj = run_task(t, client, prompt, run_index=run_index)
        with lock:
            append_runs(path, [traj])
            state["spent"] += traj["cost_usd"]
            state["n"] += 1
            if state["spent"] >= budget:
                stop.set()
            if state["n"] % 25 == 0:
                print(f"  {state['n']}/{len(todo)}  spend ${state['spent']:.3f}  retries {client.retries}", flush=True)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for f in as_completed([ex.submit(work, t) for t in todo]):
            f.result()
    print(f"  done {state['n']} in {time.time() - t0:.0f}s, spend ${state['spent']:.3f}"
          + ("  (stopped at budget)" if stop.is_set() else ""))
    return path


def pilot(tasks: list[Task], budget: float) -> None:
    # 5 tasks: one per variant plus one long-context extra, all from different domains
    picked: list[Task] = []
    seen_domains: set[str] = set()
    for variant in ["base", "miss_func", "miss_param", "long_context", "long_context"]:
        for t in tasks:
            if t.variant == variant and t.domain not in seen_domains and t not in picked:
                picked.append(t)
                seen_domains.add(t.domain)
                break
    out = {"tasks": [t.id for t in picked], "models": {}}
    for m in PILOT_MODELS:
        p = run_set(picked, m, "baseline", 0, budget, tag="pilot", out_dir=RESULTS / "pilot")
        runs = read_runs(p)
        cost = sum(r["cost_usd"] for r in runs)
        calls = sum(len(s["calls"]) for r in runs for tr in r["turns"] for s in tr["steps"])
        steps = sum(len(tr["steps"]) for r in runs for tr in r["turns"])
        out["models"][m] = {
            "runs": len(runs),
            "cost_usd": cost,
            "cost_per_task": cost / max(1, len(runs)),
            "projected_500_tasks_k3": cost / max(1, len(runs)) * 1500,
            "model_calls_per_task": steps / max(1, len(runs)),
            "tool_calls_per_task": calls / max(1, len(runs)),
            "errors": [r["error"] for r in runs if r["error"]],
            "usage": {k: sum(r["usage"][k] for r in runs) for k in runs[0]["usage"]} if runs else {},
        }
    (RESULTS / "pilot.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["models"], indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="us.anthropic.claude-haiku-5-5")
    ap.add_argument("--prompt", default="baseline")
    ap.add_argument("--runs", type=int, nargs="+", default=[0])
    ap.add_argument("--budget", type=float, default=14.0)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--pilot", action="store_true")
    ap.add_argument("--tasks-file", type=Path, default=GOLDEN)
    ap.add_argument("--ids-file", type=Path, default=None, help="JSON list of task ids to run")
    ap.add_argument("--tag", default="")
    ap.add_argument("--out-dir", type=Path, default=RUNS)
    args = ap.parse_args()
    tasks = load_tasks(args.tasks_file)
    if args.ids_file:
        keep = set(json.loads(args.ids_file.read_text()))
        tasks = [t for t in tasks if t.id in keep]
    if args.pilot:
        pilot(tasks, args.budget)
        return
    if args.limit:
        tasks = tasks[: args.limit]
    for r in args.runs:
        run_set(tasks, args.model, args.prompt, r, args.budget, workers=args.workers, tag=args.tag,
                out_dir=args.out_dir)


if __name__ == "__main__":
    main()
