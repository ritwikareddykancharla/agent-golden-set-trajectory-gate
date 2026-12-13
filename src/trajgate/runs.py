"""Reading and writing run files: gzipped JSONL, one trajectory per line."""

from __future__ import annotations

import gzip
import json
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

MODEL_SHORT = {
    "us.anthropic.claude-haiku-5-5": "haiku55",
    "us.anthropic.claude-sonnet-5-5": "sonnet55",
    "qwen.qwen3-32b-v1:0": "qwen32",
    "qwen.qwen3-235b-a22b-2507-v1:0": "qwen235",
    "us.amazon.nova-lite-v1:0": "novalite",
}
SHORT_MODEL = {v: k for k, v in MODEL_SHORT.items()}
_APPEND_LOCK = threading.Lock()  # concurrent appends to one gzip file corrupt it


def run_name(model: str, prompt: str, run_index: int, tag: str = "") -> str:
    base = f"{MODEL_SHORT.get(model, model)}__{prompt}__r{run_index}"
    return f"{base}__{tag}" if tag else base


def read_runs(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with gzip.open(path, "rt") as f:
        return [json.loads(line) for line in f if line.strip()]


def append_runs(path: Path, trajs: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(t, sort_keys=True, ensure_ascii=False) + "\n" for t in trajs)
    with _APPEND_LOCK, gzip.open(path, "at") as f:
        f.write(lines)


def write_runs(path: Path, trajs: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt") as f:
        for t in trajs:
            f.write(json.dumps(t, sort_keys=True, ensure_ascii=False) + "\n")
