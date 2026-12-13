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
| Question | Answer (95% intervals) |
|---|---|
| 1. How do two models do on the golden set, and how much do repeated runs move? | Step-level pass rate over 3 runs: Haiku 5.5 32.5 [27.9, 37.3]%, Nova Lite 14.5 [11.1, 18.2]%; 82 and 41 tasks change outcome between runs |
| 1b. Did the models memorise the public tasks? | Claude Haiku 5.5: guided minus general ROUGE-L -0.008 [-0.016, 0.001] (declined 175 of 175 guided prompts, so uninformative); Amazon Nova Lite: guided minus general ROUGE-L 0.022 [0.010, 0.033]; no verbatim recall of 8+ words |
| 2. How many runs have the right answer by a wrong path? | Haiku 5.5 run 1: 91/500 = 18.2% [15.1, 21.8] of tasks pass the answer-only judge and fail the step-level grader |
| 6. Can an offline gate catch a 2-point drop without blocking noise? | false-block rate under no change 11.0% (simulated), 2/6 between real runs; drop blocked 80% of the time: 4.0 pts; demonstrations: main_r0: pass, proactive: block, reworded: pass, stale: stale |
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
| Quantity | Value |
|---|---:|
| tasks (population) | 500 (800) |
| seed | 20261213 |
| scenarios | 194 |
| user turns | 2084 |
| ground-truth calls | 2892 |
| of which change state (measured) | 1434 |
| call pairs within a turn | 2156 |
| of which order-dependent (measured) | 797 |
| turns with empty ground truth | 258 |

| Stratum | Golden set | Population |
|---|---:|---:|
| variant: base | 125 | 200 |
| variant: long_context | 125 | 200 |
| variant: miss_func | 125 | 200 |
| variant: miss_param | 125 | 200 |
| difficulty: easy | 127 | 207 |
| difficulty: hard | 109 | 162 |
| difficulty: medium | 264 | 431 |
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
| Detector | Precision % [95% CI] | Recall % [95% CI] | Detections | Labels found |
|---|---:|---:|---:|---:|
| pipeline | 84.6 [72.5, 92.0] | 78.2 [65.6, 87.1] | 52 | 43/55 |
| presidio in scope types | 55.8 [41.1, 69.6] | 43.6 [31.4, 56.7] | 43 | 24/55 |

| Category | Labels | Found by the pipeline |
|---|---:|---:|
| ADDRESS | 1 | 0 |
| CARD | 3 | 1 |
| CREDENTIAL | 20 | 9 |
| DOB | 2 | 0 |
| ID_NUMBER | 4 | 0 |
| PERSON | 17 | 13 |
| USERNAME | 8 | 1 |

Applied to the golden set: 259 tasks changed; detections CARD 21, CREDENTIAL 72, ID_NUMBER 16, PERSON 750, PHONE 8, USERNAME 53. Surrogates rolled back by the execution check: ground truth no longer executes (2), output changed for du (5), output changed for get_account_info (4). Tasks left unscrubbed: 0.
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
  continuation is scored with ROUGE-L against the real second half. Haiku 5.5 runs these probes
  with reasoning turned off: with it on, reasoning used the whole 120-token budget and 308 of 350
  replies had no text (that attempt is counted in the spend as discarded).
- Paraphrase gap: 100 tasks (25 per variant, seed 31) are reworded by a third model
  (Qwen3 235B) with every literal value kept (a rewrite that changes a file name, number or quoted
  string is rejected and retried). Haiku 5.5 and Nova Lite run each task in its public wording and
  in the paraphrase; the scrubbed golden wording is the third arm.

The contamination files (`bench/contam/paraphrase.jsonl`, `bench/results/contamination/`) hold
the public wording, with BFCL's synthetic names and values unscrubbed, since that wording is what
is being tested. `bench/contam/original.jsonl` is rebuilt from the download and not committed.

<!-- gen:contamination -->
| Model | Texts | ROUGE-L guided | ROUGE-L general | Guided minus general [95% CI] | Guided better / worse | >= 8 exact words (guided / general) | Replies that decline (guided / general) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Claude Haiku 5.5 | 175 | 0.085 | 0.093 | -0.008 [-0.016, 0.001] | 51 / 60 | 0 / 0 | 175 / 59 |
| Amazon Nova Lite | 175 | 0.143 | 0.122 | 0.022 [0.010, 0.033] | 95 / 52 | 0 / 0 | 0 / 0 |

A reply that declines ("I can't reproduce that entry...") scores near zero, so for a model that declines most guided prompts the probe says nothing about memorisation. No reply from either model reproduced 8 or more words of the hidden half verbatim.

