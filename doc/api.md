# HTTP API

    uv run uvicorn trajgate.api:app_factory --factory --port 8000     # or: make serve

The service needs no model access and no credentials. It serves the golden set, grades tool calls
you send it with the same code the benchmark uses, and replays recorded runs the way the CI gate
does. The UI is served at `/`.

## GET /healthz

    {"ok": true, "tasks": 500}

## GET /v1/tasks?variant=&domain=

Lists golden tasks. `variant` is one of `base`, `miss_func`, `miss_param`, `long_context`;
`domain` is a class combination such as `GorillaFileSystem` or `MessageAPI+TradingBot`.

    {"count": 125, "tasks": [{"id": "multi_turn_base_1", "variant": "base",
      "domain": "GorillaFileSystem+TwitterAPI", "difficulty": "medium", "turns": 4}, ...]}

## GET /v1/tasks/{task_id}

One task: the user message of every turn (scrubbed), the tools added at a hold-out turn, and the
ground-truth path. For each ground-truth call: its rendered form, its output, whether it changed
the environment's public state (`mutated`), whether it returned an error, and the earlier calls
in the same turn it depends on (`after`, indices; dependence is measured by executing both orders).

## POST /v1/grade

Grades a sequence of tool calls against a task. The calls are executed against a fresh
environment built from the task's initial configuration.

Request:

    {"task_id": "multi_turn_base_39",
     "turns": [{"calls": [{"name": "cd", "args": {"folder": "WebDevProjects"}}], "final_text": "Done."},
               ...],
     "stopped": false}

`turns` may be shorter than the task (the run then counts as stopped). `stopped: true` marks a run
that hit the step limit.

Response:

    {"task_id": "...", "state_pass": true, "bfcl_pass": true, "step_pass": false,
     "failure": "unrequested_mutation", "failure_turn": 1,
     "checks": {"unrequested_mutations": [{"turn": 1, "name": "touch", "agent": 1, "expected": 0}],
                "order_violations": [], "state_mismatch_turn": null, ...},
     "divergence": {"first_divergence": {"turn": 0, "gt_index": 0, "agent_index": 0, "kind": "insert"},
                    "state_diff_turn": null, "state_diff": []}}

`failure` is the first failing check in turn order; the categories and their meanings are listed in
`trajgate.grading.FAILURE_LABELS` and in the README.

Errors: 404 for an unknown task id, 422 for more turns than the task has or a malformed body.

## POST /v1/gate/replay

Replays recorded runs (lines of a `bench/results/runs/*.jsonl.gz` file, as JSON objects) under a
system prompt, re-executes their tool calls and grades them. At most 50 recordings per request.

    {"prompt": "baseline", "recordings": [{...}, {...}]}

Response: per recording `stale` (the code builds a request whose hash differs from the recorded
one, so the recording does not describe this code), `stale_reason`, `pass` and `failure`; and,
when `bench/gate/baseline_scores.json` exists, the baseline and candidate accuracy on these tasks.
The merge decision is only made on the full golden set, by `python -m trajgate.gate check`.

## GET /v1/results

The aggregated `bench/results/results.json` (404 until `make analyze` has run).
