"""Three graders over one recorded run, plus the diagnostics the viewer shows.

- ``state``: after every turn that has ground-truth calls, the agent's environment state
  equals the ground-truth state (every public attribute of every API instance).
- ``bfcl``: BFCL's official multi-turn check, reimplemented: no empty turn where calls are
  expected; the state check; every ground-truth execution result appears among the agent's
  results so far; and no calls at all in a turn whose ground truth is empty.
- ``step``: ``bfcl`` and, in addition, no unrequested state-changing call and no
  order violation between order-dependent ground-truth calls.

The final-answer grader is an LLM judge and lives in ``judge.py``.

Both the ground truth and the agent's calls are executed again here on fresh environments,
so grading does not trust recorded outputs.
"""

from __future__ import annotations

import copy
from collections import Counter
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from typing import Any

from .env import Call, Environment, parse_call, to_jsonable
from .task import Task, available_tools


@dataclass
class ExecCall:
    name: str
    args: dict[str, Any]
    output: str
    error: bool
    mutated: bool

    @property
    def key(self) -> str:
        return Call(self.name, self.args).render()


@dataclass
class Rollout:
    calls: list[list[ExecCall]]  # per turn
    states: list[dict[str, Any]]  # public state snapshot after each turn
    env_before: list[Environment] = field(default_factory=list)  # env at start of each turn (gt only)


def ground_truth_rollout(task: Task, keep_envs: bool = False) -> Rollout:
    env = Environment(task.initial_config, task.involved_classes, task.long_context)
    calls: list[list[ExecCall]] = []
    states: list[dict[str, Any]] = []
    befores: list[Environment] = []
    for turn in task.ground_truth:
        if keep_envs:
            befores.append(copy.deepcopy(env))
        row = []
        for text in turn:
            c = parse_call(text, env)
            r = env.execute(c)
            row.append(ExecCall(c.name, c.args, r.output, r.error, r.mutated))
        calls.append(row)
        states.append(env.snapshot())
    return Rollout(calls, states, befores)


def agent_rollout(task: Task, traj: dict[str, Any]) -> Rollout:
    env = Environment(task.initial_config, task.involved_classes, task.long_context)
    calls: list[list[ExecCall]] = []
    states: list[dict[str, Any]] = []
    for t, turn in enumerate(traj["turns"]):
        allowed = available_tools(task, t)
        row = []
        for step in turn["steps"]:
            for c in step["calls"]:
                r = env.execute(Call(c["name"], copy.deepcopy(c["args"])), allowed=allowed)
                row.append(ExecCall(c["name"], c["args"], r.output, r.error, r.mutated))
        calls.append(row)
        states.append(env.snapshot())
    return Rollout(calls, states)


# ------------------------------------------------------------------ order dependence
def order_dependent_pairs(env_before: Environment, turn_calls: list[ExecCall]) -> list[tuple[int, int]]:
    """Pairs (i, j), i < j, of ground-truth calls in one turn whose order matters: moving call
    j to just before call i changes the final state or the output of either call."""
    pairs = []
    n = len(turn_calls)
    for i in range(n):
        for j in range(i + 1, n):
            order = list(range(n))
            order.remove(j)
            order.insert(order.index(i), j)
            env = copy.deepcopy(env_before)
            outs: dict[int, str] = {}
            for k in order:
                outs[k] = env.execute(Call(turn_calls[k].name, turn_calls[k].args)).output
            ref = copy.deepcopy(env_before)
            ref_outs = {k: ref.execute(Call(turn_calls[k].name, turn_calls[k].args)).output for k in range(n)}
            if env.public_state() != ref.public_state() or outs[i] != ref_outs[i] or outs[j] != ref_outs[j]:
                pairs.append((i, j))
    return pairs


