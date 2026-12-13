"""Precision and recall of the PII detector on the hand-labelled sample.

    uv run python -m bench.pii_eval      -> bench/results/pii_eval.json

Two configurations: Presidio with the in-scope entity types only (what a team would try
first), and the pipeline configuration (API-vocabulary allow-list plus a credential regex).
A detection is a true positive if it overlaps a labelled span; a label is found if any
detection overlaps one of its occurrences. Intervals are Wilson 95%.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from trajgate.pii import Detector, api_vocabulary
from trajgate.stats import wilson

ROOT = Path(__file__).resolve().parents[1]
LABELS = ROOT / "bench" / "pii" / "labels.json"
OUT = ROOT / "bench" / "results" / "pii_eval.json"


def occurrences(text: str, s: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in re.finditer(re.escape(s), text)]


def evaluate(det: Detector, items: list[dict]) -> dict:
    tp = fp = 0
    found = Counter()
    total = Counter()
    fps: Counter[str] = Counter()
    misses: list[dict] = []
    for it in items:
        text = it["text"]
        dets = det.detect(text)
        spans = [(o, s) for s in it["spans"] for o in occurrences(text, s["text"])]
        for d in dets:
            # offsets of the cleaned span text inside the original
            locs = occurrences(text, d.text) or [(d.start, d.end)]
            hit = any(a < oe and os_ < b for (a, b) in locs for ((os_, oe), _s) in spans)
            if hit:
                tp += 1
            else:
                fp += 1
                fps[d.text] += 1
        for s in it["spans"]:
            total[s["category"]] += 1
            occ = occurrences(text, s["text"])
            if any(a < oe and os_ < b for (os_, oe) in occ for d in dets
                   for (a, b) in (occurrences(text, d.text) or [(d.start, d.end)])):
                found[s["category"]] += 1
            else:
                misses.append({"key": it["key"], "text": s["text"], "category": s["category"]})
    n_lab = sum(total.values())
    n_found = sum(found.values())
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = n_found / n_lab if n_lab else 0.0
    return {
        "detections": tp + fp,
        "true_positive_detections": tp,
        "precision": prec,
        "precision_ci": wilson(tp, tp + fp),
        "labels": n_lab,
        "labels_found": n_found,
        "recall": rec,
        "recall_ci": wilson(n_found, n_lab),
        "recall_by_category": {c: {"found": found[c], "labels": total[c]} for c in sorted(total)},
        "top_false_positives": fps.most_common(12),
        "missed": misses,
    }


def main() -> None:
    data = json.loads(LABELS.read_text())
    items = data["items"]
    configs = {
        "presidio_in_scope_types": Detector(credentials=False),
        "pipeline": Detector(allow_list=api_vocabulary(), credentials=True),
    }
    res = {name: evaluate(det, items) for name, det in configs.items()}
    out = {
        "sample": {"texts": len(items), "texts_with_pii": sum(1 for i in items if i["spans"]),
                   "labels": sum(len(i["spans"]) for i in items), "labeller": data["meta"]["labeller"]},
        "detector": "presidio-analyzer with spaCy en_core_web_sm, score threshold 0.4",
        "configs": res,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    for name, r in res.items():
        print(f"{name}: precision {r['precision']:.2f} {r['precision_ci']}, recall {r['recall']:.2f} {r['recall_ci']}")
        print("   by category", r["recall_by_category"])
        print("   false positives", r["top_false_positives"][:8])


if __name__ == "__main__":
    main()
