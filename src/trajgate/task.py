"""Golden-set task records and tool definitions."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from .env import CLASS_MODULES

FUNCDOC_DIR = Path(__file__).parent / "funcdocs"
FUNCDOC_FILES = {
    "GorillaFileSystem": "gorilla_file_system.json",
    "MathAPI": "math_api.json",
    "MessageAPI": "message_api.json",
    "TwitterAPI": "posting_api.json",
    "TicketAPI": "ticket_api.json",
    "TradingBot": "trading_bot.json",
    "TravelAPI": "travel_booking.json",
    "VehicleControlAPI": "vehicle_control.json",
}
assert set(FUNCDOC_FILES) == set(CLASS_MODULES)

# BFCL's user message for the turn where held-out functions are added (miss_func variant).
HOLDOUT_USER_PROMPT = "I have updated some more functions you can choose from. What about now?"


@dataclass
class Task:
    id: str
    scenario: str  # BFCL base scenario number; the four variants of one scenario share it
    variant: str  # base | miss_func | miss_param | long_context
    domain: str  # involved classes joined with '+'
    difficulty: str  # easy | medium | hard, from ground-truth call count
    turns: list[str | None]  # user text per turn; None = held-out-function turn
    holdout: dict[str, list[str]]  # turn index -> functions withheld until that turn
    involved_classes: list[str]
    initial_config: dict[str, Any]
    ground_truth: list[list[str]]
    source: dict[str, Any] = field(default_factory=dict)

    @property
    def long_context(self) -> bool:
        return self.variant == "long_context"

    def user_text(self, turn: int) -> str:
        t = self.turns[turn]
        return HOLDOUT_USER_PROMPT if t is None else t

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Task:
        return cls(**d)


def load_tasks(path: Path) -> list[Task]:
    return [Task.from_json(json.loads(line)) for line in path.read_text().splitlines() if line.strip()]


@cache
def _funcdocs(cname: str) -> tuple[dict[str, Any], ...]:
    path = FUNCDOC_DIR / FUNCDOC_FILES[cname]
    return tuple(json.loads(line) for line in path.read_text().splitlines() if line.strip())


_TYPE_MAP = {"dict": "object", "float": "number", "tuple": "array", "integer": "integer"}


def _schema(node: Any) -> Any:
    """BFCL's parameter schema dialect to JSON Schema."""
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k == "type":
                t = _TYPE_MAP.get(v, v)
                if t == "any":
                    continue
                out["type"] = t
            elif k in ("properties",):
                out[k] = {pk: _schema(pv) for pk, pv in v.items()}
            else:
                out[k] = _schema(v)
        return out
    if isinstance(node, list):
        return [_schema(x) for x in node]
    return node


def tool_specs(task: Task, turn: int) -> list[dict[str, Any]]:
    """Bedrock Converse ``toolSpec`` list available at ``turn``: all functions of the
    involved classes except those withheld until a later turn."""
    withheld = {f for t, fs in task.holdout.items() if int(t) > turn for f in fs}
    specs = []
    for cname in task.involved_classes:
        for doc in _funcdocs(cname):
            if doc["name"] in withheld:
                continue
            specs.append(
                {
                    "toolSpec": {
                        "name": doc["name"],
                        "description": doc["description"][:4000],
                        "inputSchema": {"json": _schema(doc["parameters"])},
                    }
                }
            )
    return specs


def available_tools(task: Task, turn: int) -> set[str]:
    return {s["toolSpec"]["name"] for s in tool_specs(task, turn)}