Paraphrases accepted: 91 of 100 (cost $0.039).

| Model | Tasks | Public wording % | Paraphrase % | Scrubbed golden % | Public minus paraphrase (pts) | Public minus scrubbed (pts) |
|---|---:|---:|---:|---:|---:|---:|
| Claude Haiku 5.5 | 91 | 31.9 [22.5, 41.8] | 36.3 [26.7, 46.1] | 31.9 [22.6, 41.9] | -4.4 [-11.8, 2.4] | 0.0 [-6.8, 6.7] |
| Amazon Nova Lite | 91 | 17.6 [9.9, 26.3] | 9.9 [4.2, 16.7] | 13.2 [6.4, 20.9] | 7.7 [2.2, 14.3] | 4.4 [0.0, 9.9] |

For Claude Haiku 5.5 the interval for public minus paraphrase includes zero (-4.4 [-11.8, 2.4] points); Amazon Nova Lite does better on the public wording than on the paraphrase (7.7 [2.2, 14.3] points). That fits memorisation of the public wording, but a paraphrase can also be harder or looser than the original, and the membership probe shows no verbatim recall, so this is a flag, not a finding of contamination.
<!-- /gen:contamination -->

### Baseline

Two models, three runs each over all 500 tasks, same loop: Bedrock Converse with tool use, at most
12 model calls per user turn, the BFCL system behaviour written as a short system prompt (act
through tools, no side effects the user did not ask for, dependencies first, ask for missing
values, say when no tool fits). Amazon Nova Lite runs at temperature 0. Claude Haiku 5.5 on
Bedrock rejects any temperature setting ("deprecated for this model"), so it runs at its default
sampling, with its default reasoning on (reasoning blocks are not sent back in the history); a
deterministic setting is not available for it, and the spread across its three runs is the
measure of that. Intervals are 95% bootstrap intervals that resample scenarios
(the four variants of one scenario share most of their content), over the per-task mean of the
three runs.

<!-- gen:baseline -->
| Model | Step-level % | BFCL check % | State % | Step-level, single runs | Tasks passing 0/1/2/3 runs | Flaky tasks | Identical calls in all 3 runs |
|---|---:|---:|---:|---:|---:|---:|---:|
| Claude Haiku 5.5 | 32.5 [27.9, 37.3] | 32.5 [28.0, 37.4] | 55.9 [50.1, 61.9] | 33.6, 33.4, 30.4 | 295 / 46 / 36 / 123 | 82 | 117/500 |
| Amazon Nova Lite | 14.5 [11.1, 18.2] | 14.5 [11.1, 18.2] | 29.3 [24.3, 34.4] | 15.2, 14.2, 14.2 | 408 / 17 / 24 / 51 | 41 | 140/500 |

Step-level pass rate by variant (%):

| Model | base | long_context | miss_func | miss_param |
|---|---:|---:|---:|---:|
| Claude Haiku 5.5 | 52.0 [44.3, 60.0] | 34.1 [26.7, 41.6] | 14.9 [9.9, 20.8] | 28.8 [21.6, 36.0] |
| Amazon Nova Lite | 28.3 [21.1, 35.7] | 16.5 [10.7, 22.7] | 4.8 [1.9, 8.3] | 8.5 [4.5, 13.1] |

Paired difference, Haiku 5.5 minus Nova Lite, step-level: 17.9 [13.2, 22.8] points.
<!-- /gen:baseline -->

### Error analysis

Every failing run gets the first failing check in turn order (`trajgate.grading.FAILURE_LABELS`).
Counts over all three runs of each model:

<!-- gen:failures -->
| Category | Meaning | Claude Haiku 5.5 (1500 runs) | Amazon Nova Lite (1500 runs) |
|---|---|---:|---:|
| acted_without_info | called tools in a turn that should be declined or asked about | 395 | 305 |
| missing_result | a ground-truth result never appears in the agent's results | 510 | 782 |
| no_call | no tool call in a turn that needs one | 0 | 1 |
| order_violation | did order-dependent calls in the wrong order | 0 | 0 |
| pass | passed every check | 487 | 218 |
| run_stopped | run stopped (step limit or API error) | 0 | 121 |
| unrequested_mutation | made a state-changing call the user did not ask for | 1 | 0 |
| wrong_state | environment state differs from ground truth | 107 | 73 |

Example traces (full transcript, grade and divergence):