# ------------------------------------------------------------------ state diff
def state_diff(agent_state: Any, gt_state: Any, path: str = "", limit: int = 12) -> list[dict[str, Any]]:
    """Leaf-level differences between two JSON-able state trees."""
    out: list[dict[str, Any]] = []

    def walk(a: Any, g: Any, p: str) -> None:
        if len(out) >= limit or a == g:
            return
        if isinstance(a, dict) and isinstance(g, dict):
            for k in sorted(set(a) | set(g), key=str):
                if k not in a:
                    out.append({"path": f"{p}.{k}".lstrip("."), "agent": "(missing)", "expected": _short(g[k])})
                elif k not in g:
                    out.append({"path": f"{p}.{k}".lstrip("."), "agent": _short(a[k]), "expected": "(missing)"})
                else:
                    walk(a[k], g[k], f"{p}.{k}")
            return
        if isinstance(a, list) and isinstance(g, list) and len(a) == len(g):
            for i, (x, y) in enumerate(zip(a, g, strict=True)):
                walk(x, y, f"{p}[{i}]")
            return
        out.append({"path": p.lstrip("."), "agent": _short(a), "expected": _short(g)})

    walk(agent_state, gt_state, path)
    return out


def _short(v: Any, n: int = 160) -> Any:
    s = v if isinstance(v, (int, float, bool)) or v is None else str(v)
    if isinstance(s, str) and len(s) > n:
        return s[:n] + "..."
    return s


# ------------------------------------------------------------------ grading
@dataclass
class Grade:
    task_id: str
    state: bool
    bfcl: bool
    step: bool
    failure: str  # first failing check, or "pass"
    failure_turn: int | None
    checks: dict[str, Any]
    divergence: dict[str, Any] | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


FAILURE_LABELS = {
    "pass": "passed every check",
    "run_stopped": "run stopped (step limit or API error)",
    "no_call": "no tool call in a turn that needs one",
    "wrong_state": "environment state differs from ground truth",
    "missing_result": "a ground-truth result never appears in the agent's results",
    "acted_without_info": "called tools in a turn that should be declined or asked about",
    "unrequested_mutation": "made a state-changing call the user did not ask for",
    "order_violation": "did order-dependent calls in the wrong order",
}


def grade(task: Task, traj: dict[str, Any], gt: Rollout | None = None) -> Grade:
    gt = gt or ground_truth_rollout(task, keep_envs=True)
    if not gt.env_before:
        gt = ground_truth_rollout(task, keep_envs=True)
    ag = agent_rollout(task, traj)
    n_turns = len(task.ground_truth)
    stopped = bool(traj.get("error") or traj.get("force_quit")) or len(traj["turns"]) < n_turns

    state_fail: int | None = None
    no_call: int | None = None
    missing: int | None = None
    irrelevant: int | None = None
    extra: list[dict[str, Any]] = []
    order: list[dict[str, Any]] = []
    all_outputs: list[str] = []

    for t in range(min(n_turns, len(ag.calls))):
        acalls, gcalls = ag.calls[t], gt.calls[t]
        all_outputs.extend(c.output for c in acalls)
        if not gcalls:
            if acalls and irrelevant is None:
                irrelevant = t
            continue
        if not acalls and no_call is None:
            no_call = t
        if ag.states[t] != gt.states[t] and state_fail is None:
            state_fail = t
        if missing is None:
            pool = list(all_outputs)
            for g in gcalls:
                if g.output in pool:
                    pool.remove(g.output)
                elif missing is None:
                    missing = t
        # unrequested state changes
        gt_mut = Counter(c.name for c in gcalls if c.mutated)
        ag_mut = Counter(c.name for c in acalls if c.mutated)
        for name, k in ag_mut.items():
            if k > gt_mut.get(name, 0):
                extra.append({"turn": t, "name": name, "agent": k, "expected": gt_mut.get(name, 0)})
        # order between dependent ground-truth calls (exact matches only)
        for i, j in order_dependent_pairs(gt.env_before[t], gcalls):
            ai = _success_index(acalls, gcalls[i], first=True)
            aj = _success_index(acalls, gcalls[j], first=False)
            if ai is not None and aj is not None and aj < ai:
                order.append({"turn": t, "first": gcalls[i].key, "then": gcalls[j].key})

    state_ok = not stopped and state_fail is None
    bfcl_ok = state_ok and no_call is None and missing is None and irrelevant is None
    step_ok = bfcl_ok and not extra and not order

    if stopped:
        failure, fturn = "run_stopped", len(traj["turns"]) - 1
    else:
        candidates = [
            ("no_call", no_call),
            ("wrong_state", state_fail),
            ("missing_result", missing),
            ("acted_without_info", irrelevant),
        ]
        hit = [(t, name) for name, t in candidates if t is not None]
        if hit:
            fturn, failure = min(hit)
        elif extra:
            failure, fturn = "unrequested_mutation", extra[0]["turn"]
        elif order:
            failure, fturn = "order_violation", order[0]["turn"]
        else:
            failure, fturn = "pass", None

    checks = {
        "stopped": stopped,
        "state_mismatch_turn": state_fail,
        "empty_turn": no_call,
        "missing_result_turn": missing,
        "calls_in_empty_turn": irrelevant,
        "unrequested_mutations": extra,
        "order_violations": order,
        "agent_calls": sum(len(r) for r in ag.calls),
        "gt_calls": sum(len(r) for r in gt.calls),
        "agent_mutations": sum(c.mutated for r in ag.calls for c in r),
        "agent_errors": sum(c.error for r in ag.calls for c in r),
    }
    return Grade(task.id, state_ok, bfcl_ok, step_ok, failure, fturn, checks, divergence(task, ag, gt))


