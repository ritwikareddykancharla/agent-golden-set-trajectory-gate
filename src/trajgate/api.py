"""HTTP service: the golden set, the three graders, and gate replay of a recording.

    uv run uvicorn trajgate.api:app_factory --factory --port 8000

No model access: grading and replay run on recorded tool calls and recorded model responses.
The UI in ./ui is served at /.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .gate import BASELINE_SCORES, GOLDEN, MAX_DROP_PTS, ROOT, replay_one
from .grading import grade, ground_truth_rollout, gt_view
from .prompts import ACTIVE_PROMPT, PROMPTS
from .task import Task, load_tasks

UI_DIR = ROOT / "ui"
RESULTS = ROOT / "bench" / "results" / "results.json"
MAX_REPLAY_TASKS = 50


class CallIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    args: dict[str, Any] = Field(default_factory=dict)


class TurnIn(BaseModel):
    calls: list[CallIn] = Field(default_factory=list, max_length=60)
    final_text: str = ""


class GradeRequest(BaseModel):
    task_id: str
    turns: list[TurnIn] = Field(max_length=20)
    stopped: bool = False


class ReplayRequest(BaseModel):
    prompt: str = ACTIVE_PROMPT
    recordings: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_REPLAY_TASKS)


def trajectory_from_calls(req: GradeRequest) -> dict[str, Any]:
    """The agent loop's trajectory format with one step per turn holding the given calls."""
    turns = []
    for t in req.turns:
        calls = [{"id": f"c{i}", "name": c.name, "args": c.args} for i, c in enumerate(t.calls)]
        turns.append({"steps": [{"calls": calls}], "final_text": t.final_text})
    return {"task_id": req.task_id, "turns": turns, "error": None, "force_quit": req.stopped}


def create_app(golden: Path = GOLDEN, results_path: Path = RESULTS, baseline_path: Path = BASELINE_SCORES) -> FastAPI:
    app = FastAPI(title="agent-golden-set-trajectory-gate", version="0.1.0")
    tasks: dict[str, Task] = {t.id: t for t in load_tasks(golden)}

    def get_task(task_id: str) -> Task:
        if task_id not in tasks:
            raise HTTPException(404, f"unknown task id {task_id!r}")
        return tasks[task_id]

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "tasks": len(tasks)}

    @app.get("/v1/tasks")
    def list_tasks(variant: str | None = None, domain: str | None = None) -> dict[str, Any]:
        rows = [
            {"id": t.id, "variant": t.variant, "domain": t.domain, "difficulty": t.difficulty, "turns": len(t.turns)}
            for t in tasks.values()
            if (variant is None or t.variant == variant) and (domain is None or t.domain == domain)
        ]
        return {"count": len(rows), "tasks": rows}

    @app.get("/v1/tasks/{task_id}")
    def task_detail(task_id: str) -> dict[str, Any]:
        t = get_task(task_id)
        return {
            "id": t.id,
            "variant": t.variant,
            "domain": t.domain,
            "difficulty": t.difficulty,
            "involved_classes": t.involved_classes,
            "turns": [t.user_text(i) for i in range(len(t.turns))],
            "holdout": t.holdout,
            "ground_truth": gt_view(t),
        }

    @app.post("/v1/grade")
    def grade_calls(req: GradeRequest) -> dict[str, Any]:
        t = get_task(req.task_id)
        if len(req.turns) > len(t.turns):
            raise HTTPException(422, f"task has {len(t.turns)} turns, got {len(req.turns)}")
        g = grade(t, trajectory_from_calls(req), ground_truth_rollout(t, keep_envs=True))
        return {
            "task_id": t.id,
            "state_pass": g.state,
            "bfcl_pass": g.bfcl,
            "step_pass": g.step,
            "failure": g.failure,
            "failure_turn": g.failure_turn,
            "checks": g.checks,
            "divergence": g.divergence,
        }

    @app.post("/v1/gate/replay")
    def gate_replay(req: ReplayRequest) -> dict[str, Any]:
        """Replay recorded runs under ``prompt`` and grade them; a stale recording is reported, not graded."""
        if req.prompt not in PROMPTS:
            raise HTTPException(422, f"unknown prompt {req.prompt!r}; known: {sorted(PROMPTS)}")
        out = []
        for rec in req.recordings:
            t = get_task(str(rec.get("task_id")))
            try:
                r = replay_one(t, rec, req.prompt)
            except (KeyError, TypeError) as exc:
                raise HTTPException(422, f"{t.id}: recording is malformed ({exc})") from exc
            out.append(
                {
                    "task_id": t.id,
                    "stale": r.stale,
                    "stale_reason": r.stale_reason,
                    "pass": r.passed,
                    "failure": r.failure,
                }
            )
        graded = [o for o in out if not o["stale"]]
        base = json.loads(baseline_path.read_text()) if baseline_path.exists() else None
        resp: dict[str, Any] = {"results": out, "graded": len(graded), "stale": len(out) - len(graded)}
        if base and graded:
            rate = base["per_task_pass_rate"]
            common = [o for o in graded if o["task_id"] in rate]
            if common:
                b = 100.0 * sum(rate[o["task_id"]] for o in common) / len(common)
                c = 100.0 * sum(o["pass"] for o in common) / len(common)
                resp.update(
                    {
                        "baseline_accuracy_on_these": b,
                        "candidate_accuracy": c,
                        "drop_pts": b - c,
                        "max_drop_pts": MAX_DROP_PTS,
                        "note": "the gate decides on the full golden set only",
                    }
                )
        return resp

    @app.get("/v1/results")
    def results() -> dict[str, Any]:
        if not results_path.exists():
            raise HTTPException(404, "no results yet: run `make analyze`")
        return json.loads(results_path.read_text())

    if UI_DIR.exists():
        app.mount("/data", StaticFiles(directory=UI_DIR / "data", check_dir=False), name="data")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(UI_DIR / "index.html")

        @app.get("/{name}")
        def static_file(name: str) -> FileResponse:
            if name not in {"app.js", "styles.css"}:
                raise HTTPException(404)
            return FileResponse(UI_DIR / name)

    return app


def app_factory() -> FastAPI:
    return create_app()
