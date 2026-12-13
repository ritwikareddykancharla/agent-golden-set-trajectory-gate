# All targets run from the repository root. Bedrock targets need AWS credentials:
#   export AWS_PROFILE=<profile> AWS_REGION=us-west-2
.PHONY: install test lint data dataset pii-eval bench-pilot bench gate-baseline gate-record regression-gate analyze serve

GATE_RUNS = bench/results/runs/haiku55__baseline__r0.jsonl.gz bench/results/runs/haiku55__baseline__r1.jsonl.gz bench/results/runs/haiku55__baseline__r2.jsonl.gz
PROMPT ?= baseline

install:
	uv sync --extra pii

test:
	uv run pytest -q

lint:
	uv run ruff check .

data:            ## download the pinned BFCL multi-turn files and verify checksums
	uv run python -m bench.download_data

dataset:         ## rebuild bench/dataset/ (sampling, PII scrubbing, execution check); deterministic
	uv run python -m bench.build_dataset

pii-eval:        ## precision and recall of the scrubber on the hand-labelled sample
	uv run python -m bench.pii_eval

bench-pilot:     ## 5 tasks per variant x 3 models; writes bench/results/pilot.json with the cost projection
	uv run python -m bench.run_bench --pilot

bench:           ## the full measured run (resumable; stops before the budget), then analysis
	bash bench/run_queue.sh
	$(MAKE) gate-baseline
	$(MAKE) analyze

gate-baseline:   ## replay the three main-branch recordings and store per-task pass rates
	uv run python -m trajgate.gate baseline $(GATE_RUNS) --out bench/gate/baseline_scores.json

gate-record:     ## record the golden set with the code in this branch (the one step that needs Bedrock)
	uv run python -m bench.run_bench --model us.anthropic.claude-haiku-5-5 --prompt $(PROMPT) --runs 0

regression-gate: ## offline: no models, no credentials. Four recorded pull requests.
	uv run python -m trajgate.gate check --prompt baseline --candidate bench/results/runs/haiku55__baseline__r0.jsonl.gz --expect pass --report bench/gate/reports/main_r0.json
	uv run python -m trajgate.gate check --prompt reworded --candidate bench/results/runs/haiku55__reworded__r0.jsonl.gz --expect pass --report bench/gate/reports/reworded.json
	uv run python -m trajgate.gate check --prompt proactive --candidate bench/results/runs/haiku55__proactive__r0.jsonl.gz --expect block --report bench/gate/reports/proactive.json
	uv run python -m trajgate.gate check --prompt baseline --candidate bench/results/runs/haiku55__reworded__r0.jsonl.gz --expect stale --report bench/gate/reports/stale.json

analyze:         ## aggregate runs -> bench/results/results.json, traces, README tables, UI data
	uv run python -m bench.analyze
	uv run python -m bench.render_readme
	uv run python -m bench.export_ui

serve:
	uv run uvicorn trajgate.api:app_factory --factory --port 8000
