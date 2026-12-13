"""Fill the generated blocks of README.md from bench/results/results.json.

    uv run python -m bench.render_readme

A block is the text between ``<!-- gen:NAME -->`` and ``<!-- /gen:NAME -->``. Nothing else in
the README is touched.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
RESULTS = ROOT / "bench" / "results" / "results.json"
NAME = {"haiku55": "Claude Haiku 5.5", "novalite": "Amazon Nova Lite"}


def f1(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.1f}"


def ci(o: dict[str, Any] | None) -> str:
    return "n/a" if not o else f"{f1(o['mean'])} [{f1(o['lo'])}, {f1(o['hi'])}]"


def wci(o: dict[str, Any] | None) -> str:
    return "n/a" if not o else f"{o['k']}/{o['n']} = {f1(o['pct'])}% [{f1(o['lo'])}, {f1(o['hi'])}]"


def table(head: list[str], rows: list[list[Any]], align: str | None = None) -> str:
    al = align or "l" + "r" * (len(head) - 1)
    sep = ["---:" if a == "r" else "---" for a in al]
    out = ["| " + " | ".join(head) + " |", "|" + "|".join(sep) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def models(R: dict[str, Any]) -> list[str]:
    return [m for m in NAME if m in R["baseline"]]


def headline(R: dict[str, Any]) -> str:
    B, G, g, c = R["baseline"], R["graders"], R["gate"], R["contamination"]
    rows = []
    if "haiku55" in B and "novalite" in B:
        rows.append(["1. How do two models do on the golden set, and how much do repeated runs move?",
                     f"Step-level pass rate over 3 runs: Haiku 5.5 {ci(B['haiku55']['step'])}%, Nova Lite {ci(B['novalite']['step'])}%; "
                     f"{B['haiku55']['flaky_tasks']} and {B['novalite']['flaky_tasks']} tasks change outcome between runs"])
    cont = c.get("continuation", {})
    if cont:
        rows.append(["1b. Did the models memorise the public tasks?",
                     "; ".join(f"{NAME.get(m, m)}: guided minus general ROUGE-L {x['diff']:.3f} [{x['diff_lo']:.3f}, {x['diff_hi']:.3f}]"
                               + (f" (declined {x['declined_guided']} of {x['texts']} guided prompts, so uninformative)"
                                  if x.get("declined_guided", 0) > x["texts"] / 2 else "")
                               for m, x in cont.items())
                     + ("; no verbatim recall of 8+ words" if all(x["exact_8_words_guided"] == 0 for x in cont.values()) else "")])
    if "haiku55" in G and G["haiku55"].get("final_answer"):
        x = G["haiku55"]
        rows.append(["2. How many runs have the right answer by a wrong path?",
                     f"Haiku 5.5 run 1: {wci(x['right_answer_wrong_path'])} of tasks pass the answer-only judge and fail the step-level grader"])
    if g:
        rep = g.get("reports", {})
        dec = ", ".join(f"{k}: {v['decision']}" for k, v in rep.items())
        rows.append(["6. Can an offline gate catch a 2-point drop without blocking noise?",
                     f"false-block rate under no change {f1(100 * g['simulated_posterior']['false_block_rate'])}% (simulated), "
                     f"{g['empirical']['pair_blocks']}/{g['empirical']['pairs']} between real runs; drop blocked 80% of the time: "
                     f"{g['simulated_posterior']['min_detectable_drop_80_pts']} pts; demonstrations: {dec}"])
    return table(["Question", "Answer (95% intervals)"], rows, "ll")


def dataset(R: dict[str, Any]) -> str:
    d = R["dataset"]
    rows = [[f"variant: {k}", v, d["population_strata"]["variant"][k]] for k, v in d["strata"]["variant"].items()]
    rows += [[f"difficulty: {k}", v, d["population_strata"]["difficulty"][k]] for k, v in d["strata"]["difficulty"].items()]
    facts = table(["Quantity", "Value"], [
        ["tasks (population)", f"{d['n']} ({d['population']})"], ["seed", d["seed"]], ["scenarios", d["scenarios"]],
        ["user turns", d["turns"]], ["ground-truth calls", d["ground_truth_calls"]],
        ["of which change state (measured)", d["ground_truth_state_changing_calls"]],
        ["call pairs within a turn", d["ground_truth_call_pairs_within_turn"]],
        ["of which order-dependent (measured)", d["ground_truth_order_dependent_pairs"]],
        ["turns with empty ground truth", d["empty_ground_truth_turns"]],
    ])
    return facts + "\n\n" + table(["Stratum", "Golden set", "Population"], rows)


def pii(R: dict[str, Any]) -> str:
    p, d = R["pii"], R["dataset"]["pii"]
    rows = []
    for name, x in p["configs"].items():
        rows.append([name.replace("_", " "), f"{100 * x['precision']:.1f} [{100 * x['precision_ci'][0]:.1f}, {100 * x['precision_ci'][1]:.1f}]",
                     f"{100 * x['recall']:.1f} [{100 * x['recall_ci'][0]:.1f}, {100 * x['recall_ci'][1]:.1f}]",
                     x["detections"], f"{x['labels_found']}/{x['labels']}"])
    t1 = table(["Detector", "Precision % [95% CI]", "Recall % [95% CI]", "Detections", "Labels found"], rows)
    last = list(p["configs"].values())[-1]
    rc = last.get("recall_by_category", {})
    t2 = table(["Category", "Labels", "Found by the pipeline"], [[k, v["labels"], v["found"]] for k, v in rc.items()])
    det = ", ".join(f"{k} {v}" for k, v in d["detections_by_category"].items())
    rej = ", ".join(f"{k} ({v})" for k, v in d["surrogates_rejected_by_execution_check"].items())
    return (t1 + "\n\n" + t2 + f"\n\nApplied to the golden set: {d['tasks_changed']} tasks changed; detections {det}. "
            f"Surrogates rolled back by the execution check: {rej}. Tasks left unscrubbed: {len(d['tasks_left_unscrubbed_after_check'])}.")


def contamination(R: dict[str, Any]) -> str:
    c = R["contamination"]
    out = []
    if c["continuation"]:
        out.append(table(["Model", "Texts", "ROUGE-L guided", "ROUGE-L general", "Guided minus general [95% CI]",
                          "Guided better / worse", ">= 8 exact words (guided / general)", "Replies that decline (guided / general)"],
                         [[NAME.get(m, m), x["texts"], f"{x['rouge_l_guided']:.3f}", f"{x['rouge_l_general']:.3f}",
                           f"{x['diff']:.3f} [{x['diff_lo']:.3f}, {x['diff_hi']:.3f}]", f"{x['guided_wins']} / {x['general_wins']}",
                           f"{x['exact_8_words_guided']} / {x['exact_8_words_general']}",
                           f"{x.get('declined_guided', 0)} / {x.get('declined_general', 0)}"] for m, x in c["continuation"].items()]))
        out.append("A reply that declines (\"I can't reproduce that entry...\") scores near zero, so for a model that declines most "
                   "guided prompts the probe says nothing about memorisation. No reply from either model reproduced 8 or more "
                   "words of the hidden half verbatim." if all(x["exact_8_words_guided"] == 0 and x["exact_8_words_general"] == 0
                                                                for x in c["continuation"].values()) else
                   "A reply that declines scores near zero, so for a model that declines most guided prompts the probe says "
                   "nothing about memorisation.")
    else:
        out.append("Membership probe: not run.")
    pm = [m for m in c["paraphrase"] if m != "generated"]
    if pm:
        gen = c["paraphrase"]["generated"]
        out.append(f"Paraphrases accepted: {gen['accepted']} of {gen['subset']} (cost ${gen['cost_usd']:.3f}).")
        out.append(table(["Model", "Tasks", "Public wording %", "Paraphrase %", "Scrubbed golden %", "Public minus paraphrase (pts)",
                          "Public minus scrubbed (pts)"],
                         [[NAME.get(m, m), x["tasks"], ci(x["public"]), ci(x["paraphrase"]), ci(x["scrubbed_golden"]),
                           ci(x["public_minus_paraphrase"]), ci(x["public_minus_scrubbed"])] for m in pm for x in [c["paraphrase"][m]]]))
        notes = []
        for m in pm:
            d = c["paraphrase"][m]["public_minus_paraphrase"]
            if d["lo"] > 0:
                notes.append(f"{NAME.get(m, m)} does better on the public wording than on the paraphrase ({ci(d)} points). "
                             "That fits memorisation of the public wording, but a paraphrase can also be harder or looser "
                             "than the original, and the membership probe shows no verbatim recall, so this is a flag, "
                             "not a finding of contamination")
            elif d["hi"] < 0:
                notes.append(f"{NAME.get(m, m)} does worse on the public wording than on the paraphrase ({ci(d)} points)")
            else:
                notes.append(f"for {NAME.get(m, m)} the interval for public minus paraphrase includes zero ({ci(d)} points)")
        text = "; ".join(notes) + "."
        out.append(text[0].upper() + text[1:])
    else:
        out.append("Paraphrase gap: not run.")
    return "\n\n".join(out)


def baseline(R: dict[str, Any]) -> str:
    B = R["baseline"]
    rows = []
    for m in models(R):
        x = B[m]
        k = x["passes_of_k"]
        rows.append([NAME[m], ci(x["step"]), ci(x["bfcl"]), ci(x["state"]), ", ".join(f1(v) for v in x["step"]["per_run"]),
                     " / ".join(str(k[str(i)]) for i in range(len(k))), x["flaky_tasks"], f"{x['identical_calls_all_runs']}/{x['tasks']}"])
    t = table(["Model", "Step-level %", "BFCL check %", "State %", "Step-level, single runs", "Tasks passing 0/1/2/3 runs",
               "Flaky tasks", "Identical calls in all 3 runs"], rows)
    v = table(["Model"] + list(B[models(R)[0]]["by_variant"]),
              [[NAME[m]] + [ci(B[m]["by_variant"][k]) for k in B[m]["by_variant"]] for m in models(R)])
    extra = ""
    if "paired_haiku_minus_nova_step" in B:
        extra = f"\n\nPaired difference, Haiku 5.5 minus Nova Lite, step-level: {ci(B['paired_haiku_minus_nova_step'])} points."
    return t + "\n\nStep-level pass rate by variant (%):\n\n" + v + extra


def graders(R: dict[str, Any]) -> str:
    G = R["graders"]
    rows = []
    for m, x in G.items():
        rows.append([NAME.get(m, m), wci(x.get("final_answer")), wci(x["state"]), wci(x["bfcl"]), wci(x["step"]),
                     wci(x.get("right_answer_wrong_path")), x["state_pass_step_fail"], x["bfcl_pass_step_fail"]])
    t = table(["Model (run 1)", "Final answer (judge)", "State", "BFCL check", "Step-level", "Right answer, wrong path",
               "State pass, step fail", "BFCL pass, step fail"], rows)
    rows2 = []
    for m, x in G.items():
        rows2.append([NAME.get(m, m), x["runs_with_unrequested_mutation"], x["runs_with_order_violation"],
                      x["runs_with_calls_in_empty_turn"], x.get("right_answer_wrong_state", "n/a"), x.get("wrong_answer_right_path", "n/a"),
                      x.get("judge_parse_errors", "n/a")])
    t2 = table(["Model (run 1)", "Runs with an unrequested state change", "Runs with an order violation",
                "Runs acting in an empty-ground-truth turn", "Judge pass, state fail", "Judge fail, step pass", "Judge parse errors"], rows2)
    by = []
    for m, x in G.items():
        for k, v in x.get("right_answer_wrong_path_by_failure", {}).items():
            by.append([NAME.get(m, m), k, v])
    t3 = table(["Model", "Step-level failure of the right-answer-wrong-path runs", "Runs"], by, "llr") if by else ""
    return "\n\n".join(s for s in [t, t2, t3] if s)


def failures(R: dict[str, Any]) -> str:
    F = R["failures"]
    ms = list(F["by_model"])
    rows = [[k, F["labels"][k]] + [F["by_model"][m]["counts"][k] for m in ms] for k in F["labels"]]
    tr = R.get("traces", {})
    t = table(["Category", "Meaning"] + [f"{NAME.get(m, m)} ({F['by_model'][m]['runs']} runs)" for m in ms], rows, "ll" + "r" * len(ms))
    links = "\n".join(f"- `{k}`: " + ", ".join(f"[{Path(p).stem.split('__')[-1]}](bench/traces/{p})" for p in v) for k, v in tr.items())
    return t + "\n\nExample traces (full transcript, grade and divergence):\n\n" + links


def labels(R: dict[str, Any]) -> str:
    L = R.get("labels")
    if not L:
        return "Not collected."
    keys = [k for k, v in L.items() if isinstance(v, dict) and "kappa" in v]
    rows = [[k.replace("_", " "), wci(L[k]["agreement"]), f"{L[k]['kappa']:.2f} [{L[k]['kappa_lo']:.2f}, {L[k]['kappa_hi']:.2f}]",
             L[k]["grader_pass_label_fail"], L[k]["grader_fail_label_pass"]] for k in keys]
    c = L["label_counts"]
    head = (f"{L['n']} runs; sample: {L['sample']}. Labeller: {L['labeller']}. Labels: goal met {c['goal_met']}, "
            f"path acceptable {c['path_ok']}, both {c['both']}. The sample over-represents the buckets where graders "
            "disagree, so these agreement rates are not population rates.\n\n")
    t = table(["Grader vs label", "Agreement", "Cohen's kappa [95% CI]", "Grader pass, label fail", "Grader fail, label pass"], rows)
    d = L.get("step_minus_judge_agreement_pts")
    if d:
        t += (f"\n\nPaired difference in agreement with goal-and-path, step-level minus answer judge, same 60 runs: "
              f"{d['mean']:+.1f} pts [{d['lo']:+.1f}, {d['hi']:+.1f}] (bootstrap over runs).")
    return head + t


def gate_noise(R: dict[str, Any]) -> str:
    g = R["gate"]
    if not g:
        return "Not run."
    e, sp, su = g["empirical"], g["simulated_posterior"], g["simulated_plugin"]
    t = table(["Quantity", "Value"], [
        ["baseline runs (Haiku 5.5), step-level accuracy %", ", ".join(f1(v) for v in e["accuracy_per_run"])],
        ["tasks whose outcome changed between runs", f"{sp['flaky_tasks']} of {g['tasks']}"],
        ["leave-one-out: run gated against mean of the other two, blocked", f"{e['leave_one_out_blocks']} of {len(e['leave_one_out'])}"],
        ["every ordered pair of single runs, blocked", f"{e['pair_blocks']} of {e['pairs']} (largest drop {f1(e['max_pair_drop_pts'])} pts)"],
    ], "lr")
    deltas = sorted(sp["power"], key=float)
    t2 = table(["Task probabilities", "False-block rate", "SD of drop under no change (pts)", "Limit for 5% false blocks (pts)"]
               + [f"P(block), true drop {d} pts" for d in deltas],
               [["Jeffreys posterior", f"{100 * sp['false_block_rate']:.1f}%", f1(sp["null_drop_sd_pts"]), f1(g["limit_for_5pct_false_blocks_posterior"])]
                + [f"{100 * sp['power'][d]:.0f}%" for d in deltas],
                ["plug-in s/k", f"{100 * su['false_block_rate']:.1f}%", f1(su["null_drop_sd_pts"]), f1(g["limit_for_5pct_false_blocks_plugin"])]
                + [f"{100 * su['power'][d]:.0f}%" for d in deltas]])
    return t + "\n\n" + t2


def gate_demos(R: dict[str, Any]) -> str:
    g = R["gate"]
    if not g or not g.get("reports"):
        return "Not run."
    names = {"main_r0": "main branch, one of its own baseline recordings", "reworded": "benign: system prompt reworded",
             "proactive": "regression: prompt says not to ask and to take extra steps",
             "stale": "the reworded recording replayed under the old prompt"}
    rows = []
    for k, x in g["reports"].items():
        stale = x["decision"] == "stale"
        rows.append([names.get(k, k), x["decision"], "n/a" if stale else f1(x["candidate_accuracy"]), f1(x["baseline_accuracy"]),
                     "n/a" if stale else f1(x["drop_pts"]), f"{len(x['stale_tasks'])} stale" if stale else len(x["newly_failing"]),
                     ", ".join(f"{a} {b}" for a, b in x.get("failures_by_category", {}).items()) or "-"])
    t = table(["Recorded change", "Decision", "Accuracy %", "Baseline %", "Drop (pts)", "Newly failing", "Failures by category"], rows,
              "llrrrrl")
    cd = g.get("candidates", {})
    extra = "; ".join(f"{k}: {ci(v['diff_vs_baseline_mean'])}" for k, v in cd.items())
    t += f"\n\nPaired difference from the per-task baseline mean (points, cluster bootstrap): {extra}." if extra else ""
    sb = g.get("stale_before_fix")
    if sb:
        t += (f"\n\nThe stale check found a bug in the environment code. The first gate check of the regression recording "
              f"reported {len(sb['stale_tasks'])} stale tasks although the code had not changed. All of them call `post_tweet`: "
              "BFCL's posting environment stores its mutable default `mentions` list in the tweet and `mention` extends it, so "
              "a mention made in one task appeared in another task's tool output while the recording ran several tasks in one "
              "process. The fix copies the lists (NOTICE, `tests/unit/test_env.py`); after it, the baseline and benign "
              f"recordings replay with {sb['baseline_and_reworded_recordings_stale']} stale tasks, and the {len(sb['stale_tasks'])} "
              "affected tasks of the regression recording were re-recorded.")
    return t


def cost(R: dict[str, Any]) -> str:
    B = R["baseline"]
    rows = []
    for m in models(R):
        c = B[m]["cost_latency"]
        rows.append([NAME[m], f"${c['usd_per_task']:.5f}", f"${c['usd_per_correct']:.5f}" if c["usd_per_correct"] else "n/a",
                     f"{f1(c['task_wall_s_p50'])} / {f1(c['task_wall_s_p95'])}", f"{f1(c['model_call_s_p50'])} / {f1(c['model_call_s_p95'])}",
                     f1(c["model_calls_per_task"]), f1(c["tool_calls_per_task"]), f"${c['total_usd']:.3f}"])
    for k, v in (R.get("gate") or {}).get("candidates", {}).items():
        c = v["cost_latency"]
        rows.append([f"Haiku 5.5, {k} prompt (1 run)", f"${c['usd_per_task']:.5f}", f"${c['usd_per_correct']:.5f}" if c["usd_per_correct"] else "n/a",
                     f"{f1(c['task_wall_s_p50'])} / {f1(c['task_wall_s_p95'])}", f"{f1(c['model_call_s_p50'])} / {f1(c['model_call_s_p95'])}",
                     f1(c["model_calls_per_task"]), f1(c["tool_calls_per_task"]), f"${c['total_usd']:.3f}"])
    t = table(["Arm", "Cost per task", "Cost per passing task", "Task time p50 / p95 (s)", "Model call p50 / p95 (s)",
               "Model calls per task", "Tool calls per task", "Total"], rows)
    s = R["spend"]
    parts = ", ".join(f"{k} ${v:.3f}" for k, v in s["bedrock_usd_by_part"].items())
    return t + f"\n\nTotal Bedrock spend: ${s['bedrock_usd_total']:.2f} ({parts}). Hugging Face Jobs: ${s['hf_jobs_usd']:.2f}."


def negative(R: dict[str, Any]) -> str:
    G, L, g = R["graders"], R.get("labels"), R.get("gate")
    out = []
    if G:
        bp = ", ".join(f"{NAME[m]} {G[m]['bfcl_pass_step_fail']}" for m in G)
        mut = ", ".join(f"{NAME[m]} {G[m]['runs_with_unrequested_mutation']}" for m in G)
        B0 = R["baseline"]
        allr = [(m, b, st) for m in G if m in B0 for b, st in zip(B0[m]["bfcl"]["per_run"], B0[m]["step"]["per_run"], strict=True)]
        n_all = round(sum((b - st) * 5 for _, b, st in allr))
        out.append(f"- The two path rules almost never changed an outcome. Runs that pass BFCL's check and fail step-level: "
                   f"{bp} of 500 in run 1, and {n_all} of {500 * len(allr)} across all {len(allr)} baseline runs. "
                   f"In run 1, runs with an unrequested state change ({mut}) or an order violation all fail BFCL's check for another "
                   "reason first. On these models, the path rules are a diagnostic, not a "
                   "different pass rate; they would matter for an agent that reaches the right state with extra writes.")
    if L and L.get("step_minus_judge_agreement_pts"):
        d = L["step_minus_judge_agreement_pts"]
        s = L["step_vs_goal_and_path"]
        cats = Counter(x["failure"] for x in L["disagreements_step"] if not x["step"])
        cs = ", ".join(f"{k} {v}" for k, v in cats.most_common())
        out.append(f"- The step-level grader did not agree with the labels measurably better than the answer-only judge: "
                   f"{d['mean']:+.1f} pts [{d['lo']:+.1f}, {d['hi']:+.1f}] on 60 runs. It is strict: {s['grader_fail_label_pass']} "
                   f"of its {s['n'] - s['agree']} disagreements are runs it fails that the labeller accepted ({cs}). "
                   "`acted_without_info` is BFCL's rule that any call in a turn whose ground truth is empty fails the run, "
                   "including a harmless read before saying a tool is missing; `missing_result` fails a run that reached the "
                   "same state through an equivalent call (for example `find` instead of `cd`).")
    if g and g.get("simulated_posterior"):
        sp = g["simulated_posterior"]
        e = g["empirical"]
        out.append(f"- A 2-point threshold on 500 tasks sits inside the run-to-run noise of this model. With no change at all, "
                   f"gating one real Haiku run against the mean of the other two blocked {e['leave_one_out_blocks']} of "
                   f"{len(e['leave_one_out'])}, and single run against single run blocked {e['pair_blocks']} of {e['pairs']}. "
                   f"Simulated false-block rate: {f1(100 * sp['false_block_rate'])}% (Jeffreys) and "
                   f"{f1(100 * g['simulated_plugin']['false_block_rate'])}% (plug-in); the drop blocked 80% of the time is "
                   f"{sp['min_detectable_drop_80_pts']} pts; 5% false blocks needs a limit of "
                   f"{f1(g['limit_for_5pct_false_blocks_posterior'])} pts (Jeffreys) or {f1(g['limit_for_5pct_false_blocks_plugin'])} pts (plug-in).")
    B = R["baseline"]
    if "haiku55" in B and "novalite" in B:
        out.append(f"- Temperature 0 did not make runs repeatable. Nova Lite at temperature 0 changed step-level outcome on "
                   f"{B['novalite']['flaky_tasks']} of 500 tasks across its three runs; Claude Haiku 5.5, where Bedrock rejects "
                   f"any temperature setting, on {B['haiku55']['flaky_tasks']}.")
    return "\n".join(out) or "None recorded."


BLOCKS: dict[str, Callable[[dict[str, Any]], str]] = {
    "negative": negative,
    "headline": headline, "dataset": dataset, "pii": pii, "contamination": contamination, "baseline": baseline,
    "graders": graders, "failures": failures, "labels": labels, "gate_noise": gate_noise, "gate_demos": gate_demos,
    "cost": cost,
}


def main() -> None:
    R = json.loads(RESULTS.read_text())
    text = README.read_text()
    for name, fn in BLOCKS.items():
        pat = re.compile(rf"(<!-- gen:{name} -->\n)(.*?)(<!-- /gen:{name} -->)", re.S)
        if not pat.search(text):
            print(f"no block {name}")
            continue
        body = fn(R)
        text = pat.sub(lambda m, b=body: m.group(1) + b + "\n" + m.group(3), text)
    README.write_text(text)
    print("README.md updated")


if __name__ == "__main__":
    main()
