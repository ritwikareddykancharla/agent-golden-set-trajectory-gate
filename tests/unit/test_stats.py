import numpy as np

from trajgate.gatestats import empirical_false_blocks, simulate
from trajgate.stats import cluster_bootstrap_mean, cohen_kappa, wilson


def test_wilson_bounds():
    lo, hi = wilson(5, 10)
    assert 0.2 < lo < 0.5 < hi < 0.8
    assert wilson(0, 0) == (0.0, 0.0)


def test_cluster_bootstrap_widens_with_clustering():
    vals = {f"t{i}": float(i % 2) for i in range(40)}
    flat = cluster_bootstrap_mean(vals, {t: t for t in vals})
    clustered = cluster_bootstrap_mean(vals, {t: str(int(t[1:]) % 2) for t in vals})
    assert flat[0] == clustered[0] == 0.5
    assert (clustered[2] - clustered[1]) > (flat[2] - flat[1])


def test_kappa():
    assert cohen_kappa([True, False, True, False], [True, False, True, False]) == 1.0
    assert abs(cohen_kappa([True, True, False, False], [True, False, True, False])) < 1e-9


def test_gate_noise_simulation():
    passes = np.array([3] * 400 + [0] * 50 + [1] * 25 + [2] * 25)
    null = simulate(passes, 3, 2.0, [5.0], n_sim=2000, posterior=False)
    assert null["false_block_rate"] < 0.05
    assert null["power"]["5"] > 0.9
    runs = [{"a": True, "b": False}, {"a": True, "b": True}, {"a": True, "b": False}]
    e = empirical_false_blocks(runs, 2.0)
    assert e["accuracy_per_run"] == [50.0, 100.0, 50.0] and e["pairs"] == 6
