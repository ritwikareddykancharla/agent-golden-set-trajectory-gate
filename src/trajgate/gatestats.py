"""What the gate can and cannot detect, from repeated recordings of one configuration.

Inputs are per-task outcomes of k runs of the same configuration (pure run-to-run noise).
The gate compares one candidate run with the mean of the k baseline runs and blocks when
the candidate is more than ``limit`` points lower.

- Empirical false-block rate: each baseline run in turn plays the candidate against the mean
  of the other runs (leave one out), and every ordered pair of single runs is compared.
- Simulated false-block rate: per-task pass probabilities are drawn from a Beta(s + 1/2,
  k - s + 1/2) posterior (s passes of k), a fresh baseline of k runs and a fresh candidate run
  are drawn, and the gate is applied. This counts the noise in the committed baseline too.
- Power and minimum detectable drop: the same simulation with the candidate's per-task
  probabilities scaled down so that expected accuracy falls by ``delta`` points.
"""

from __future__ import annotations

from itertools import permutations

import numpy as np


def empirical_false_blocks(runs: list[dict[str, bool]], limit: float) -> dict[str, object]:
    tasks = sorted(set.intersection(*(set(r) for r in runs)))
    acc = [100.0 * sum(r[t] for t in tasks) / len(tasks) for r in runs]
    loo = []
    for i in range(len(runs)):
        others = [x for j, x in enumerate(runs) if j != i]
        ref = 100.0 * sum(sum(o[t] for o in others) / len(others) for t in tasks) / len(tasks)
        loo.append({"candidate_run": i, "drop_pts": ref - acc[i], "blocked": ref - acc[i] > limit})
    pairs = [{"baseline": i, "candidate": j, "drop_pts": acc[i] - acc[j]} for i, j in permutations(range(len(runs)), 2)]
    return {
        "accuracy_per_run": acc,
        "leave_one_out": loo,
        "leave_one_out_blocks": sum(x["blocked"] for x in loo),
        "pairs": len(pairs),
        "pair_blocks": sum(p["drop_pts"] > limit for p in pairs),
        "max_pair_drop_pts": max((p["drop_pts"] for p in pairs), default=0.0),
    }


def _posterior_p(passes: np.ndarray, k: int, rng: np.random.Generator, posterior: bool = True) -> np.ndarray:
    """Per-task pass probability. ``posterior``: a Jeffreys-posterior draw (wide for small k,
    so it overstates noise on tasks that always passed); otherwise the plug-in s/k (treats a
    task that passed every run as certain, so it understates noise)."""
    if not posterior:
        return passes / k
    return rng.beta(passes + 0.5, k - passes + 0.5)


def simulate(
    passes: np.ndarray, k: int, limit: float, deltas: list[float], n_sim: int = 20000, seed: int = 0,
    posterior: bool = True,
) -> dict[str, object]:
    """``passes``: per-task number of passing runs out of ``k``."""
    rng = np.random.default_rng(seed)
    n = len(passes)
    out: dict[float, float] = {}
    drops_null = None
    for delta in [0.0, *deltas]:
        blocks = 0
        drops = np.empty(n_sim)
        for s in range(n_sim):
            p = _posterior_p(passes, k, rng, posterior)
            base = rng.binomial(k, p).sum() / (k * n) * 100.0
            mean_p = p.mean()
            scale = max(0.0, 1.0 - (delta / 100.0) / mean_p) if mean_p > 0 else 1.0
            cand = rng.binomial(1, p * scale).sum() / n * 100.0
            drops[s] = base - cand
            blocks += drops[s] > limit
        out[delta] = blocks / n_sim
        if delta == 0.0:
            drops_null = drops
    mdd = next((d for d in sorted(deltas) if out[d] >= 0.8), None)
    power = {f"{d:g}": out[d] for d in deltas}
    assert drops_null is not None
    return {
        "tasks": n,
        "k": k,
        "task_probabilities": "jeffreys_posterior" if posterior else "plug_in",
        "limit_pts": limit,
        "false_block_rate": out[0.0],
        "null_drop_sd_pts": float(drops_null.std()),
        "null_drop_p95_pts": float(np.percentile(drops_null, 95)),
        "null_drop_p99_pts": float(np.percentile(drops_null, 99)),
        "power": power,
        "min_detectable_drop_80_pts": mdd,
        "flaky_tasks": int(((passes > 0) & (passes < k)).sum()),
    }


def limit_for_false_block(
    passes: np.ndarray, k: int, target: float, n_sim: int = 20000, seed: int = 1, posterior: bool = True
) -> float:
    """Smallest limit (points) whose simulated false-block rate is at most ``target``."""
    rng = np.random.default_rng(seed)
    n = len(passes)
    drops = np.empty(n_sim)
    for s in range(n_sim):
        p = _posterior_p(passes, k, rng, posterior)
        drops[s] = rng.binomial(k, p).sum() / (k * n) * 100.0 - rng.binomial(1, p).sum() / n * 100.0
    return float(np.percentile(drops, 100 * (1 - target)))
