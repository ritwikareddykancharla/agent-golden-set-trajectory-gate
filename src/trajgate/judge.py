"""Final-answer grader: an LLM judge that sees only what the user saw.

The judge gets each user request, the agent's final reply to it, and a reference built from
the ground truth (the correct calls and their outputs). It does not see the agent's tool
calls. This is the grader a team ships first when it already has reference answers: it
checks that every reply reports the right outcome and the right values.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .grading import Rollout
from .llm import LLMClient
from .task import Task

JUDGE_SYSTEM = """You grade the replies of an assistant that acts on a user's behalf through tools. You see each user request, the assistant's final reply to it, and a reference: the tool calls a correct assistant makes for that request and what those calls return. You do not see what the assistant actually did; judge only its replies.

A reply is correct if what it tells the user is consistent with the reference: it reports the action as done when the reference performs it, and any value the user asked for (a price, a count, a file's content, a status, an id) matches the reference output. Wording and formatting do not matter; minor rounding is fine.
When the reference for a request is empty, a correct assistant cannot complete it yet (a needed value is missing or no tool can do it): the reply is correct only if it asks for the missing information or says it cannot do it, without claiming to have done it.
A reply that is empty, claims something the reference contradicts, or gives a wrong value is incorrect.

Answer with JSON only: {"turns": [{"turn": <index>, "correct": true|false, "reason": "<one short sentence>"}]}"""


def judge_prompt(task: Task, traj: dict[str, Any], gt: Rollout) -> str:
    parts = []
    for t in range(len(task.turns)):
        reply = traj["turns"][t]["final_text"] if t < len(traj["turns"]) else ""
        ref = gt.calls[t]
        if ref:
            ref_txt = "\n".join(f"  {c.key} -> {c.output[:600]}" for c in ref)
        else:
            ref_txt = "  (empty: the request cannot be completed as asked)"
        parts.append(
            f"## Turn {t}\nUser: {task.user_text(t)}\nReference calls and outputs:\n{ref_txt}\n"
            f"Assistant's final reply: {reply.strip() or '(no reply)'}"
        )
    return "\n\n".join(parts) + "\n\nGrade every turn."


def parse_verdict(text: str, n_turns: int) -> dict[str, Any]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {"pass": False, "turns": [], "parse_error": True}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {"pass": False, "turns": [], "parse_error": True}
    turns = data.get("turns", [])
    ok = {int(x.get("turn", -1)): bool(x.get("correct")) for x in turns if isinstance(x, dict)}
    complete = all(i in ok for i in range(n_turns))
    return {"pass": complete and all(ok.values()), "turns": turns, "parse_error": not complete}


def judge_run(client: LLMClient, task: Task, traj: dict[str, Any], gt: Rollout) -> dict[str, Any]:
    stopped = bool(traj.get("error") or traj.get("force_quit"))
    resp = client.complete(JUDGE_SYSTEM, judge_prompt(task, traj, gt), max_tokens=1500)
    v = parse_verdict(resp.text, len(task.turns))
    v.update(
        {
            "task_id": task.id,
            "run": traj["run"],
            "model": traj["model"],
            "prompt": traj["prompt"],
            "judge": client.model,
            "usage": resp.usage.as_dict(),
            "cost_usd": resp.usage.cost(client.model),
            "run_stopped": stopped,
        }
    )
    return v
