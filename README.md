# Golden tool-use set, step-level grading and an offline regression gate

Design: [doc/system_design.md](doc/system_design.md). API: [doc/api.md](doc/api.md). UI: `make serve`, then http://localhost:8000.

Three projects on one dataset and one execution engine. The dataset is 500 multi-turn tool-use
tasks sampled from the Berkeley Function-Calling Leaderboard (BFCL) multi-turn categories, where
every task ships executable Python environments (a file system, a trading account, a vehicle, a
ticketing system, a messaging service, a travel booking system, a math library) and a ground-truth
call sequence per turn. Every run is recorded with the hash of each model request, so the same
runs can be re-graded offline and replayed in CI.

1. Golden dataset and baseline. Stratified sampling with fixed seeds, PII scrubbing with a
   measured detector, two contamination checks, and a baseline of two models with three runs each.
2. Step-level trajectory grader. Fails a run for an unrequested state change or for dependent
   calls in the wrong order, even when the final answer and the final state are right; compared
   with an answer-only judge, a state-only grader and BFCL's own check on the same runs, and
   checked against labels.
3. CI regression gate. Replays recorded model responses with no model and no credentials,
   detects a stale recording, and blocks a drop in tool-call accuracy of more than 2 points; with
   the false-block rate and detectable drop measured from repeated runs.

<!-- gen:headline -->
<!-- /gen:headline -->

## Why this problem

A tool-using agent can tell the user the right thing and leave the system in the wrong state, or
reach the right state by a path that would not be acceptable in production. People who build
agent evaluations disagree on how much of the path to grade:

> "The outcome is the final state in the environment at the end of the trial. A flight-booking
> agent might say “Your flight has been booked” at the end of the transcript, but the outcome is
> whether a reservation exists in the environment’s SQL database."
>
> "There is a common instinct to check that agents followed very specific steps like a sequence
> of tool calls in the right order. We’ve found this approach too rigid and results in overly
> brittle tests, as agents regularly find valid approaches that eval designers didn’t anticipate."
>
> Mikaela Grace, Jeremy Hadfield, Rodrigo Olivares and Jiri De Jonghe, Anthropic,
> [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) (2026-01-09)

