from fastapi.testclient import TestClient

from tests.conftest import gt_script
from trajgate.agent import run_task
from trajgate.api import create_app
from trajgate.env import Environment, parse_call
from trajgate.llm import ScriptedClient


def client() -> TestClient:
    return TestClient(create_app())


def gt_turns(task):
    env = Environment(task.initial_config, task.involved_classes, task.long_context)
    out = []
    for calls in task.ground_truth:
        parsed = [parse_call(c, env) for c in calls]
        out.append({"calls": [{"name": c.name, "args": dict(c.args)} for c in parsed], "final_text": "Done."})
    return out


def test_task_listing_and_detail():
    c = client()
    r = c.get("/v1/tasks", params={"variant": "base"})
    assert r.status_code == 200 and r.json()["count"] == 125
    d = c.get("/v1/tasks/multi_turn_base_39").json()
    assert len(d["turns"]) == len(d["ground_truth"])
    assert c.get("/v1/tasks/nope").status_code == 404


def test_grade_ground_truth_and_an_extra_mutation(golden):
    c = client()
    t = golden["multi_turn_base_39"]
    turns = gt_turns(t)
    ok = c.post("/v1/grade", json={"task_id": t.id, "turns": turns}).json()
    assert ok["step_pass"] and ok["failure"] == "pass"
    turns[1]["calls"] += [
        {"name": "touch", "args": {"file_name": "x.tmp"}},
        {"name": "rm", "args": {"file_name": "x.tmp"}},
    ]
    bad = c.post("/v1/grade", json={"task_id": t.id, "turns": turns}).json()
    assert bad["state_pass"] and not bad["step_pass"] and bad["failure"] == "unrequested_mutation"


def test_gate_replay_detects_a_stale_recording(golden):
    t = golden["multi_turn_base_39"]
    rec = run_task(t, ScriptedClient(gt_script(t), model="scripted"), "baseline")
    c = client()
    same = c.post("/v1/gate/replay", json={"prompt": "baseline", "recordings": [rec]}).json()
    assert same["stale"] == 0 and same["results"][0]["pass"]
    other = c.post("/v1/gate/replay", json={"prompt": "proactive", "recordings": [rec]}).json()
    assert other["stale"] == 1


def test_ui_served():
    c = client()
    assert c.get("/").status_code == 200
    assert c.get("/healthz").json()["tasks"] == 500
