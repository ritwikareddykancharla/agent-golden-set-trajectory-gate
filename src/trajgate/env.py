"""Executable environment for one task.

The eight API classes come from BFCL v3/v4 multi-turn (vendored in ``trajgate.backends``,
Apache-2.0). Each task loads its ``initial_config`` into fresh instances. A tool call is
executed by calling the public method of the instance that owns it, with keyword
arguments; exceptions become an error string, as in BFCL's executor.

State is what BFCL compares: every public (non-underscore) attribute of every instance.
"""

from __future__ import annotations

import ast
import copy
import importlib
import inspect
import json
from dataclasses import dataclass
from typing import Any

CLASS_MODULES: dict[str, str] = {
    "GorillaFileSystem": "gorilla_file_system",
    "MathAPI": "math_api",
    "MessageAPI": "message_api",
    "TwitterAPI": "posting_api",
    "TicketAPI": "ticket_api",
    "TradingBot": "trading_bot",
    "TravelAPI": "travel_booking",
    "VehicleControlAPI": "vehicle_control",
}
STATELESS_CLASSES = {"MathAPI"}


@dataclass(frozen=True)
class Call:
    name: str
    args: dict[str, Any]

    def render(self) -> str:
        inner = ", ".join(f"{k}={v!r}" for k, v in self.args.items())
        return f"{self.name}({inner})"


@dataclass
class CallResult:
    output: str
    error: bool
    mutated: bool  # public state changed


def _load_class(name: str) -> type:
    mod = importlib.import_module(f"trajgate.backends.{CLASS_MODULES[name]}")
    return getattr(mod, name)


def serialise_output(value: Any) -> str:
    """Same conversion as BFCL's executor, so execution results compare the same way."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        try:
            return json.dumps(value)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def to_jsonable(value: Any, _depth: int = 0) -> Any:
    """State values as plain JSON, for traces, diffs and the UI. Directory objects become
    nested dicts (their ``parent`` back-reference is dropped)."""
    cls = type(value).__name__
    if cls == "Directory":
        return {"type": "directory", "contents": {k: to_jsonable(v, _depth + 1) for k, v in value.contents.items()}}
    if cls == "File":
        return {"type": "file", "content": value.content}
    if isinstance(value, dict):
        return {str(k): to_jsonable(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v, _depth + 1) for v in value]
    if isinstance(value, set):
        return sorted((to_jsonable(v, _depth + 1) for v in value), key=repr)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


class Environment:
    def __init__(self, initial_config: dict[str, Any], involved_classes: list[str], long_context: bool = False):
        self.instances: dict[str, Any] = {}
        self.owner: dict[str, str] = {}
        for cname in involved_classes:
            inst = _load_class(cname)()
            if cname not in STATELESS_CLASSES:
                inst._load_scenario(copy.deepcopy(initial_config.get(cname, {})), long_context=long_context)
            self.instances[cname] = inst
            for mname, _ in inspect.getmembers(inst, predicate=inspect.ismethod):
                if not mname.startswith("_"):
                    self.owner[mname] = cname

    # ------------------------------------------------------------------ state
    def public_state(self) -> dict[str, dict[str, Any]]:
        """Live public attributes (not copied). Compare with ``==`` as BFCL does."""
        return {c: {k: v for k, v in vars(i).items() if not k.startswith("_")} for c, i in self.instances.items()}

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self.public_state())

    def state_json(self) -> dict[str, Any]:
        return to_jsonable(self.public_state())

    def same_state(self, other: Environment) -> tuple[bool, list[str]]:
        """BFCL's state check: every public attribute equal, per class. Returns the differing
        ``Class.attribute`` names."""
        diffs: list[str] = []
        mine, theirs = self.public_state(), other.public_state()
        for cname, attrs in theirs.items():
            for k, v in attrs.items():
                if mine.get(cname, {}).get(k) != v:
                    diffs.append(f"{cname}.{k}")
        return not diffs, diffs

    # ------------------------------------------------------------------ calls
    def signature(self, name: str) -> inspect.Signature:
        return inspect.signature(getattr(self.instances[self.owner[name]], name))

    def execute(self, call: Call, allowed: set[str] | None = None) -> CallResult:
        if call.name not in self.owner or (allowed is not None and call.name not in allowed):
            return CallResult(f"Error during execution: tool '{call.name}' is not available.", True, False)
        before = self.snapshot()
        method = getattr(self.instances[self.owner[call.name]], call.name)
        try:
            out = serialise_output(method(**call.args))
        except Exception as exc:  # the backends signal bad input by raising
            out = f"Error during execution: {exc}"
        after = self.public_state()
        mutated = before != after
        err = out.startswith("Error during execution") or _is_error_payload(out)
        return CallResult(out, err, mutated)


def _is_error_payload(out: str) -> bool:
    if not out.startswith("{"):
        return False
    try:
        data = json.loads(out)
    except ValueError:
        return False
    return isinstance(data, dict) and "error" in data


def parse_call(text: str, env: Environment | None = None) -> Call:
    """Parse a BFCL ground-truth call string such as ``sort('a.pdf')`` without eval.
    Positional arguments are mapped to parameter names with the method signature."""
    node = ast.parse(text.strip(), mode="eval").body
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
        raise ValueError(f"not a simple call: {text}")
    name = node.func.id
    args: dict[str, Any] = {}
    if node.args:
        if env is None:
            raise ValueError(f"positional arguments need an environment to resolve: {text}")
        params = [p for p in env.signature(name).parameters]
        for i, a in enumerate(node.args):
            args[params[i]] = ast.literal_eval(a)
    for kw in node.keywords:
        if kw.arg is None:
            raise ValueError(f"**kwargs not supported: {text}")
        args[kw.arg] = ast.literal_eval(kw.value)
    return Call(name, args)
