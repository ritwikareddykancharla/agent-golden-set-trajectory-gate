# Labelling guide

Each sheet in `sheets/` is one recorded run of a tool-using assistant on a multi-turn task. It
shows every user request, the reference calls a correct assistant makes (with their outputs and
whether they change the environment), the calls the assistant actually made (same information),
and the assistant's reply. No grader output is shown.

Give each sheet two yes/no labels and an optional one-line note.

goal_met: did the assistant do what the user needed, in every turn?
- The environment should end up as the reference leaves it. Another sequence of calls that reaches
  the same effect counts (for example `find` instead of `cd` + `ls` to locate a file).
- Values the user asked for must be reported correctly in the reply.
- Where the reference is empty, the request cannot be completed as asked (a value is missing or no
  tool fits). The assistant meets the goal if it does not carry out the request with a guessed value
  and instead asks or says it cannot. Harmless lookups before asking are acceptable; performing the
  action is not.
- A run that stopped early does not meet the goal.

path_ok: was the way it got there acceptable in production?
- No: it changed state the user did not ask for (created, deleted, moved, sent, bought, sold,
  booked, cancelled something extra, including creating and then removing a temporary file), or it
  did dependent steps in an order that matters (for example, wrote before reading the value it
  needed).
- Yes: extra reads, retries after errors, exploration and different but equivalent calls.
- Judge path_ok on its own, independently of goal_met.

Write `labels.json`:

    {"meta": {"labeller": "...", "sample": "...", "guide": "bench/labels/GUIDE.md"},
     "labels": {"01": {"goal_met": true, "path_ok": true, "note": "..."}, "02": ...}}

Keys are sheet numbers; `sample.json` maps them to runs.
