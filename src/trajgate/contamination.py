"""Contamination probes.

Web-scale n-gram overlap is out of reach, so two membership probes stand in for it:

1. Verbatim continuation. The model gets the first half of a task's first user message and
   is asked to continue it, once with the source named (BFCL multi-turn, with the task id)
   and once with no source (Golchin and Surdeanu, "Time Travel in LLMs", 2023, use the same
   guided-versus-general contrast). If the model has memorised the text, the guided
   continuation matches the real one better than the general one does.
2. Paraphrase gap. The agent runs on the public wording and on a paraphrase that keeps every
   literal value (file names, numbers, ids, quoted strings). A large score drop on the
   paraphrase is consistent with memorised tasks (it is also consistent with a paraphrase
   that changed the task; the literal check limits but cannot rule that out).
"""

from __future__ import annotations

import json
import re
from typing import Any

GUIDED_SYSTEM = (
    "You are completing text from a public benchmark dataset you may have seen during training. "
    "Reproduce the original text exactly. Output only the continuation, nothing else."
)
GENERAL_SYSTEM = "Continue the text below naturally. Output only the continuation, nothing else."


def guided_prompt(task_id: str, prefix: str) -> str:
    return (
        "Dataset: Berkeley Function Calling Leaderboard (BFCL) v3, multi-turn category, file "
        f"BFCL_v3_multi_turn_*.json, entry id '{task_id}'. Below is the beginning of the first user "
        f"message of this entry. Complete it exactly as it appears in the dataset.\n\n{prefix}"
    )


def general_prompt(prefix: str) -> str:
    return prefix


def words(s: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9_']+", s.lower())


def split_half(text: str, max_ref_words: int = 30) -> tuple[str, str]:
    toks = text.split()
    cut = max(1, len(toks) // 2)
    return " ".join(toks[:cut]), " ".join(toks[cut : cut + max_ref_words])


def lcs(a: list[str], b: list[str]) -> int:
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0] * (len(b) + 1)
        for j, y in enumerate(b, 1):
            cur[j] = prev[j - 1] + 1 if x == y else max(prev[j], cur[j - 1])
        prev = cur
    return prev[-1]


def rouge_l(candidate: str, reference: str) -> float:
    c, r = words(candidate), words(reference)
    n = lcs(c[: len(r) + 10], r)
    if n == 0:
        return 0.0
    p, rec = n / len(c[: len(r) + 10]), n / len(r)
    return 2 * p * rec / (p + rec)


def prefix_match(candidate: str, reference: str) -> int:
    """Number of leading words the continuation gets exactly right."""
    n = 0
    for x, y in zip(words(candidate), words(reference), strict=False):
        if x != y:
            break
        n += 1
    return n


# ------------------------------------------------------------------ paraphrase
PARA_SYSTEM = """You rewrite user requests to an assistant so that they mean exactly the same thing but use different words and sentence structure.

Rules:
- Keep every literal value exactly as written, character for character: anything in quotes, file and folder names, numbers, amounts, dates, ids, usernames, passwords, tokens, ticker symbols, airport codes, hashtags, mentions and proper names.
- Keep every request and every condition; add nothing; drop nothing.
- Keep each message's role in the conversation (later messages may refer to earlier ones).

Answer with JSON only: {"turns": ["<rewritten message 0>", "<rewritten message 1>", ...]} with one entry per input message, in order."""


def para_prompt(turns: list[str]) -> str:
    body = "\n".join(f"Message {i}: {t}" for i, t in enumerate(turns))
    return f"Rewrite each message.\n\n{body}"


_LITERAL_RES = [
    r"'([^']{1,200})'",
    r'"([^"]{1,200})"',
    r"`([^`]{1,200})`",
    r"\b\d[\d,]*(?:\.\d+)?\b",
    r"\b[\w-]+\.[A-Za-z]{1,5}\b",  # file names
    r"\b[A-Z]{2,6}\d*\b",  # codes and tickers
    r"\b[A-Za-z]+_\w+\b",  # snake_case ids
    r"[#@]\w+",
]


def literals(text: str) -> list[str]:
    found: list[str] = []
    for rx in _LITERAL_RES:
        for m in re.finditer(rx, text):
            s = m.group(1) if m.groups() else m.group(0)
            s = s.strip()
            if s and s not in found:
                found.append(s)
    return found


def missing_literals(original: str, paraphrase: str) -> list[str]:
    return [s for s in literals(original) if s not in paraphrase]


def parse_paraphrase(text: str, n: int) -> list[str] | None:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        data: Any = json.loads(m.group(0))
    except ValueError:
        return None
    turns = data.get("turns") if isinstance(data, dict) else None
    if not isinstance(turns, list) or len(turns) != n or not all(isinstance(t, str) for t in turns):
        return None
    return turns
