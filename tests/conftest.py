from __future__ import annotations

from pathlib import Path

import pytest

from trajgate.env import Environment, parse_call
from trajgate.llm import ScriptedTurn
from trajgate.task import Task, load_tasks

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def golden() -> dict[str, Task]:
    return {t.id: t for t in load_tasks(ROOT / "bench" / "dataset" / "golden.jsonl")}


def gt_script(task: Task, extra: dict[int, list[tuple[str, dict]]] | None = None,
              reorder: set[int] | None = None) -> list[ScriptedTurn]:
    """Scripted replies that make exactly the ground-truth calls, one model call per turn.
    ``extra`` appends calls to a turn; ``reorder`` reverses a turn's calls."""
    env = Environment(task.initial_config, task.involved_classes, task.long_context)
    script: list[ScriptedTurn] = []
    for t, calls in enumerate(task.ground_truth):
        parsed = [parse_call(c, env) for c in calls]
        tools = [(c.name, dict(c.args)) for c in parsed]
        if reorder and t in reorder:
            tools = list(reversed(tools))
        tools += (extra or {}).get(t, [])
        if tools:
            script.append(ScriptedTurn(tools=tools))
        script.append(ScriptedTurn(text="Done." if calls else "Which value should I use?"))
    return script
