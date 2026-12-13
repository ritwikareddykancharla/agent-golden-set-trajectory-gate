"""Build the golden set: load BFCL multi-turn, sample 500 tasks, scrub PII, check that every
task still executes, write bench/dataset/golden.jsonl and a manifest.

    uv run python -m bench.build_dataset

Deterministic: the sample seed is fixed and surrogates are derived from a hash of the text.
The surrogate map itself is not written anywhere.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from trajgate.grading import ground_truth_rollout, order_dependent_pairs
from trajgate.pii import Detector, api_vocabulary, scrub_task
from trajgate.sampling import load_bfcl, strata_table, stratified_sample

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "bfcl"
OUT = ROOT / "bench" / "dataset"
SEED = 20261213
N = 500


def main() -> None:
    all_tasks = load_bfcl(RAW)
    sample = stratified_sample(all_tasks, N, SEED)
    det = Detector(allow_list=api_vocabulary(), credentials=True)
    golden = []
    cats: Counter[str] = Counter()
    rejected: Counter[str] = Counter()
    changed = 0
    not_exec = []
    for t in sample:
        s, rep = scrub_task(t, det)
        golden.append(s)
        changed += bool(rep.mapping)
        for d in rep.detections:
            cats[d["category"]] += 1
        for r in rep.rejected:
            rejected[r["reason"].split(":")[0]] += 1
        if not rep.executable:
            not_exec.append(t.id)
    # ground-truth facts per task
    n_calls = n_mut = n_pairs = n_dep = 0
    for t in golden:
        r = ground_truth_rollout(t, keep_envs=True)
        for k, row in enumerate(r.calls):
            n_calls += len(row)
            n_mut += sum(c.mutated for c in row)
            n_pairs += len(row) * (len(row) - 1) // 2
            n_dep += len(order_dependent_pairs(r.env_before[k], row))
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "golden.jsonl"
    with path.open("w") as f:
        for t in golden:
            f.write(json.dumps(t.to_json(), sort_keys=True) + "\n")
    manifest = {
        "source": "BFCL v4 multi-turn (base, miss_func, miss_param, long_context), gorilla@6ea5797",
        "population": len(all_tasks),
        "population_strata": strata_table(all_tasks),
        "n": len(golden),
        "seed": SEED,
        "strata": strata_table(golden),
        "scenarios": len({t.scenario for t in golden}),
        "turns": sum(len(t.turns) for t in golden),
        "ground_truth_calls": n_calls,
        "ground_truth_state_changing_calls": n_mut,
        "ground_truth_call_pairs_within_turn": n_pairs,
        "ground_truth_order_dependent_pairs": n_dep,
        "empty_ground_truth_turns": sum(1 for t in golden for g in t.ground_truth if not g),
        "pii": {
            "tasks_changed": changed,
            "detections_by_category": dict(cats),
            "surrogates_rejected_by_execution_check": dict(rejected),
            "tasks_left_unscrubbed_after_check": not_exec,
        },
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(json.dumps({k: manifest[k] for k in ("n", "scenarios", "turns", "ground_truth_calls", "pii")}, indent=1))


if __name__ == "__main__":
    main()
