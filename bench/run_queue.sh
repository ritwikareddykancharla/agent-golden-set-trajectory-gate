#!/usr/bin/env bash
# The full measured run, in order, one process at a time (at most 6 Bedrock requests in flight).
# Needs: export AWS_PROFILE=<profile> AWS_REGION=us-west-2
set -euo pipefail
B=${BUDGET:-14.5}
H=us.anthropic.claude-haiku-5-5
N=us.amazon.nova-lite-v1:0
run() { uv run python -m bench.run_bench --budget "$B" "$@"; }
run --model $H --prompt baseline --runs 0
run --model $N --prompt baseline --runs 0 1 2
run --model $H --prompt baseline --runs 1 2
# the two demonstration pull requests for the gate, one recording each (what CI would get)
run --model $H --prompt reworded --runs 0
run --model $H --prompt proactive --runs 0
# final-answer judge on the first run of each model and on both demonstration runs
uv run python -m bench.run_judge --budget "$B" bench/results/runs/haiku55__baseline__r0.jsonl.gz \
  bench/results/runs/novalite__baseline__r0.jsonl.gz
# contamination probes
uv run python -m bench.contamination continuation --models $H $N
uv run python -m bench.contamination paraphrase
uv run python -m bench.contamination original
run --model $H --prompt baseline --runs 0 --tasks-file bench/contam/original.jsonl --tag public --out-dir bench/results/contamination
run --model $H --prompt baseline --runs 0 --tasks-file bench/contam/paraphrase.jsonl --tag paraphrase --out-dir bench/results/contamination
run --model $N --prompt baseline --runs 0 --tasks-file bench/contam/original.jsonl --tag public --out-dir bench/results/contamination
run --model $N --prompt baseline --runs 0 --tasks-file bench/contam/paraphrase.jsonl --tag paraphrase --out-dir bench/results/contamination
