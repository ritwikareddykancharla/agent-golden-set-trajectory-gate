"""Loading BFCL multi-turn entries as tasks, and stratified sampling with a fixed seed."""

from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from .task import Task

VARIANTS = ["base", "miss_func", "miss_param", "long_context"]


def difficulty(n_gt_calls: int) -> str:
    if n_gt_calls <= 4:
        return "easy"
    if n_gt_calls <= 7:
        return "medium"
    return "hard"


def load_bfcl(raw_dir: Path) -> list[Task]:
    tasks: list[Task] = []
    for v in VARIANTS:
        gts = {}
        for line in (raw_dir / "possible_answer" / f"BFCL_v4_multi_turn_{v}.json").read_text().splitlines():
            if line.strip():
                g = json.loads(line)
                gts[g["id"]] = g["ground_truth"]
        for line in (raw_dir / f"BFCL_v4_multi_turn_{v}.json").read_text().splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            turns: list[str | None] = []
            for msgs in e["question"]:
                user = [m["content"] for m in msgs if m["role"] == "user"]
                turns.append("\n".join(user) if user else None)
            gt = gts[e["id"]]
            n_calls = sum(len(t) for t in gt)
            classes = list(e["involved_classes"])
            tasks.append(
                Task(
                    id=e["id"],
                    scenario=e["id"].rsplit("_", 1)[1],
                    variant=v,
                    domain="+".join(sorted(classes)),
                    difficulty=difficulty(n_calls),
                    turns=turns,
                    holdout={str(k): list(fs) for k, fs in e.get("missed_function", {}).items()},
                    involved_classes=classes,
                    initial_config=e["initial_config"],
                    ground_truth=gt,
                    source={"dataset": "BFCL v4 multi-turn (same tasks as v3)", "id": e["id"]},
                )
            )
    return tasks


def stratified_sample(tasks: list[Task], n: int, seed: int) -> list[Task]:
    """Equal share per variant; inside a variant, proportional allocation over
    (domain, difficulty) strata by largest remainder; uniform draw inside a stratum."""
    rng = random.Random(seed)
    by_variant: dict[str, list[Task]] = defaultdict(list)
    for t in tasks:
        by_variant[t.variant].append(t)
    per_variant = {v: n // len(by_variant) for v in by_variant}
    for v in sorted(by_variant)[: n - sum(per_variant.values())]:
        per_variant[v] += 1
    chosen: list[Task] = []
    for v in sorted(by_variant):
        pool = by_variant[v]
        strata: dict[tuple[str, str], list[Task]] = defaultdict(list)
        for t in pool:
            strata[(t.domain, t.difficulty)].append(t)
        target = per_variant[v]
        exact = {k: target * len(ts) / len(pool) for k, ts in strata.items()}
        alloc = {k: int(x) for k, x in exact.items()}
        rest = target - sum(alloc.values())
        order = sorted(exact, key=lambda k: (-(exact[k] - alloc[k]), k))
        for k in order[:rest]:
            alloc[k] += 1
        for k in sorted(strata):
            members = sorted(strata[k], key=lambda t: t.id)
            chosen.extend(rng.sample(members, min(alloc[k], len(members))))
    return sorted(chosen, key=lambda t: (VARIANTS.index(t.variant), int(t.scenario)))


def strata_table(tasks: list[Task]) -> dict[str, dict[str, int]]:
    return {
        "variant": dict(Counter(t.variant for t in tasks)),
        "difficulty": dict(Counter(t.difficulty for t in tasks)),
        "domain": dict(Counter(t.domain for t in tasks).most_common()),
    }
