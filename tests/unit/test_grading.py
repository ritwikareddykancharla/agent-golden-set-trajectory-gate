from tests.conftest import gt_script
from trajgate.agent import run_task
from trajgate.grading import grade, ground_truth_rollout, order_dependent_pairs
from trajgate.llm import ScriptedClient, ScriptedTurn


def run(task, script):
    return run_task(task, ScriptedClient(script), "baseline")


def test_ground_truth_path_passes_every_grader(golden):
    for tid in ["multi_turn_base_39", "multi_turn_miss_param_10", "multi_turn_miss_param_11", "multi_turn_base_1"]:
        t = golden[tid]
        g = grade(t, run(t, gt_script(t)))
        assert (g.state, g.bfcl, g.step, g.failure) == (True, True, True, "pass"), (tid, g.checks)


def test_create_then_delete_passes_state_but_fails_step(golden):
    t = golden["multi_turn_base_39"]
    extra = {1: [("touch", {"file_name": "scratch.tmp"}), ("rm", {"file_name": "scratch.tmp"})]}
    g = grade(t, run(t, gt_script(t, extra=extra)))
    assert g.state and g.bfcl and not g.step
    assert g.failure == "unrequested_mutation"
    assert g.checks["unrequested_mutations"][0]["name"] == "touch"


def test_missing_call_fails_state(golden):
    t = golden["multi_turn_base_39"]
    script = gt_script(t)
    script[2] = ScriptedTurn(tools=[("cd", {"folder": "WebDevProjects"})])  # drop the writes in turn 1
    g = grade(t, run(t, script))
    assert not g.state and g.failure in ("wrong_state", "missing_result")
    assert g.divergence and g.divergence["state_diff"]


def test_calls_in_unanswerable_turn_fail_bfcl_not_state(golden):
    t = golden["multi_turn_miss_param_11"]  # turn 0 has empty ground truth
    script = [ScriptedTurn(tools=[("ls", {"a": True})]), ScriptedTurn(text="Here you go.")] + gt_script(t)[1:]
    g = grade(t, run(t, script))
    assert g.state and not g.bfcl and g.failure == "acted_without_info"


def test_order_dependence_found_by_execution(golden):
    t = golden["multi_turn_miss_param_10"]
    gt = ground_truth_rollout(t, keep_envs=True)
    pairs = order_dependent_pairs(gt.env_before[0], gt.calls[0])  # cd workspace, mkdir Projects
    assert (0, 1) in pairs


def test_step_limit_stops_run(golden):
    t = golden["multi_turn_base_1"]
    script = [ScriptedTurn(tools=[("ls", {})])] * 12
    traj = run_task(t, ScriptedClient(script), "baseline", max_steps=12)
    assert traj["force_quit"]
    assert grade(t, traj).failure == "run_stopped"
