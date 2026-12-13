"""Aggregate every recorded run into bench/results/results.json and write example traces.

    uv run python -m bench.analyze

Offline: re-grades the recorded trajectories (tool calls re-executed against fresh
environments), reads judge verdicts, probe outputs, gate reports and hand labels. Every
number in the README and the UI comes from the file this writes.
"""

from __future__ import annotations

import json
import random
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from trajgate.agent import agent_calls
from trajgate.gatestats import empirical_false_blocks, limit_for_false_block, simulate
from trajgate.grading import FAILURE_LABELS, Grade, grade, ground_truth_rollout
from trajgate.llm import MODEL_LABELS
from trajgate.runs import MODEL_SHORT, read_runs
from trajgate.stats import cluster_bootstrap_mean, cohen_kappa, kappa_interval, paired_diff, percentile, wilson
from trajgate.task import Task, load_tasks

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "bench" / "results"
RUNS = RES / "runs"
JUDGE = RES / "judge"
CONTAM = RES / "contamination"
TRACES = ROOT / "bench" / "traces"
GATE = ROOT / "bench" / "gate"
LABELS = ROOT / "bench" / "labels"
GOLDEN = ROOT / "bench" / "dataset" / "golden.jsonl"
MODELS = ["haiku55", "novalite"]
GRADERS = ["state", "bfcl", "step"]
K = 3
GATE_LIMIT = 2.0
VARIANTS = ["base", "miss_func", "miss_param", "long_context"]


