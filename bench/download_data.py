"""Download the BFCL multi-turn data at a pinned commit and verify SHA-256 checksums.

    uv run python -m bench.download_data            # download + verify
    uv run python -m bench.download_data --write    # (maintainer) rewrite the checksum file
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "bfcl"
CHECKSUMS = ROOT / "bench" / "dataset" / "source_checksums.json"
COMMIT = "6ea57973c7a6097fd7c5915698c54c17c5b1b6c8"  # ShishirPatil/gorilla main, 2026-03-23
BASE = f"https://raw.githubusercontent.com/ShishirPatil/gorilla/{COMMIT}/berkeley-function-call-leaderboard/bfcl_eval"
VARIANTS = ["base", "miss_func", "miss_param", "long_context"]
CLASSES = ["gorilla_file_system", "math_api", "message_api", "posting_api", "ticket_api", "trading_bot",
           "travel_booking", "vehicle_control"]

FILES: dict[str, str] = {}
for v in VARIANTS:
    FILES[f"BFCL_v4_multi_turn_{v}.json"] = f"{BASE}/data/BFCL_v4_multi_turn_{v}.json"
    FILES[f"possible_answer/BFCL_v4_multi_turn_{v}.json"] = f"{BASE}/data/possible_answer/BFCL_v4_multi_turn_{v}.json"
for c in CLASSES:
    FILES[f"func_doc/{c}.json"] = f"{BASE}/data/multi_turn_func_doc/{c}.json"
    FILES[f"func_source_code/{c}.py"] = f"{BASE}/eval_checker/multi_turn_eval/func_source_code/{c}.py"
FILES["func_source_code/long_context.py"] = f"{BASE}/eval_checker/multi_turn_eval/func_source_code/long_context.py"
FILES["checker/multi_turn_checker.py"] = f"{BASE}/eval_checker/multi_turn_eval/multi_turn_checker.py"
FILES["checker/multi_turn_utils.py"] = f"{BASE}/eval_checker/multi_turn_eval/multi_turn_utils.py"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    for rel, url in FILES.items():
        dest = RAW / rel
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 - pinned GitHub raw URL
                dest.write_bytes(r.read())
    sums = {rel: sha256(RAW / rel) for rel in FILES}
    if args.write:
        CHECKSUMS.write_text(json.dumps({"commit": COMMIT, "files": sums}, indent=1) + "\n")
        print(f"wrote {CHECKSUMS}")
        return 0
    want = json.loads(CHECKSUMS.read_text())["files"]
    bad = [rel for rel in FILES if want.get(rel) != sums[rel]]
    if bad:
        print("checksum mismatch:", bad, file=sys.stderr)
        return 1
    print(f"{len(FILES)} files verified at gorilla@{COMMIT[:10]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