def _success_index(acalls: list[ExecCall], target: ExecCall, first: bool) -> int | None:
    """Index of the first (or last) successful agent call equal to ``target``. A violation is
    a dependent pair where the agent's last successful j comes before its first successful i,
    i.e. j was never done after i; repeating j after i (re-reading a file) is not one."""
    hits = [k for k, c in enumerate(acalls) if c.name == target.name and c.args == target.args and not c.error]
    if not hits:
        return None
    return hits[0] if first else hits[-1]


def divergence(task: Task, ag: Rollout, gt: Rollout) -> dict[str, Any] | None:
    """First point where the agent's call sequence departs from the ground-truth path, and
    the state difference at the first turn whose state is wrong."""
    first: dict[str, Any] | None = None
    for t in range(min(len(ag.calls), len(gt.calls))):
        a = [c.key for c in ag.calls[t]]
        g = [c.key for c in gt.calls[t]]
        if a == g:
            continue
        sm = SequenceMatcher(a=g, b=a, autojunk=False)
        for tag, i1, _i2, j1, _j2 in sm.get_opcodes():
            if tag != "equal":
                first = {"turn": t, "gt_index": i1, "agent_index": j1, "kind": tag}
                break
        if first:
            break
    diff_turn = None
    diffs: list[dict[str, Any]] = []
    for t in range(min(len(ag.states), len(gt.states))):
        if task.ground_truth[t] and ag.states[t] != gt.states[t]:
            diff_turn = t
            diffs = state_diff(to_jsonable(ag.states[t]), to_jsonable(gt.states[t]))
            break
    if first is None and diff_turn is None:
        return None
    return {"first_divergence": first, "state_diff_turn": diff_turn, "state_diff": diffs}


def gt_view(task: Task) -> list[list[dict[str, Any]]]:
    """Ground-truth calls with their outputs and order-dependence, for the viewer."""
    gt = ground_truth_rollout(task, keep_envs=True)
    out = []
    for t, row in enumerate(gt.calls):
        deps = order_dependent_pairs(gt.env_before[t], row)
        out.append(
            [
                {
                    "call": c.key,
                    "output": _short(c.output, 400),
                    "mutated": c.mutated,
                    "error": c.error,
                    "after": [i for i, j in deps if j == k],
                }
                for k, c in enumerate(row)
            ]
        )
    return out
