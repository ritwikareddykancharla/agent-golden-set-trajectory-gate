# System design

![architecture](architecture.svg)

## Goal

Three uses of one dataset and one execution engine:

1. a golden set of multi-turn tool-use tasks with executable ground truth, measured baselines
   and documented provenance (sampling, PII scrubbing, contamination);
2. a grader that fails a run for how it reached the result, not only for the result;
3. a CI gate that decides on a pull request from recordings, with no model and no credentials.

## Components

| Module | Responsibility |
|---|---|
| `bench/download_data.py` | Fetches 27 BFCL files at a pinned commit and checks each sha256. |
| `trajgate.sampling` | Loads the 800 multi-turn tasks, assigns difficulty from ground-truth call count, draws an equal number per variant with largest-remainder allocation over (domain, difficulty), fixed seed. |
| `trajgate.pii` | Presidio + spaCy on an entity subset, an allow-list built from the API vocabulary, keyed patterns for credentials, user names, passport and CVV values; consistent surrogates across turns, initial configuration and ground truth; a scrubbed task is re-executed and a surrogate that changes any ground-truth output is rolled back. |
| `trajgate.env` | Builds the BFCL Python classes from a task's initial configuration, executes one call, snapshots public state before and after (that difference is what "changes state" means everywhere), parses ground-truth call strings with `ast`. |
| `trajgate.agent` | The agent loop: Bedrock Converse with tool use, at most 12 model calls per user turn, tool outputs capped at 20,000 characters, every step recorded with the hash of the request that produced it. |
| `trajgate.llm` | `BedrockClient` (global limit of 6 requests in flight, backoff on throttling, prompt caching where the model accepts it), `ReplayClient` (serves recorded responses and raises `ReplayMismatch` when the request hash differs), `ScriptedClient` for tests. |
| `trajgate.grading` | Ground-truth rollout, agent rollout (re-execution), the state, BFCL and step-level checks, order-dependence by execution, first divergence and state diff. |
| `trajgate.judge` | The answer-only LLM judge (sees requests, replies and the reference, not the calls). |
| `trajgate.gate` | Replays a recording through the current code, grades it, compares with stored per-task baseline pass rates, decides pass, block or stale. |
| `trajgate.gatestats` | False-block rate and power of the gate from repeated runs (empirical and simulated). |
| `trajgate.api` | FastAPI service over the same code; serves the UI. |
| `bench/analyze.py` | Re-grades every recorded run and writes `bench/results/results.json` and `bench/traces/`. |
| `bench/render_readme.py`, `bench/export_ui.py` | Fill the README tables and the UI data from `results.json`. |

## Data flow

1. Download (pinned, checksummed) -> sample -> scrub -> `bench/dataset/golden.jsonl` and `manifest.json`.
2. `bench/run_bench.py` runs a model over the golden set and appends one JSON line per task to
   `bench/results/runs/<model>__<prompt>__r<k>.jsonl.gz`. A line holds every model response, the
   request hash, every tool call with its output and whether it changed state, token usage, cost
   and latency. Runs are resumable and stop at a budget.
3. Grading never trusts the recorded tool outputs: it re-executes the recorded calls against a
   fresh environment, so a change to an environment class is reflected in grades.
4. The gate replays the recorded model responses through the current agent code. Because the
   code must rebuild the same requests (same system prompt, tool schemas, messages, tool outputs),
   the replay verifies that the recording describes the code under test. Tool outputs are
   recomputed, so if the code changes what a tool returns, the next request differs and the
   recording is stale.

## Why record-and-replay rather than calling a model in CI

| Option | Cost per PR | Needs credentials in CI | Deterministic | Tests the PR's code |
|---|---|---|---|---|
| Call the model in CI | one golden-set run | yes | no | yes |
| Replay recordings, no hash check | zero | no | yes | no: a stale recording passes silently |
| Replay with request-hash check (this repo) | zero in CI; one recording per agent change, made by the author | no | yes | yes, or fails as stale |

The cost of this choice is that someone with model access records the golden set for every change
to the prompt, tool definitions or loop. The gate makes that explicit rather than letting an old
recording pass.

## Graders

| Grader | Passes a run when | Sees |
|---|---|---|
| Final answer | every reply is consistent with the reference outputs (LLM judge) | requests, replies, reference calls and outputs |
| State | after every turn the environment's public state equals the ground truth's | the executed calls |
| BFCL check | state, plus every ground-truth output appears among the agent's outputs, plus no calls in turns whose ground truth is empty | the executed calls |
| Step-level | BFCL check, plus no state-changing call beyond those the ground truth makes (counted per function per turn), plus no dependent pair of ground-truth calls executed in the wrong order | the executed calls |

Order dependence is not read from the ground-truth sequence. For every pair of ground-truth calls
in a turn, the pair is executed in both orders from the state before the turn; the pair is
dependent if the final state or either output differs. A run violates the order only if the last
successful exact match of the later call precedes the first successful exact match of the earlier
one, so re-reading a value after writing it is not a violation.

## Failure modes handled

| Failure | Handling |
|---|---|
| Bedrock throttling | exponential backoff with jitter; at most 6 requests in flight across all threads |
| Model returns no text | recorded as "(empty reply)" so the conversation stays valid |
| Loop does not converge | 12 model calls per turn, then the run is marked `force_quit` and fails every grader |
| Tool raises | the error text is returned to the model as the tool result and recorded with `error: true` |
| Recording does not match code | `ReplayMismatch`; the gate reports stale, never pass |
| A surrogate breaks a task | execution check rolls the surrogate back |
| Budget | every runner reads the recorded spend before starting a task and stops at `--budget` |

## Isolation

Tools are BFCL's Python simulations of a file system, a trading account, a vehicle, a ticketing
system, a messaging service, a travel booking system and a math library. They hold their state in
memory, make no network calls and touch no files, so they run in process with no sandbox. Docker
files are provided for the service but were not built (Docker is not installed on the machine this
ran on).