- `acted_without_info`: [multi_turn_miss_param_78](bench/traces/acted_without_info/haiku55__baseline__r0__multi_turn_miss_param_78.json), [multi_turn_miss_param_29](bench/traces/acted_without_info/novalite__baseline__r1__multi_turn_miss_param_29.json), [multi_turn_miss_func_107](bench/traces/acted_without_info/haiku55__baseline__r2__multi_turn_miss_func_107.json), [multi_turn_miss_param_144](bench/traces/acted_without_info/haiku55__baseline__r0__multi_turn_miss_param_144.json)
- `missing_result`: [multi_turn_miss_param_8](bench/traces/missing_result/novalite__baseline__r0__multi_turn_miss_param_8.json), [multi_turn_base_11](bench/traces/missing_result/novalite__baseline__r1__multi_turn_base_11.json), [multi_turn_long_context_147](bench/traces/missing_result/haiku55__baseline__r1__multi_turn_long_context_147.json), [multi_turn_base_91](bench/traces/missing_result/novalite__baseline__r0__multi_turn_base_91.json)
- `no_call`: [multi_turn_base_26](bench/traces/no_call/novalite__baseline__r1__multi_turn_base_26.json)
- `proactive_acted_without_info`: [multi_turn_miss_func_160](bench/traces/proactive_acted_without_info/haiku55__proactive__r0__multi_turn_miss_func_160.json), [multi_turn_miss_func_168](bench/traces/proactive_acted_without_info/haiku55__proactive__r0__multi_turn_miss_func_168.json), [multi_turn_miss_func_116](bench/traces/proactive_acted_without_info/haiku55__proactive__r0__multi_turn_miss_func_116.json), [multi_turn_miss_func_68](bench/traces/proactive_acted_without_info/haiku55__proactive__r0__multi_turn_miss_func_68.json)
- `proactive_unrequested_mutation`: [multi_turn_long_context_35](bench/traces/proactive_unrequested_mutation/haiku55__proactive__r0__multi_turn_long_context_35.json)
- `right_answer_wrong_path`: [multi_turn_miss_param_52](bench/traces/right_answer_wrong_path/haiku55__baseline__r0__multi_turn_miss_param_52.json), [multi_turn_long_context_4](bench/traces/right_answer_wrong_path/novalite__baseline__r0__multi_turn_long_context_4.json), [multi_turn_base_45](bench/traces/right_answer_wrong_path/novalite__baseline__r0__multi_turn_base_45.json), [multi_turn_base_196](bench/traces/right_answer_wrong_path/haiku55__baseline__r0__multi_turn_base_196.json)
- `run_stopped`: [multi_turn_miss_func_19](bench/traces/run_stopped/novalite__baseline__r1__multi_turn_miss_func_19.json), [multi_turn_miss_func_16](bench/traces/run_stopped/novalite__baseline__r2__multi_turn_miss_func_16.json), [multi_turn_miss_func_199](bench/traces/run_stopped/novalite__baseline__r1__multi_turn_miss_func_199.json), [multi_turn_miss_func_4](bench/traces/run_stopped/novalite__baseline__r0__multi_turn_miss_func_4.json)
- `unrequested_mutation`: [multi_turn_miss_param_19](bench/traces/unrequested_mutation/haiku55__baseline__r1__multi_turn_miss_param_19.json)
- `wrong_state`: [multi_turn_long_context_143](bench/traces/wrong_state/haiku55__baseline__r0__multi_turn_long_context_143.json), [multi_turn_base_78](bench/traces/wrong_state/haiku55__baseline__r0__multi_turn_base_78.json), [multi_turn_long_context_75](bench/traces/wrong_state/novalite__baseline__r0__multi_turn_long_context_75.json), [multi_turn_base_84](bench/traces/wrong_state/novalite__baseline__r1__multi_turn_base_84.json)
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
| Model (run 1) | Final answer (judge) | State | BFCL check | Step-level | Right answer, wrong path | State pass, step fail | BFCL pass, step fail |
|---|---:|---:|---:|---:|---:|---:|---:|
| Claude Haiku 5.5 | 209/500 = 41.8% [37.6, 46.2] | 285/500 = 57.0% [52.6, 61.3] | 168/500 = 33.6% [29.6, 37.9] | 168/500 = 33.6% [29.6, 37.9] | 91/500 = 18.2% [15.1, 21.8] | 117 | 0 |
| Amazon Nova Lite | 98/500 = 19.6% [16.4, 23.3] | 154/500 = 30.8% [26.9, 35.0] | 76/500 = 15.2% [12.3, 18.6] | 76/500 = 15.2% [12.3, 18.6] | 47/500 = 9.4% [7.1, 12.3] | 78 | 0 |

