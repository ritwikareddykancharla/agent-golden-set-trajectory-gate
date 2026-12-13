"""The agent under test: a plain tool-calling loop over Bedrock Converse.

One conversation per task. Each user turn runs until the model replies without a tool call,
or until ``max_steps`` model calls in that turn (then the run is stopped and fails, as BFCL
force-quits). Every model call, tool call, tool output and state change is recorded; the
record is also the cassette the CI gate replays.
"""

from __future__ import annotations

import copy
import time
from typing import Any

from .env import Call, Environment
from .llm import LLMClient, ReplayMismatch, Usage
from .prompts import PROMPTS
from .task import Task, available_tools, tool_specs

MAX_TOOL_OUTPUT_CHARS = 20_000
EMPTY_REPLY = "(empty reply)"


def run_task(
    task: Task, client: LLMClient, prompt_name: str, *, max_steps: int = 12, max_tokens: int = 2048, run_index: int = 0
) -> dict[str, Any]:
    system = PROMPTS[prompt_name]
    env = Environment(task.initial_config, task.involved_classes, task.long_context)
    messages: list[dict[str, Any]] = []
    total = Usage()
    turns: list[dict[str, Any]] = []
    t_start = time.perf_counter()
    model_ms = 0.0
    error: str | None = None
    force_quit = False

    for t in range(len(task.turns)):
        user_text = task.user_text(t)
        messages.append({"role": "user", "content": [{"text": user_text}]})
        tools = tool_specs(task, t)
        allowed = available_tools(task, t)
        turn_rec: dict[str, Any] = {"user": user_text, "steps": [], "final_text": ""}
        turns.append(turn_rec)
        for step in range(max_steps):
            try:
                resp = client.converse(system, messages, tools=tools, max_tokens=max_tokens)
            except ReplayMismatch:
                raise
            except Exception as exc:  # recorded as a failed run, never silently dropped
                error = f"{type(exc).__name__}: {exc}"
                break
            total.add(resp.usage)
            model_ms += resp.latency_ms
            content = resp.content or [{"text": EMPTY_REPLY}]
            messages.append({"role": "assistant", "content": content})
            step_rec: dict[str, Any] = {
                "request_hash": resp.request_hash,
                "content": content,
                "stop_reason": resp.stop_reason,
                "usage": resp.usage.as_dict(),
                "latency_ms": resp.latency_ms,
                "calls": [],
            }
            turn_rec["steps"].append(step_rec)
            uses = resp.tool_uses
            if not uses:
                turn_rec["final_text"] = resp.text
                break
            results = []
            for tu in uses:
                args = tu.get("input") or {}
                if not isinstance(args, dict):
                    args = {}
                res = env.execute(Call(tu["name"], copy.deepcopy(args)), allowed=allowed)
                out = res.output[:MAX_TOOL_OUTPUT_CHARS]
                step_rec["calls"].append(
                    {
                        "id": tu["toolUseId"],
                        "name": tu["name"],
                        "args": args,
                        "output": out,
                        "error": res.error,
                        "mutated": res.mutated,
                    }
                )
                results.append({"toolResult": {"toolUseId": tu["toolUseId"], "content": [{"text": out}]}})
            messages.append({"role": "user", "content": results})
            if step == max_steps - 1:
                force_quit = True
        if error or force_quit:
            break

    return {
        "task_id": task.id,
        "model": client.model,
        "prompt": prompt_name,
        "run": run_index,
        "turns": turns,
        "completed_turns": len(turns) if not (error or force_quit) else len(turns) - 1,
        "force_quit": force_quit,
        "error": error,
        "usage": total.as_dict(),
        "cost_usd": round(total.cost(client.model), 7),
        "model_latency_ms": round(model_ms, 1),
        "wall_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
    }


def recorded_responses(traj: dict[str, Any]) -> list[dict[str, Any]]:
    """The model responses of a trajectory, in request order (the cassette)."""
    return [
        {
            "request_hash": s["request_hash"],
            "content": s["content"],
            "stop_reason": s["stop_reason"],
            "usage": s["usage"],
            "latency_ms": s["latency_ms"],
        }
        for turn in traj["turns"]
        for s in turn["steps"]
    ]


def agent_calls(traj: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Tool calls per turn, in order."""
    return [[c for s in turn["steps"] for c in s["calls"]] for turn in traj["turns"]]
