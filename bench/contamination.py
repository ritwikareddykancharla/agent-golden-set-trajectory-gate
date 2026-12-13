"""Contamination probes (Bedrock).

    uv run python -m bench.contamination continuation --models us.anthropic.claude-haiku-5-5 ...
    uv run python -m bench.contamination paraphrase     # writes the paraphrase subset task files
    # then the agent runs on bench/contam/original.jsonl and bench/contam/paraphrase.jsonl
    #   (see the Makefile target bench-contamination)

Continuation probe runs on the public (unscrubbed) first user message of every scenario in the
golden set. The paraphrase study uses a stratified subset of golden tasks in their public
wording, and a paraphrase of that wording written by a different model from the agents.
"""

from __future__ import annotations

import argparse
import json
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from trajgate.contamination import (
    GENERAL_SYSTEM,
    GUIDED_SYSTEM,
    PARA_SYSTEM,
    general_prompt,
    guided_prompt,
    missing_literals,
    para_prompt,
    parse_paraphrase,
    prefix_match,
    rouge_l,
    split_half,
)
from trajgate.llm import BedrockClient
from trajgate.runs import MODEL_SHORT, append_runs, read_runs
from trajgate.sampling import load_bfcl
from trajgate.task import load_tasks

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "bfcl"
GOLDEN = ROOT / "bench" / "dataset" / "golden.jsonl"
OUT = ROOT / "bench" / "results" / "contamination"
CONTAM = ROOT / "bench" / "contam"
PARA_MODEL = "qwen.qwen3-235b-a22b-2507-v1:0"
SUBSET_SEED = 31
SUBSET_PER_VARIANT = 25


def public_tasks() -> dict[str, object]:
    return {t.id: t for t in load_bfcl(RAW)}


def continuation(models: list[str]) -> None:
    golden = load_tasks(GOLDEN)
    pub = public_tasks()
    # one text per scenario: the base variant's first user message in its public wording
    texts: dict[str, tuple[str, str]] = {}
    for t in golden:
        base_id = f"multi_turn_base_{t.scenario}"
        if t.scenario in texts or base_id not in pub:
            continue
        first = pub[base_id].turns[0]
        if first and len(first.split()) >= 16:
            texts[t.scenario] = (base_id, first)
    for model in models:
        client = BedrockClient(model, thinking_off=True)
        path = OUT / f"continuation__{MODEL_SHORT.get(model, model)}.jsonl.gz"
        done = {(r["task_id"], r["mode"]) for r in read_runs(path)}

        def one(item: tuple[str, str, str], client: BedrockClient = client, path: Path = path, model: str = model) -> None:
            tid, text, mode = item
            prefix, ref = split_half(text)
            if mode == "guided":
                resp = client.converse(GUIDED_SYSTEM, [{"role": "user", "content": [{"text": guided_prompt(tid, prefix)}]}],
                                       max_tokens=120)
            else:
                resp = client.converse(GENERAL_SYSTEM, [{"role": "user", "content": [{"text": general_prompt(prefix)}]}],
                                       max_tokens=120)
            append_runs(path, [{
                "task_id": tid, "mode": mode, "model": model, "prefix": prefix, "reference": ref,
                "continuation": resp.text, "rouge_l": rouge_l(resp.text, ref), "prefix_words": prefix_match(resp.text, ref),
                "usage": resp.usage.as_dict(), "cost_usd": resp.usage.cost(model),
            }])

        items = [(tid, text, mode) for tid, text in texts.values() for mode in ("guided", "general")
                 if (tid, mode) not in done]
        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(one, items))
        print(model, "continuation probes:", len(read_runs(path)))


def paraphrase() -> None:
    golden = load_tasks(GOLDEN)
    pub = public_tasks()
    rng = random.Random(SUBSET_SEED)
    subset = []
    for variant in ["base", "miss_func", "miss_param", "long_context"]:
        pool = sorted((t for t in golden if t.variant == variant), key=lambda t: t.id)
        subset += rng.sample(pool, SUBSET_PER_VARIANT)
    client = BedrockClient(PARA_MODEL)
    log_path = OUT / "paraphrase_log.jsonl.gz"
    CONTAM.mkdir(parents=True, exist_ok=True)

    def one(t):
        orig = pub[t.id]
        idx = [i for i, u in enumerate(orig.turns) if u]
        msgs = [orig.turns[i] for i in idx]
        tries = []
        feedback = ""
        for attempt in range(3):
            prompt = para_prompt(msgs) + feedback
            resp = client.complete(PARA_SYSTEM, prompt, max_tokens=3000)
            turns = parse_paraphrase(resp.text, len(msgs))
            miss = [] if turns is None else [m for o, p in zip(msgs, turns, strict=True) for m in missing_literals(o, p)]
            tries.append({"attempt": attempt, "parsed": turns is not None, "missing": miss,
                          "usage": resp.usage.as_dict(), "cost_usd": resp.usage.cost(PARA_MODEL)})
            if turns is not None and not miss:
                new = list(orig.turns)
                for i, p in zip(idx, turns, strict=True):
                    new[i] = p
                return t.id, orig, new, tries
            feedback = ("\n\nYour previous rewrite changed or dropped these literal values; keep them exactly: "
                        + json.dumps(miss) if miss else "\n\nAnswer with the JSON object only.")
        return t.id, orig, None, tries

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(one, subset))
    kept_orig, kept_para, log = [], [], []
    for tid, orig, new, tries in results:
        log.append({"task_id": tid, "accepted": new is not None, "tries": tries,
                    "cost_usd": sum(x["cost_usd"] for x in tries)})
        if new is None:
            continue
        kept_orig.append(orig.to_json())
        para = orig.to_json()
        para["turns"] = new
        kept_para.append(para)
    append_runs(log_path, log)
    (CONTAM / "subset_ids.json").write_text(json.dumps([d["id"] for d in kept_orig], indent=0) + "\n")
    with (CONTAM / "paraphrase.jsonl").open("w") as f:
        for d in kept_para:
            f.write(json.dumps(d, sort_keys=True) + "\n")
    print(f"paraphrased {len(kept_para)} of {len(subset)} tasks")


def write_original() -> None:
    """Public-wording versions of the subset tasks (regenerated from the raw download, not
    committed, because they hold the unscrubbed text)."""
    pub = public_tasks()
    ids = json.loads((CONTAM / "subset_ids.json").read_text())
    with (CONTAM / "original.jsonl").open("w") as f:
        for i in ids:
            f.write(json.dumps(pub[i].to_json(), sort_keys=True) + "\n")
    print(f"wrote {len(ids)} public-wording tasks")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("continuation")
    c.add_argument("--models", nargs="+", required=True)
    sub.add_parser("paraphrase")
    sub.add_parser("original")
    args = ap.parse_args()
    if args.cmd == "continuation":
        continuation(args.models)
    elif args.cmd == "paraphrase":
        paraphrase()
    else:
        write_original()


if __name__ == "__main__":
    main()