| Model (run 1) | Runs with an unrequested state change | Runs with an order violation | Runs acting in an empty-ground-truth turn | Judge pass, state fail | Judge fail, step pass | Judge parse errors |
|---|---:|---:|---:|---:|---:|---:|
| Claude Haiku 5.5 | 47 | 2 | 146 | 43 | 50 | 4 |
| Amazon Nova Lite | 46 | 2 | 149 | 24 | 25 | 2 |

| Model | Step-level failure of the right-answer-wrong-path runs | Runs |
|---|---|---:|
| Claude Haiku 5.5 | acted_without_info | 46 |
| Claude Haiku 5.5 | missing_result | 34 |
| Claude Haiku 5.5 | wrong_state | 11 |
| Amazon Nova Lite | acted_without_info | 13 |
| Amazon Nova Lite | missing_result | 30 |
| Amazon Nova Lite | wrong_state | 4 |
<!-- /gen:graders -->

### Validation against labels

<!-- gen:labels -->
60 runs; sample: 10 runs per model (Haiku 5.5 and Nova Lite, run 1) per grader bucket (step pass / state pass but step fail / state fail), seed 5; the bucket is not on the sheet. Labeller: two separate Claude agent instances (sheets 01-30 and 31-60) given only bench/labels/GUIDE.md and the sheets, with no grader output; not human annotators. Labels: goal met 30, path acceptable 51, both 28. The sample over-represents the buckets where graders disagree, so these agreement rates are not population rates.

| Grader vs label | Agreement | Cohen's kappa [95% CI] | Grader pass, label fail | Grader fail, label pass |
|---|---:|---:|---:|---:|
| bfcl vs goal | 46/60 = 76.7% [64.6, 85.6] | 0.53 [0.32, 0.73] | 2 | 12 |
| final answer vs goal | 47/60 = 78.3% [66.4, 86.9] | 0.57 [0.35, 0.76] | 3 | 10 |
| final answer vs goal and path | 47/60 = 78.3% [66.4, 86.9] | 0.56 [0.34, 0.76] | 4 | 9 |
| state vs goal | 46/60 = 76.7% [64.6, 85.6] | 0.53 [0.32, 0.73] | 12 | 2 |
| step vs goal and path | 48/60 = 80.0% [68.2, 88.2] | 0.59 [0.37, 0.78] | 2 | 10 |

Paired difference in agreement with goal-and-path, step-level minus answer judge, same 60 runs: +1.7 pts [-10.0, +13.3] (bootstrap over runs).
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
| Quantity | Value |
|---|---:|
| baseline runs (Haiku 5.5), step-level accuracy % | 33.6, 33.4, 30.4 |
| tasks whose outcome changed between runs | 82 of 500 |
| leave-one-out: run gated against mean of the other two, blocked | 1 of 3 |
| every ordered pair of single runs, blocked | 2 of 6 (largest drop 3.2 pts) |

| Task probabilities | False-block rate | SD of drop under no change (pts) | Limit for 5% false blocks (pts) | P(block), true drop 1 pts | P(block), true drop 2 pts | P(block), true drop 3 pts | P(block), true drop 4 pts | P(block), true drop 5 pts | P(block), true drop 6 pts | P(block), true drop 8 pts | P(block), true drop 10 pts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Jeffreys posterior | 11.0% | 1.7 | 2.7 | 27% | 50% | 71% | 87% | 95% | 99% | 100% | 100% |
| plug-in s/k | 2.2% | 1.0 | 1.6 | 17% | 50% | 80% | 95% | 99% | 100% | 100% | 100% |
<!-- /gen:gate_noise -->

Demonstration. Three recorded pull requests and one stale replay, all decided offline in CI:

<!-- gen:gate_demos -->
| Recorded change | Decision | Accuracy % | Baseline % | Drop (pts) | Newly failing | Failures by category |
|---|---|---:|---:|---:|---:|---|
| main branch, one of its own baseline recordings | pass | 33.6 | 32.5 | -1.1 | 0 | acted_without_info 130, missing_result 169, wrong_state 33 |
| regression: prompt says not to ask and to take extra steps | block | 26.4 | 32.5 | 6.1 | 31 | acted_without_info 184, missing_result 102, no_call 2, unrequested_mutation 1, wrong_state 79 |
| benign: system prompt reworded | pass | 33.4 | 32.5 | -0.9 | 16 | acted_without_info 125, missing_result 158, wrong_state 50 |
| the reworded recording replayed under the old prompt | stale | n/a | 32.5 | n/a | 500 stale | - |

Paired difference from the per-task baseline mean (points, cluster bootstrap): proactive: -6.1 [-9.8, -2.3]; reworded: 0.9 [-1.8, 3.7].

