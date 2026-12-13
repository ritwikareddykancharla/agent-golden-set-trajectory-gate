"""Intervals and agreement statistics.

Tasks are clustered: the golden set holds up to four variants of one BFCL scenario, so
bootstrap intervals resample scenarios (with all their tasks and repeats), not tasks.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence

import numpy as np

Z95 = 1.959963984540054


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + Z95**2 / n
    c = (p + Z95**2 / (2 * n)) / d
    h = Z95 * math.sqrt(p * (1 - p) / n + Z95**2 / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def cluster_bootstrap_mean(values: dict[str, float], clusters: dict[str, str], n_boot: int = 4000,
                           seed: int = 0) -> tuple[float, float, float]:
    """Mean of per-task values with a 95% percentile interval from resampling clusters.
    ``values``: task id -> value (already averaged over repeats); ``clusters``: task -> cluster."""
    by_c: dict[str, list[float]] = defaultdict(list)
    for t, v in values.items():
        by_c[clusters[t]].append(v)
    keys = sorted(by_c)
    sums = np.array([sum(by_c[k]) for k in keys])
    counts = np.array([len(by_c[k]) for k in keys])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(keys), size=(n_boot, len(keys)))
    boot = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    mean = float(sums.sum() / counts.sum())
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return mean, float(lo), float(hi)


def paired_diff(a: dict[str, float], b: dict[str, float], clusters: dict[str, str], n_boot: int = 4000,
                seed: int = 0) -> tuple[float, float, float]:
    """Mean of (b - a) over tasks present in both, with a cluster-bootstrap 95% interval."""
    common = sorted(set(a) & set(b))
    return cluster_bootstrap_mean({t: b[t] - a[t] for t in common}, clusters, n_boot, seed)


def cohen_kappa(x: Sequence[bool], y: Sequence[bool]) -> float:
    n = len(x)
    if n == 0:
        return float("nan")
    po = sum(a == b for a, b in zip(x, y, strict=True)) / n
    px, py = sum(x) / n, sum(y) / n
    pe = px * py + (1 - px) * (1 - py)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def kappa_interval(x: Sequence[bool], y: Sequence[bool], n_boot: int = 4000, seed: int = 0) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    xs, ys = np.array(x), np.array(y)
    n = len(xs)
    vals = []
    for _ in range(n_boot):
        i = rng.integers(0, n, n)
        k = cohen_kappa(list(xs[i]), list(ys[i]))
        if not math.isnan(k):
            vals.append(k)
    lo, hi = np.percentile(vals, [2.5, 97.5])
    return float(lo), float(hi)


def percentile(values: Sequence[float], q: float) -> float:
    return float(np.percentile(np.array(values), q)) if len(values) else float("nan")
