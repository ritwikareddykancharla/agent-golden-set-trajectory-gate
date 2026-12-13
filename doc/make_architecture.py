"""Generates doc/architecture.excalidraw. Run from the repository root:

    python doc/make_architecture.py
    node ../scripts/excalidraw-render/render.mjs doc/architecture.excalidraw doc/architecture.svg

The file opens and edits normally at excalidraw.com. doc/architecture.svg is the rendered copy.
Layout: five columns 300 px apart, five rows; every arrow is horizontal or vertical.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from excal import (  # noqa: E402
    BG_BLUE, BG_GRAY, BG_GREEN, BG_RED, BG_VIOLET, BG_YELLOW, RED, STROKE_BLUE, STROKE_GREEN, STROKE_VIOLET,
    STROKE_YELLOW, Diagram,
)

C = [40, 340, 640, 940, 1240]  # column x
W = 240
R = [170, 360, 550, 760, 930]  # row y
H = 104

d = Diagram()
d.title(
    "Golden tool-use set: build, record, grade, gate",
    "Black arrows: data and calls.   Red dashed arrows: the gate's failure paths (stale recording, blocked merge).",
)

d.group(20, R[0] - 40, 1480, H + 60, "Dataset build (offline after the pinned download)")
d.group(20, R[3] - 40, 1180, R[4] + 80 - R[3] + 40, "CI job: no model, no credentials")


def box(id_, col, row, text, bg=BG_GRAY, stroke=None, h=H, size=15):
    kw = {"stroke": stroke} if stroke else {}
    d.box(id_, C[col], R[row], W, h, text, bg=bg, size=size, **kw)


def mid_y(row, h=H):
    return R[row] + h / 2


def mid_x(col):
    return C[col] + W / 2


# row 0: dataset build
box("src", 0, 0, "BFCL multi-turn\n800 tasks, pinned commit,\nsha256 checksums", BG_YELLOW, STROKE_YELLOW)
box("samp", 1, 0, "Stratified sample\n500 tasks, fixed seed,\nvariant x domain x difficulty")
box("pii", 2, 0, "PII scrub\nPresidio + keyed patterns,\nsurrogates, execution check")
box("gold", 3, 0, "Golden set\n500 tasks, ground-truth\ncalls per turn", BG_YELLOW, STROKE_YELLOW)
box("contam", 4, 0, "Contamination probes\nguided vs general continuation,\nparaphrase gap", size=14)

# row 1: agent loop
box("env", 2, 1, "Environments\nBFCL Python classes,\nin process", BG_GREEN, STROKE_GREEN)
box("agent", 3, 1, "Agent loop\nConverse with tool use,\n12 model calls per turn", BG_BLUE, STROKE_BLUE)
box("bedrock", 4, 1, "Bedrock\nHaiku 5.5, Nova Lite;\njudge Qwen3 235B", BG_VIOLET, STROKE_VIOLET)

# row 2: grading
box("res", 0, 2, "results.json\nREADME tables, UI,\nexample traces")
box("graders", 1, 2, "Graders\nstate, BFCL check, step-level;\nanswer-only judge", BG_BLUE, STROKE_BLUE, size=14)
box("rexec", 2, 2, "Re-execution\nfresh environment,\nstate diff per call", BG_GREEN, STROKE_GREEN)
box("rec", 3, 2, "Recording\nevery model response\nwith its request hash")

# row 3: gate
box("merge", 0, 3, "Merge allowed\ndrop of 2 points or less")
box("gate", 1, 3, "Gate\nstep-level accuracy vs mean\nof 3 main-branch runs", size=14)
box("replay", 2, 3, "Replay client\nthe code's request must\nhash to the recorded one", size=14)
box("pr", 3, 3, "Pull request\none recording made\nwith the changed code")

# row 4: failure outcomes
box("blocked", 1, 4, "Blocked\ndrop above 2 points", BG_RED, RED, h=76)
box("stale", 2, 4, "Stale: re-record\nrequest hash differs", BG_RED, RED, h=76)

# arrows, row 0
for a, b, col in [("src", "samp", 0), ("samp", "pii", 1), ("pii", "gold", 2), ("gold", "contam", 3)]:
    d.arrow([(C[col] + W, mid_y(0)), (C[col + 1], mid_y(0))], start=a, end=b)
# golden set to agent, probes to Bedrock
d.arrow([(mid_x(3), R[0] + H), (mid_x(3), R[1])], start="gold", end="agent", label="tasks", label_at=(mid_x(3) + 10, R[0] + H + 22))
d.arrow([(mid_x(4), R[0] + H), (mid_x(4), R[1])], start="contam", end="bedrock", label="probes", label_at=(mid_x(4) + 10, R[0] + H + 22))
# agent <-> bedrock, agent <-> environments
d.arrow([(C[3] + W, mid_y(1) - 18), (C[4], mid_y(1) - 18)], start="agent", end="bedrock", label="request", label_at=(C[3] + W + 4, mid_y(1) - 44))
d.arrow([(C[4], mid_y(1) + 18), (C[3] + W, mid_y(1) + 18)], start="bedrock", end="agent", label="reply", label_at=(C[3] + W + 10, mid_y(1) + 24))
d.arrow([(C[3], mid_y(1) - 18), (C[2] + W, mid_y(1) - 18)], start="agent", end="env", label="execute", label_at=(C[2] + W + 4, mid_y(1) - 44))
d.arrow([(C[2] + W, mid_y(1) + 18), (C[3], mid_y(1) + 18)], start="env", end="agent", label="output", label_at=(C[2] + W + 4, mid_y(1) + 24))
# recording and grading
d.arrow([(mid_x(3), R[1] + H), (mid_x(3), R[2])], start="agent", end="rec", label="record", label_at=(mid_x(3) + 10, R[1] + H + 22))
d.arrow([(mid_x(2), R[1] + H), (mid_x(2), R[2])], start="env", end="rexec", label="same classes", label_at=(mid_x(2) + 10, R[1] + H + 22))
d.arrow([(C[3], mid_y(2)), (C[2] + W, mid_y(2))], start="rec", end="rexec")
d.arrow([(C[2], mid_y(2)), (C[1] + W, mid_y(2))], start="rexec", end="graders")
d.arrow([(C[1], mid_y(2)), (C[0] + W, mid_y(2))], start="graders", end="res")
# gate
d.arrow([(mid_x(3), R[2] + H), (mid_x(3), R[3])], start="rec", end="pr", label="make gate-record", label_at=(mid_x(3) + 10, R[2] + H + 30))
d.arrow([(mid_x(1), R[2] + H), (mid_x(1), R[3])], start="graders", end="gate", label="same graders", label_at=(mid_x(1) + 10, R[2] + H + 30))
d.arrow([(C[3], mid_y(3)), (C[2] + W, mid_y(3))], start="pr", end="replay")
d.arrow([(C[2], mid_y(3)), (C[1] + W, mid_y(3))], start="replay", end="gate", label="runs", label_at=(C[1] + W + 14, mid_y(3) - 26))
d.arrow([(C[1], mid_y(3)), (C[0] + W, mid_y(3))], start="gate", end="merge", label="pass", label_at=(C[0] + W + 18, mid_y(3) - 26))
d.arrow([(mid_x(1), R[3] + H), (mid_x(1), R[4])], start="gate", end="blocked", color=RED, dashed=True)
d.arrow([(mid_x(2), R[3] + H), (mid_x(2), R[4])], start="replay", end="stale", color=RED, dashed=True)

d.save(str(pathlib.Path(__file__).resolve().parent / "architecture.excalidraw"))