> "We expect that given a user request, there can be multiple ways to fulfill the demand, which we
> are not able to measure, but the end state, or end result, should be consistent with ground truth
> labelling."
>
> Huanzhi Mao, Fanjia Yan, Charlie Cheng-Jie Ji et al.,
> [BFCL V3 • Multi-Turn & Multi-Step Function Calling](https://gorilla.cs.berkeley.edu/blogs/13_bfcl_v3_multi_turn.html) (2024-09-19)

> "Once error analysis reveals which workflows fail most often, move to step-level diagnostics to
> understand why they’re failing."
>
> Hamel Husain and Shreya Shankar, [AI Evals: Everything You Need to Know](https://hamel.dev/blog/posts/evals-faq/)

This repository takes a position between the two. The environment state is the primary check.
On top of it, the step-level grader adds only path rules that do not punish a valid alternative
route: no state-changing call beyond those the ground truth makes, and no pair of dependent calls
in the wrong order, where dependence is measured by executing both orders rather than read from
the ground-truth sequence. Extra reads, retries and exploration are allowed. (BFCL's code has a
method-order checker, but it is commented out; its released metric is state plus a response check.)

## Project 1: golden dataset and baseline

Question. Can a public tool-use benchmark be turned into a golden set a team could own
(documented sampling, no personal data, contamination checked), and how stable is a baseline on it?

Setup.

- Source: BFCL v4 multi-turn files at gorilla commit `6ea5797`, the same tasks as BFCL v3
  multi-turn: four variants (`base`, `miss_func` with a tool withheld until a later turn,
  `miss_param` with a needed value missing, `long_context` with large environment outputs) of 200
  scenarios each. `make data` downloads 27 files and checks each sha256 against
  `bench/dataset/source_checksums.json`.
- Sampling (`trajgate.sampling`, seed 20261213): 125 tasks per variant; within a variant,
  largest-remainder allocation over (domain, difficulty), where domain is the set of API classes
  and difficulty is easy (up to 4 ground-truth calls), medium (5 to 7) or hard (8 or more).
- Ground-truth facts are measured by execution: a call "changes state" if the public state of
  the environment differs before and after it; two calls are order-dependent if executing them in
  the other order changes the state or either output.

<!-- gen:dataset -->
<!-- /gen:dataset -->

### PII scrubbing

The tasks contain names, user names, passwords, card numbers, passport and other ID numbers
(synthetic, but of the kinds a real log would hold). The pipeline (`trajgate.pii`) runs Presidio
with spaCy `en_core_web_sm` on an entity subset, removes hits that are API vocabulary (function
and parameter names, stock symbols and airport codes found in the backend code), and adds keyed
patterns for values introduced by a key word (`password`, `username`, `passport`, `CVV`). Each
detected value gets a consistent surrogate (same format, digits kept as digits, a valid Luhn
digit for card numbers) across the user messages, the initial environment (including dictionary
keys) and the ground-truth calls. The scrubbed task is then executed; if any ground-truth output
changes in a way the surrogate does not explain, that surrogate is rolled back.

The detector was measured on 181 texts from 50 scenarios with 55 hand-marked spans:

<!-- gen:pii -->
<!-- /gen:pii -->

The labeller of this sample was the build agent (Claude), reading each text before seeing detector
output, not an independent human. The keyed patterns were written after reading base-variant
texts that overlap the labelled sample, so the pipeline row is optimistic; Presidio alone is the
unbiased row. Dates of birth, street addresses and bare ID numbers are missed.

### Contamination

Two checks, run on the public (unscrubbed) wording because that is what a model could have seen:

- Membership probe (guided versus general continuation, after Golchin and Surdeanu, "Time Travel
  in LLMs"): each model gets the first half of a scenario's first user message, once told it is
  from BFCL's multi-turn set (guided) and once asked only to continue the text (general), and the
  continuation is scored with ROUGE-L against the real second half.
- Paraphrase gap: 100 tasks (25 per variant, seed 31) are reworded by a third model
  (Qwen3 235B) with every literal value kept (a rewrite that changes a file name, number or quoted
  string is rejected and retried). Haiku 5.5 and Nova Lite run each task in its public wording and
  in the paraphrase; the scrubbed golden wording is the third arm.

<!-- gen:contamination -->
<!-- /gen:contamination -->

### Baseline

Two models, three runs each over all 500 tasks, same loop: Bedrock Converse with tool use, at most
12 model calls per user turn, the BFCL system behaviour written as a short system prompt (act
through tools, no side effects the user did not ask for, dependencies first, ask for missing
values, say when no tool fits). Amazon Nova Lite runs at temperature 0. Claude Haiku 5.5 on
Bedrock rejects any temperature setting ("deprecated for this model"), so it runs at its default
sampling; a deterministic setting is not available for it, and the spread across its three runs
is the honest measure of that. Intervals are 95% bootstrap intervals that resample scenarios
(the four variants of one scenario share most of their content), over the per-task mean of the
three runs.

<!-- gen:baseline -->
<!-- /gen:baseline -->

### Error analysis

Every failing run gets the first failing check in turn order (`trajgate.grading.FAILURE_LABELS`).
Counts over all three runs of each model:

<!-- gen:failures -->
<!-- /gen:failures -->

## Project 2: step-level trajectory grader

Question. On real runs, how often is the answer right while the path or the final state is
wrong, and does a path-aware grader agree with a careful reader more than an answer-only grader?

Setup. The first run of each model is graded four ways:

| Grader | Passes a run when |
|---|---|
| Final answer | an LLM judge (Qwen3 235B, a different family from both agents) finds every reply consistent with the reference calls and outputs; it does not see the agent's calls |
| State | the environment's public state after every turn equals the ground truth's |
| BFCL check | state, plus every ground-truth output appears among the agent's outputs, plus no calls in a turn whose ground truth is empty (BFCL's released multi-turn metric, reimplemented from its checker code) |
| Step-level | BFCL check, plus no state-changing call beyond those the ground truth makes (per function per turn), plus no order-dependent pair executed in the wrong order |

A run violates the order only if the last successful exact match of the later call comes before
the first successful exact match of the earlier one, so re-reading after a write is not a violation.

<!-- gen:graders -->
<!-- /gen:graders -->

### Validation against labels

<!-- gen:labels -->
<!-- /gen:labels -->

## Project 6: CI regression gate

Question. Can a pull request that changes the agent be gated on the golden set in CI without
model access, and what does a 2-point threshold mean statistically for 500 tasks?

Setup. The author of a change records the golden set once with the changed code
(`make gate-record`; the one step that needs Bedrock). CI (`make regression-gate`,
`.github/workflows/ci.yml`) then:

1. replays every recorded task through the current code with `ReplayClient`: each request the code
   builds must hash to the recorded request, or the recording is stale and the job fails with
   "re-record";
2. re-executes every tool call against a fresh environment and grades the trajectory step-level;
3. compares tool-call accuracy (share of tasks whose trajectory passes) with the per-task mean of
   three recordings of the main branch (`bench/gate/baseline_scores.json`) and blocks when the
   drop is more than 2 points.

Noise and power. The baseline runs of Haiku 5.5 are three draws of pure run-to-run noise. The
empirical check gates each run against the others. The simulation draws per-task pass
probabilities, then a fresh three-run baseline and a fresh one-run candidate, 20,000 times; the
candidate's probabilities are scaled to lower expected accuracy by a given number of points. Two
models of per-task probability bracket the truth: a Jeffreys posterior given the observed passes
(overstates noise on tasks that always passed) and the plug-in s/3 (understates it).

<!-- gen:gate_noise -->
<!-- /gen:gate_noise -->

Demonstration. Three recorded pull requests and one stale replay, all decided offline in CI:

<!-- gen:gate_demos -->
<!-- /gen:gate_demos -->

## Cost and latency

Bedrock on-demand prices in us-west-2, prompt caching where the model accepts it (Claude: system
prompt, tool list and conversation; Nova: system prompt only). Latency is wall time measured on a
laptop client and includes tool execution.

<!-- gen:cost -->
<!-- /gen:cost -->

## Negative results

NEGATIVE_RESULTS_PLACEHOLDER

## Decisions and trade-offs

| Decision | Alternative | Why |
|---|---|---|
| BFCL multi-turn as the source | tau2-bench, ToolSandbox, writing tasks | executable state ground truth per turn, Apache-2.0, four variants that test asking and abstaining; tau2 is used by two other repos in this portfolio |
| Mutation and order dependence measured by execution | read from the function docs or the ground-truth order | the docs do not say which calls write; the ground-truth order is one valid order among several |
| Path rules limited to extra writes and dependent order | exact sequence match | exact match fails valid alternative routes (the Anthropic quote above); extra writes and wrong dependent order are the path errors with production cost |
| Answer-only judge sees the reference outputs | judge without a reference | without the reference the judge cannot check values; this makes it the strongest answer-only grader, so the right-answer-wrong-path count is a lower bound |
| Judge from a third model family | Haiku judging Haiku | avoids self-preference |
| Record-and-replay with request hashes in CI | call a model in CI | no credentials or spend in CI and deterministic results; a stale recording cannot pass silently |
| Gate on per-task mean of 3 main-branch runs | a single main-branch run | halves the baseline's share of the noise |
| 2-point threshold kept | threshold from the noise model | the brief fixes 2 points; the measured false-block rate and detectable drop for it are reported, with the threshold that would give 5% false blocks |
| Haiku 5.5 and Nova Lite as the two models | Sonnet 5.5, Qwen3 | cost per task in the pilot (`bench/results/pilot.json`) fit 6 full runs plus probes in the budget; Qwen3 32B was dropped after the pilot for cost per task |
| Cluster bootstrap by scenario | per-task bootstrap | variants of one scenario are not independent |
| Tools run in process | containers | BFCL's environments are pure Python in memory with no network or file access |

## Reproduce

```bash
uv sync --extra pii                   # Python 3.12; the PII extra pulls Presidio and spaCy
make test                             # unit and integration tests, offline
make data && make dataset             # pinned download, checksums, sampling, scrubbing (offline after download)
make pii-eval
export AWS_PROFILE=<profile> AWS_REGION=us-west-2
make bench-pilot                      # 5 tasks x 3 models, cost projection
make bench                            # every run in bench/run_queue.sh, then the gate baseline and analysis
make regression-gate                  # offline, as in CI
make analyze                          # results.json, traces, README tables, UI data
make serve                            # API and UI on :8000
```

Seeds: sampling 20261213, paraphrase subset 31, trace selection 7, label sample 5, bootstrap 0.
Results: `bench/results/*.json`, run files `bench/results/runs/*.jsonl.gz`. The README tables
between `gen` markers and the UI data are written by `bench/render_readme.py` and
`bench/export_ui.py` from `bench/results/results.json`.

## Related work in this portfolio

- `eval-harness-ci` gates a RAG application with an LLM judge calibrated on 20 human labels; here
  the gate grades multi-turn tool trajectories deterministically by re-execution and runs from
  recordings with no model in CI.
- `agent-eval-reliability` measures run-to-run noise and LLM-judge validity on 40 tau2-bench tasks
  against tau2's reward; here the reference is executable per-turn ground truth on 500 BFCL tasks,
  the grader is path-aware, and the noise is turned into a gate's false-block rate and power.
- `devops-chat-eval` tunes a position-swapped judge for an incident chat assistant; it has no
  executable tool ground truth.
- `prompt-injection-redteam` measures attack success against guardrails, not whether a benign task
  was carried out correctly.
- `mcp-scoped-enterprise-tools` blocks out-of-scope tool calls at run time; this repo grades tool
  calls after the fact against a ground truth.
- `llm-gateway-resilient` and `agent-service-under-load` are about serving under failures and load,
  not task quality.
- `cost-latency-sprint` gates on a fixed accuracy threshold over a 50-ticket extraction suite while
  calling models; here the threshold's false-block rate and power are measured and CI calls none.
- `finops-ai-router` routes requests across providers by cost; no evaluation set.
- `text2sql-catalog-abstention` grades single SQL answers by result; this repo grades stateful,
  multi-turn tool use.
- `agent-harness-eval-platform` gates a coding-agent harness on 40 authored scenarios; this repo
  uses a public benchmark with executable state and measures what its threshold can detect.
- `autonomous-agent-tau2-bench` compares agent designs on 30 tau2 tasks; this repo is about the
  evaluation instrument, not the agent.

## What was not run or not verified

NOT_RUN_PLACEHOLDER

## Repository layout

```
src/trajgate/        env, task, agent loop, Bedrock and replay clients, graders, judge, PII, gate, API
src/trajgate/backends/  BFCL's executable API classes (Apache-2.0, see NOTICE)
bench/               download, dataset build, runs, judge, probes, analysis, README and UI export
bench/dataset/       golden.jsonl, manifest.json, source_checksums.json
bench/results/       results.json, run files, judge verdicts, probe outputs
bench/traces/        example runs per failure category
bench/gate/          baseline scores and gate reports
bench/labels/        label sheets, sample map, labels
ui/                  static page served at /
doc/                 architecture (Excalidraw and SVG), API, system design
```

## Licence

MIT (LICENSE). The BFCL environments and data are Apache-2.0 (NOTICE).
