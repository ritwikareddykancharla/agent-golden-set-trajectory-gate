#!/usr/bin/env bash
# The full measured run, in order, one process at a time (at most 6 Bedrock requests in flight).
# Every step is resumable; a finished step is skipped. Needs: export AWS_PROFILE=<profile> AWS_REGION=us-west-2
set -euo pipefail
B=${BUDGET:-14.5}
H=us.anthropic.claude-haiku-5-5
N=us.amazon.nova-lite-v1:0
R=bench/results/runs
run() { uv run python -m bench.run_bench --budget "$B" "$@"; }
# baseline, first run of each model, then the answer-only judge on both
run --model $H --prompt baseline --runs 0
run --model $N --prompt baseline --runs 0
uv run python -m bench.run_judge --budget "$B" $R/haiku55__baseline__r0.jsonl.gz $R/novalite__baseline__r0.jsonl.gz
# the other two runs of each model
run --model $N --prompt baseline --runs 1 2
run --model $H --prompt baseline --runs 1 2
# the two demonstration pull requests for the gate, one recording each (what CI would get)
run --model $H --prompt reworded --runs 0
run --model $H --prompt proactive --runs 0
# contamination: membership probe, paraphrases, then both wordings through the agent
uv run python -m bench.contamination continuation --models $H $N
uv run python -m bench.contamination paraphrase
uv run python -m bench.contamination original
for M in $H $N; do
  run --model $M --prompt baseline --runs 0 --tasks-file bench/contam/original.jsonl --tag public --out-dir bench/results/contamination
  run --model $M --prompt baseline --runs 0 --tasks-file bench/contam/paraphrase.jsonl --tag paraphrase --out-dir bench/results/contamination
done