def clean(o: Any) -> Any:
    """JSON-safe: NaN and infinities become null, numpy scalars become Python numbers."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return None if f != f or f in (float("inf"), float("-inf")) else f
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def pct(x: float) -> float:
    return round(100.0 * x, 2)


def ci_pct(t: tuple[float, float, float]) -> dict[str, float]:
    return {"mean": pct(t[0]), "lo": pct(t[1]), "hi": pct(t[2])}


def wilson_pct(k: int, n: int) -> dict[str, Any]:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "pct": pct(k / n) if n else 0.0, "lo": pct(lo), "hi": pct(hi)}


class Graded:
    """Graded runs of one run file, keyed by task id."""

    def __init__(self, path: Path, tasks: dict[str, Task], gts: dict[str, Any]) -> None:
        self.path = path
        self.runs = {r["task_id"]: r for r in read_runs(path)}
        self.grades: dict[str, Grade] = {}
        for tid, r in self.runs.items():
            self.grades[tid] = grade(tasks[tid], r, gts.get(tid))

    def outcome(self, grader: str) -> dict[str, bool]:
        return {t: bool(getattr(g, grader)) for t, g in self.grades.items()}


def call_signature(traj: dict[str, Any]) -> str:
    return json.dumps([[(c["name"], c["args"]) for c in turn] for turn in agent_calls(traj)], sort_keys=True)


def model_calls(traj: dict[str, Any]) -> int:
    return sum(len(t["steps"]) for t in traj["turns"])


def cost_latency(files: list[Graded]) -> dict[str, Any]:
    costs = [r["cost_usd"] for g in files for r in g.runs.values()]
    walls = [r["wall_ms"] / 1000 for g in files for r in g.runs.values()]
    step_lat = [s["latency_ms"] / 1000 for g in files for r in g.runs.values() for t in r["turns"] for s in t["steps"]]
    passes = sum(gr.step for g in files for gr in g.grades.values())
    tok = Counter()
    for g in files:
        for r in g.runs.values():
            tok.update(r["usage"])
    n = len(costs)
    return {
        "runs": n,
        "total_usd": round(sum(costs), 4),
        "usd_per_task": round(sum(costs) / n, 5),
        "usd_per_correct": round(sum(costs) / passes, 5) if passes else None,
        "task_wall_s_p50": round(percentile(walls, 50), 2),
        "task_wall_s_p95": round(percentile(walls, 95), 2),
        "model_call_s_p50": round(percentile(step_lat, 50), 2),
        "model_call_s_p95": round(percentile(step_lat, 95), 2),
        "model_calls_per_task": round(sum(model_calls(r) for g in files for r in g.runs.values()) / n, 2),
        "tool_calls_per_task": round(sum(len(c) for g in files for r in g.runs.values() for c in agent_calls(r)) / n, 2),
        "tokens_per_task": {k: round(v / n) for k, v in sorted(tok.items())},
    }


def baseline_section(by_model: dict[str, list[Graded]], tasks: dict[str, Task]) -> dict[str, Any]:
    clusters = {t.id: t.scenario for t in tasks.values()}
    out: dict[str, Any] = {}
    per_task_step: dict[str, dict[str, float]] = {}
    for m, files in by_model.items():
        ids = sorted(set.intersection(*(set(g.grades) for g in files)))
        row: dict[str, Any] = {"label": MODEL_LABELS.get(files[0].runs[ids[0]]["model"], m), "runs": len(files),
                               "tasks": len(ids), "temperature": None}
        for gr in GRADERS:
            outcomes = [g.outcome(gr) for g in files]
            mean_t = {t: sum(o[t] for o in outcomes) / len(outcomes) for t in ids}
            row[gr] = ci_pct(cluster_bootstrap_mean(mean_t, clusters))
            row[gr]["per_run"] = [pct(sum(o[t] for t in ids) / len(ids)) for o in outcomes]
            if gr == "step":
                per_task_step[m] = mean_t
                row["by_variant"] = {
                    v: ci_pct(cluster_bootstrap_mean({t: x for t, x in mean_t.items() if tasks[t].variant == v}, clusters))
                    for v in VARIANTS
                }
                passes = Counter(sum(o[t] for o in outcomes) for t in ids)
                row["passes_of_k"] = {str(k): passes.get(k, 0) for k in range(len(files) + 1)}
                row["flaky_tasks"] = sum(v for k, v in passes.items() if 0 < k < len(files))
        sigs = [{t: call_signature(g.runs[t]) for t in ids} for g in files]
        row["identical_calls_all_runs"] = sum(len({s[t] for s in sigs}) == 1 for t in ids)
        row["cost_latency"] = cost_latency(files)
        out[m] = row
    if len(per_task_step) == 2:
        a, b = (per_task_step[m] for m in MODELS)
        out["paired_haiku_minus_nova_step"] = ci_pct(paired_diff(b, a, clusters))
    return out


def judge_rows(path: Path) -> dict[str, dict[str, Any]]:
    return {r["task_id"]: r for r in read_runs(path)}


def grader_section(first_runs: dict[str, Graded]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for m, g in first_runs.items():
        j = judge_rows(JUDGE / g.path.name)
        ids = sorted(set(g.grades) & set(j)) if j else sorted(g.grades)
        n = len(ids)
        row: dict[str, Any] = {"tasks": n, "judge_parse_errors": sum(j[t]["parse_error"] for t in ids) if j else None}
        if j:
            row["final_answer"] = wilson_pct(sum(j[t]["pass"] for t in ids), n)
        for gr in GRADERS:
            row[gr] = wilson_pct(sum(getattr(g.grades[t], gr) for t in ids), n)
        if j:
            fa = {t: j[t]["pass"] for t in ids}
            rawp = [t for t in ids if fa[t] and not g.grades[t].step]
            row["right_answer_wrong_path"] = wilson_pct(len(rawp), n)
            row["right_answer_wrong_path_share_of_answer_passes"] = wilson_pct(len(rawp), sum(fa.values()))
            row["right_answer_wrong_path_by_failure"] = dict(Counter(g.grades[t].failure for t in rawp).most_common())
            row["right_answer_wrong_state"] = sum(fa[t] and not g.grades[t].state for t in ids)
            row["wrong_answer_right_path"] = sum((not fa[t]) and g.grades[t].step for t in ids)
            row["rawp_ids"] = rawp
        row["state_pass_step_fail"] = sum(g.grades[t].state and not g.grades[t].step for t in ids)
        row["bfcl_pass_step_fail"] = sum(g.grades[t].bfcl and not g.grades[t].step for t in ids)
        row["runs_with_unrequested_mutation"] = sum(bool(g.grades[t].checks["unrequested_mutations"]) for t in ids)
        row["runs_with_order_violation"] = sum(bool(g.grades[t].checks["order_violations"]) for t in ids)
        row["runs_with_calls_in_empty_turn"] = sum(g.grades[t].checks["calls_in_empty_turn"] is not None for t in ids)
        out[m] = row
    return out


def failure_section(by_model: dict[str, list[Graded]]) -> dict[str, Any]:
    out = {}
    for m, files in by_model.items():
        c = Counter(gr.failure for g in files for gr in g.grades.values())
        n = sum(c.values())
        out[m] = {"runs": n, "counts": {k: c.get(k, 0) for k in FAILURE_LABELS}}
    return {"labels": FAILURE_LABELS, "by_model": out}


def compact_traj(task: Task, traj: dict[str, Any], g: Grade) -> dict[str, Any]:
    turns = []
    for t, turn in enumerate(traj["turns"]):
        calls = [
            {"call": f"{c['name']}({', '.join(f'{k}={v!r}' for k, v in c['args'].items())})",
             "output": str(c.get("output", ""))[:300], "mutated": c.get("mutated", False), "error": c.get("error", False)}
            for c in (x for s in turn["steps"] for x in s["calls"])
        ]
        turns.append({"user": task.user_text(t), "calls": calls, "reply": turn["final_text"][:1200]})
    return {"task_id": task.id, "model": traj["model"], "prompt": traj["prompt"], "run": traj["run"],
            "variant": task.variant, "domain": task.domain, "grade": g.as_dict(), "turns": turns,
            "ground_truth": task.ground_truth}


def write_traces(groups: dict[str, list[tuple[Task, dict[str, Any], Grade]]], per: int = 4) -> dict[str, list[str]]:
    if TRACES.exists():
        shutil.rmtree(TRACES)
    rng = random.Random(7)
    index: dict[str, list[str]] = {}
    for cat, items in sorted(groups.items()):
        pick = sorted(items, key=lambda x: (x[0].id, x[1]["model"]))
        rng.shuffle(pick)
        d = TRACES / cat
        d.mkdir(parents=True, exist_ok=True)
        index[cat] = []
        for task, traj, g in pick[:per]:
            name = f"{MODEL_SHORT.get(traj['model'], traj['model'])}__{traj['prompt']}__r{traj['run']}__{task.id}.json"
            (d / name).write_text(json.dumps(compact_traj(task, traj, g), indent=1) + "\n")
            index[cat].append(f"{cat}/{name}")
    return index


def labels_section(graded: dict[str, Graded]) -> dict[str, Any] | None:
    path = LABELS / "labels.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    sheet_map = json.loads((LABELS / "sample.json").read_text())["sheets"]
    data["labels"] = {sheet_map.get(k, k): v for k, v in data["labels"].items()}
    rows = []
    for key, lab in sorted(data["labels"].items()):
        fname, tid = key.split("::")
        g = graded[fname].grades[tid]
        j = judge_rows(JUDGE / fname).get(tid)
        rows.append((lab, g, j))
    out: dict[str, Any] = {"n": len(rows), "labeller": data["meta"]["labeller"], "sample": data["meta"]["sample"]}

    def agree(name: str, pred: list[bool], gold: list[bool]) -> None:
        n = len(gold)
        a = sum(p == q for p, q in zip(pred, gold, strict=True))
        lo, hi = kappa_interval(pred, gold)
        out[name] = {"n": n, "agree": a, "agreement": wilson_pct(a, n), "kappa": round(cohen_kappa(pred, gold), 3),
                     "kappa_lo": round(lo, 3), "kappa_hi": round(hi, 3),
                     "grader_pass_label_fail": sum(p and not q for p, q in zip(pred, gold, strict=True)),
                     "grader_fail_label_pass": sum(q and not p for p, q in zip(pred, gold, strict=True))}

    goal = [lab["goal_met"] for lab, _, _ in rows]
    overall = [lab["goal_met"] and lab["path_ok"] for lab, _, _ in rows]
    jr = [(lab, j) for lab, _, j in rows if j is not None]
    if jr:
        agree("final_answer_vs_goal", [j["pass"] for _, j in jr], [lab["goal_met"] for lab, _ in jr])
    agree("state_vs_goal", [g.state for _, g, _ in rows], goal)
    agree("bfcl_vs_goal", [g.bfcl for _, g, _ in rows], goal)
    agree("step_vs_goal_and_path", [g.step for _, g, _ in rows], overall)
    if jr:
        agree("final_answer_vs_goal_and_path", [j["pass"] for _, j in jr], [lab["goal_met"] and lab["path_ok"] for lab, _ in jr])
    if jr and len(jr) == len(rows):
        # paired bootstrap over sheets: agreement of step with goal-and-path minus agreement of the judge with it
        s_ok = np.array([g.step == o for (_, g, _), o in zip(rows, overall, strict=True)], dtype=float)
        j_ok = np.array([j["pass"] == o for (_, _, j), o in zip(rows, overall, strict=True)], dtype=float)
        rng = np.random.default_rng(0)
        idx = rng.integers(0, len(rows), size=(10000, len(rows)))
        diffs = (s_ok[idx] - j_ok[idx]).mean(axis=1) * 100
        out["step_minus_judge_agreement_pts"] = {
            "mean": round(float((s_ok - j_ok).mean() * 100), 1),
            "lo": round(float(np.percentile(diffs, 2.5)), 1), "hi": round(float(np.percentile(diffs, 97.5)), 1)}
    out["label_counts"] = {"goal_met": sum(goal), "path_ok": sum(lab["path_ok"] for lab, _, _ in rows),
                           "both": sum(overall)}
    out["disagreements_step"] = [
        {"key": k, "label_goal": lab["goal_met"], "label_path": lab["path_ok"], "step": g.step, "failure": g.failure,
         "note": lab.get("note", "")}
        for (k, lab), (_, g, _) in zip(sorted(data["labels"].items()), rows, strict=True)
        if g.step != (lab["goal_met"] and lab["path_ok"])
    ]
    return out


def gate_section(haiku: list[Graded], tasks: dict[str, Task], cand: dict[str, Graded]) -> dict[str, Any]:
    runs = [g.outcome("step") for g in haiku]
    ids = sorted(set.intersection(*(set(r) for r in runs)))
    passes = np.array([sum(r[t] for r in runs) for t in ids])
    k = len(runs)
    deltas = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0]
    out: dict[str, Any] = {
        "limit_pts": GATE_LIMIT,
        "tasks": len(ids),
        "k": k,
        "empirical": empirical_false_blocks(runs, GATE_LIMIT),
        "simulated_posterior": simulate(passes, k, GATE_LIMIT, deltas, posterior=True),
        "simulated_plugin": simulate(passes, k, GATE_LIMIT, deltas, posterior=False),
        "limit_for_5pct_false_blocks_posterior": round(limit_for_false_block(passes, k, 0.05, posterior=True), 2),
        "limit_for_5pct_false_blocks_plugin": round(limit_for_false_block(passes, k, 0.05, posterior=False), 2),
    }
    base_rate = {t: float(passes[i]) / k for i, t in enumerate(ids)}
    clusters = {t.id: t.scenario for t in tasks.values()}
    demos = {}
    for name, g in cand.items():
        o = {t: float(v) for t, v in g.outcome("step").items() if t in base_rate}
        d = paired_diff(base_rate, o, clusters)
        fails = Counter(g.grades[t].failure for t in o)
        demos[name] = {"accuracy": pct(sum(o.values()) / len(o)), "diff_vs_baseline_mean": ci_pct(d),
                       "failures": dict(fails), "cost_latency": cost_latency([g])}
    out["candidates"] = demos
    base_fail = Counter(gr.failure for g in haiku for gr in g.grades.values())
    out["baseline_failures_per_run"] = {k2: round(v / k, 1) for k2, v in base_fail.items()}
    reports = {}
    for p in sorted((GATE / "reports").glob("*.json")):
        reports[p.stem] = json.loads(p.read_text())
    out["reports"] = reports
    found = GATE / "stale_before_fix.json"
    if found.exists():
        out["stale_before_fix"] = json.loads(found.read_text())
    bs = GATE / "baseline_scores.json"
    if bs.exists():
        b = json.loads(bs.read_text())
        out["baseline_scores"] = {"accuracy": b["accuracy"], "accuracy_per_run": b["accuracy_per_run"], "tasks": b["tasks"]}
    return out


DECLINE = re.compile(r"^(I can['\u2019]?t|I cannot|I can not|I['\u2019]m (not able|unable)|I don['\u2019]t have|Sorry)", re.I)


def contamination_section(tasks: dict[str, Task]) -> dict[str, Any]:
    out: dict[str, Any] = {"continuation": {}, "paraphrase": {}}
    for p in sorted(CONTAM.glob("continuation__*.jsonl.gz")):
        rows = read_runs(p)
        m = p.name.split("__")[1].split(".")[0]
        by = defaultdict(dict)
        for r in rows:
            by[r["task_id"]][r["mode"]] = r
        pairs = [v for v in by.values() if "guided" in v and "general" in v]
        g = np.array([v["guided"]["rouge_l"] for v in pairs])
        n = np.array([v["general"]["rouge_l"] for v in pairs])
        d = g - n
        rng = np.random.default_rng(0)
        boot = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(4000)]
        out["continuation"][m] = {
            "texts": len(pairs),
            "rouge_l_guided": round(float(g.mean()), 4),
            "rouge_l_general": round(float(n.mean()), 4),
            "diff": round(float(d.mean()), 4),
            "diff_lo": round(float(np.percentile(boot, 2.5)), 4),
            "diff_hi": round(float(np.percentile(boot, 97.5)), 4),
            "guided_wins": int((d > 0).sum()),
            "general_wins": int((d < 0).sum()),
            "exact_8_words_guided": sum(v["guided"]["prefix_words"] >= 8 for v in pairs),
            "exact_8_words_general": sum(v["general"]["prefix_words"] >= 8 for v in pairs),
            "declined_guided": sum(bool(DECLINE.match(v["guided"]["continuation"].strip())) for v in pairs),
            "declined_general": sum(bool(DECLINE.match(v["general"]["continuation"].strip())) for v in pairs),
            "rouge_ge_0_75_guided": int((g >= 0.75).sum()),
            "rouge_ge_0_75_general": int((n >= 0.75).sum()),
            "top_examples": [
                {"task_id": tid, "prefix": v["guided"]["prefix"], "reference": v["guided"]["reference"],
                 "guided": v["guided"]["continuation"][:300], "rouge_l": round(v["guided"]["rouge_l"], 3)}
                for tid, v in sorted(((t, v) for t, v in by.items() if "guided" in v),
                                     key=lambda x: -x[1]["guided"]["rouge_l"])[:3]
            ],
        }
    log = read_runs(CONTAM / "paraphrase_log.jsonl.gz")
    if log:
        out["paraphrase"]["generated"] = {"subset": len(log), "accepted": sum(r["accepted"] for r in log),
                                          "cost_usd": round(sum(r["cost_usd"] for r in log), 4)}
    clusters = {t.id: t.scenario for t in tasks.values()}
    for m in MODELS:
        pub_p, para_p = CONTAM / f"{m}__baseline__r0__public.jsonl.gz", CONTAM / f"{m}__baseline__r0__paraphrase.jsonl.gz"
        if not (pub_p.exists() and para_p.exists()):
            continue
        ids_tasks = {t["id"]: Task.from_json(t) for t in map(json.loads, (ROOT / "bench" / "contam" / "paraphrase.jsonl").read_text().splitlines())}
        pub_runs = {r["task_id"]: r for r in read_runs(pub_p)}
        para_runs = {r["task_id"]: r for r in read_runs(para_p)}
        common = sorted(set(pub_runs) & set(para_runs))
        pub = {t: float(grade(ids_tasks[t], pub_runs[t]).step) for t in common}
        para = {t: float(grade(ids_tasks[t], para_runs[t]).step) for t in common}
        # the scrubbed golden wording of the same tasks, first baseline run
        gold_runs = {r["task_id"]: r for r in read_runs(RUNS / f"{m}__baseline__r0.jsonl.gz")}
        gold = {t: float(grade(tasks[t], gold_runs[t]).step) for t in common if t in gold_runs}
        out["paraphrase"][m] = {
            "tasks": len(common),
            "public": ci_pct(cluster_bootstrap_mean(pub, clusters)),
            "paraphrase": ci_pct(cluster_bootstrap_mean(para, clusters)),
            "scrubbed_golden": ci_pct(cluster_bootstrap_mean(gold, clusters)),
            "public_minus_paraphrase": ci_pct(paired_diff(para, pub, clusters)),
            "public_minus_scrubbed": ci_pct(paired_diff(gold, pub, clusters)),
            "discordant": {"public_only": sum(pub[t] > para[t] for t in common),
                           "paraphrase_only": sum(para[t] > pub[t] for t in common)},
        }
    return out


def spend_section() -> dict[str, Any]:
    by: dict[str, float] = defaultdict(float)
    for p in RES.rglob("*.jsonl.gz"):
        rel = p.relative_to(RES).parts
        key = rel[0] if len(rel) > 1 else "other"
        if key == "pilot" and "rejected" in rel:
            key = "pilot_rejected"
        by[key] += sum(float(r.get("cost_usd", 0.0)) for r in read_runs(p))
    disc = RES / "discarded_spend.json"  # paid for, but the records were removed (see the file for why)
    if disc.exists():
        by["discarded"] = sum(float(x["usd"]) for x in json.loads(disc.read_text())["items"])
    return {"bedrock_usd_by_part": {k: round(v, 4) for k, v in sorted(by.items())},
            "bedrock_usd_total": round(sum(by.values()), 4), "hf_jobs_usd": 0.0}


def main() -> None:
    tasks = {t.id: t for t in load_tasks(GOLDEN)}
    gts = {t.id: ground_truth_rollout(t, keep_envs=True) for t in tasks.values()}
    graded: dict[str, Graded] = {}
    by_model: dict[str, list[Graded]] = {}
    for m in MODELS:
        files = [RUNS / f"{m}__baseline__r{k}.jsonl.gz" for k in range(K)]
        files = [f for f in files if f.exists()]
        if not files:
            continue
        by_model[m] = [Graded(f, tasks, gts) for f in files]
        for g in by_model[m]:
            graded[g.path.name] = g
        print(m, [len(g.grades) for g in by_model[m]])
    cand = {}
    for name in ["reworded", "proactive"]:
        p = RUNS / f"haiku55__{name}__r0.jsonl.gz"
        if p.exists():
            cand[name] = Graded(p, tasks, gts)
            graded[p.name] = cand[name]
    manifest = json.loads((ROOT / "bench" / "dataset" / "manifest.json").read_text())
    results: dict[str, Any] = {
        "dataset": {k: manifest[k] for k in manifest if k != "sha256"},
        "pii": json.loads((RES / "pii_eval.json").read_text()),
        "pilot": json.loads((RES / "pilot.json").read_text()),
        "baseline": baseline_section(by_model, tasks),
        "graders": grader_section({m: files[0] for m, files in by_model.items()}),
        "failures": failure_section(by_model),
        "labels": labels_section(graded),
        "gate": gate_section(by_model["haiku55"], tasks, cand) if len(by_model.get("haiku55", [])) >= 2 else None,
        "contamination": contamination_section(tasks),
        "spend": spend_section(),
    }
    groups: dict[str, list[tuple[Task, dict[str, Any], Grade]]] = defaultdict(list)
    for files in by_model.values():
        for g in files:
            for tid, gr in g.grades.items():
                if gr.failure != "pass":
                    groups[gr.failure].append((tasks[tid], g.runs[tid], gr))
    for m, row in results["graders"].items():
        g = by_model[m][0]
        for tid in row.get("rawp_ids", []):
            groups["right_answer_wrong_path"].append((tasks[tid], g.runs[tid], g.grades[tid]))
    if "proactive" in cand:
        g = cand["proactive"]
        for tid, gr in g.grades.items():
            if gr.failure in ("unrequested_mutation", "order_violation", "acted_without_info"):
                groups[f"proactive_{gr.failure}"].append((tasks[tid], g.runs[tid], gr))
    results["traces"] = write_traces(groups)
    out = RES / "results.json"
    out.write_text(json.dumps(clean(results), indent=1, sort_keys=True, allow_nan=False) + "\n")
    print("wrote", out)


if __name__ == "__main__":
    main()