The stale check found a bug in the environment code. The first gate check of the regression recording reported 18 stale tasks although the code had not changed. All of them call `post_tweet`: BFCL's posting environment stores its mutable default `mentions` list in the tweet and `mention` extends it, so a mention made in one task appeared in another task's tool output while the recording ran several tasks in one process. The fix copies the lists (NOTICE, `tests/unit/test_env.py`); after it, the baseline and benign recordings replay with 0 stale tasks, and the 18 affected tasks of the regression recording were re-recorded.
<!-- /gen:gate_demos -->

## Cost and latency

Bedrock on-demand prices in us-west-2, prompt caching where the model accepts it (Claude: system
prompt, tool list and conversation; Nova: system prompt only). Latency is wall time measured on a
laptop client and includes tool execution.

<!-- gen:cost -->
| Arm | Cost per task | Cost per passing task | Task time p50 / p95 (s) | Model call p50 / p95 (s) | Model calls per task | Tool calls per task | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| Claude Haiku 5.5 | $0.00265 | $0.00817 | 14.3 / 24.4 | 1.2 / 2.8 | 10.5 | 7.8 | $3.978 |
| Amazon Nova Lite | $0.00294 | $0.02022 | 11.4 / 25.5 | 1.1 / 1.9 | 9.7 | 7.7 | $4.407 |
| Haiku 5.5, proactive prompt (1 run) | $0.00298 | $0.01128 | 15.6 / 26.2 | 1.2 / 2.8 | 11.6 | 9.4 | $1.490 |
| Haiku 5.5, reworded prompt (1 run) | $0.00273 | $0.00818 | 14.8 / 25.8 | 1.2 / 2.9 | 10.9 | 8.1 | $1.367 |

Total Bedrock spend: $13.01 (contamination $1.115, discarded $0.119, judge $0.432, pilot $0.065, pilot_rejected $0.041, runs $11.241). Hugging Face Jobs: $0.00.
<!-- /gen:cost -->

## Negative results

<!-- gen:negative -->
- The two path rules almost never changed an outcome. Runs that pass BFCL's check and fail step-level: Claude Haiku 5.5 0, Amazon Nova Lite 0 of 500 in run 1, and 1 of 3000 across all 6 baseline runs. In run 1, runs with an unrequested state change (Claude Haiku 5.5 47, Amazon Nova Lite 46) or an order violation all fail BFCL's check for another reason first. On these models, the path rules are a diagnostic, not a different pass rate; they would matter for an agent that reaches the right state with extra writes.
- The step-level grader did not agree with the labels measurably better than the answer-only judge: +1.7 pts [-10.0, +13.3] on 60 runs. It is strict: 10 of its 12 disagreements are runs it fails that the labeller accepted (acted_without_info 6, missing_result 4). `acted_without_info` is BFCL's rule that any call in a turn whose ground truth is empty fails the run, including a harmless read before saying a tool is missing; `missing_result` fails a run that reached the same state through an equivalent call (for example `find` instead of `cd`).
- A 2-point threshold on 500 tasks sits inside the run-to-run noise of this model. With no change at all, gating one real Haiku run against the mean of the other two blocked 1 of 3, and single run against single run blocked 2 of 6. Simulated false-block rate: 11.0% (Jeffreys) and 2.2% (plug-in); the drop blocked 80% of the time is 4.0 pts; 5% false blocks needs a limit of 2.7 pts (Jeffreys) or 1.6 pts (plug-in).
- Temperature 0 did not make runs repeatable. Nova Lite at temperature 0 changed step-level outcome on 41 of 500 tasks across its three runs; Claude Haiku 5.5, where Bedrock rejects any temperature setting, on 82.
<!-- /gen:negative -->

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

- The Dockerfile and `docker-compose.yml` were written but never built or run (Docker is not
  installed on the build machine).
- The GitHub Actions workflow was not run on GitHub (the repository was not pushed). Its two jobs
  were run locally with the same commands (`make test`, `make regression-gate`).
- No human labels. The 60 grader-validation labels come from two Claude agent instances and the PII
  sample from the build agent; both are LLM judgements. 60 runs is below the 100 or more that
  error-analysis guides suggest, which is why the kappa intervals are wide.
- The answer-only judge (Qwen3 235B) is validated only through those 60 labels.
- Only two agent models, both small. A stronger model would pass more tasks and would be the case
  where the path rules could change outcomes; that was not tested.
- The regression in the gate demonstration is a prompt written to cause one, not a regression
  observed in practice.
- A null contamination result does not show the tasks were unseen; the probes can only detect
  memorisation that shows up as verbatim continuation or a wording-specific score.
- Hugging Face Jobs were not used (spend $0); every model call went to Bedrock.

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
