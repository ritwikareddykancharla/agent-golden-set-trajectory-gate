/* Renders the page from data/results.json and data/viewer.json (written by bench/export_ui.py).
   No numbers are typed into this file; every figure and table reads the results. */
(function () {
  "use strict";

  /* ---------------------------------------------------------------- helpers */
  var NS = "http://www.w3.org/2000/svg";
  function $(id) { return document.getElementById(id); }
  function h(tag, attrs, kids) {
    var e = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      if (k === "class") e.className = attrs[k];
      else if (k === "text") e.textContent = attrs[k];
      else if (k === "html") e.innerHTML = attrs[k];
      else e.setAttribute(k, attrs[k]);
    }
    (kids || []).forEach(function (c) { if (c != null) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function s(tag, attrs, kids) {
    var e = document.createElementNS(NS, tag);
    if (attrs) for (var k in attrs) { if (k === "text") e.textContent = attrs[k]; else e.setAttribute(k, attrs[k]); }
    (kids || []).forEach(function (c) { if (c) e.appendChild(c); });
    return e;
  }
  function f1(x) { return x == null || isNaN(x) ? "n/a" : (Math.round(x * 10) / 10).toFixed(1); }
  function ci(o) { return o ? f1(o.mean) + " [" + f1(o.lo) + ", " + f1(o.hi) + "]" : "n/a"; }
  function wci(o) { return o ? o.k + "/" + o.n + "<br><small>" + f1(o.pct) + " [" + f1(o.lo) + ", " + f1(o.hi) + "]</small>" : "n/a"; }
  function usd(x, d) { return x == null ? "n/a" : "$" + x.toFixed(d == null ? 4 : d); }
  function p(text, cls) { return h("p", cls ? { class: cls, html: text } : { html: text }); }
  function esc(t) { return String(t).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function table(head, rows, opts) {
    opts = opts || {};
    var t = h("table");
    var tr = h("tr");
    head.forEach(function (c) { tr.appendChild(h("th", { html: c })); });
    t.appendChild(h("thead", null, [tr]));
    var tb = h("tbody");
    rows.forEach(function (r, i) {
      var row = h("tr", opts.mark && opts.mark(i) ? { class: "hl" } : null);
      r.forEach(function (c, j) { row.appendChild(h("td", { html: String(c), class: (opts.left && opts.left.indexOf(j) >= 0) ? "l" : "" })); });
      tb.appendChild(row);
    });
    t.appendChild(tb);
    return h("div", { class: "tablewrap" }, [t]);
  }
  function figure(n, body, caption) {
    return h("figure", { class: "fig" }, [h("div", { class: "plate" }, [body]), h("figcaption", { html: "<b>Figure " + n + ".</b> " + caption })]);
  }
  var MODEL_NAME = { haiku55: "Claude Haiku 5.5", novalite: "Amazon Nova Lite" };
  var RUNSET_NAME = { "haiku55 r0": "Haiku 5.5, run 1", "novalite r0": "Nova Lite, run 1", "haiku55 proactive": "Haiku 5.5, regression prompt" };

  /* ---------------------------------------------------------------- theme + rail */
  $("theme").addEventListener("click", function () {
    var d = document.documentElement, t = d.getAttribute("data-theme") === "dark" ? "light" : "dark";
    d.setAttribute("data-theme", t);
    try { localStorage.setItem("theme", t); } catch (e) {}
  });
  var links = Array.prototype.slice.call(document.querySelectorAll(".side-list a"));
  if ("IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) {
        if (!e.isIntersecting) return;
        links.forEach(function (a) { a.classList.toggle("on", a.getAttribute("href") === "#" + e.target.id); });
      });
    }, { rootMargin: "-20% 0px -70% 0px" });
    document.querySelectorAll(".post-body h2[id]").forEach(function (x) { io.observe(x); });
  }

  /* ---------------------------------------------------------------- charts */
  function ciChart(rows, opts) {
    // rows: {label, sub, mean, lo, hi, runs:[...], hi_light}
    var W = 720, L = 250, R = 40, rowH = 30, top = 26, H = top + rows.length * rowH + 30;
    var x0 = opts.min || 0, x1 = opts.max || 100;
    function X(v) { return L + (v - x0) / (x1 - x0) * (W - L - R); }
    var svg = s("svg", { class: "chart", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": opts.aria });
    for (var g = x0; g <= x1; g += opts.step || 10) {
      svg.appendChild(s("line", { class: "grid", x1: X(g), x2: X(g), y1: top - 6, y2: H - 26 }));
      svg.appendChild(s("text", { x: X(g), y: H - 10, "text-anchor": "middle", text: g }));
    }
    svg.appendChild(s("text", { class: "ttl", x: L, y: 12, text: opts.title }));
    rows.forEach(function (r, i) {
      var y = top + i * rowH + rowH / 2;
      var col = r.hi_light ? "var(--accent)" : "var(--ink)";
      svg.appendChild(s("text", { class: "lab", x: L - 12, y: y + 4, "text-anchor": "end", text: r.label }));
      if (r.sub) svg.appendChild(s("text", { x: 8, y: y + 4, text: r.sub }));
      svg.appendChild(s("line", { x1: X(r.lo), x2: X(r.hi), y1: y, y2: y, stroke: col, "stroke-width": 2 }));
      (r.runs || []).forEach(function (v) { svg.appendChild(s("circle", { cx: X(v), cy: y - 8, r: 2.6, fill: "var(--soft)" })); });
      svg.appendChild(s("rect", { x: X(r.mean) - 5, y: y - 5, width: 10, height: 10, fill: col }));
      svg.appendChild(s("text", { x: X(r.hi) + 8, y: y + 4, text: f1(r.mean) }));
    });
    return svg;
  }

  function powerChart(sims, limit) {
    var W = 720, H = 300, L = 52, R = 20, T = 20, B = 40;
    var xs = Object.keys(sims[0].power).map(Number).sort(function (a, b) { return a - b; });
    var xmax = xs[xs.length - 1];
    function X(v) { return L + v / xmax * (W - L - R); }
    function Y(v) { return T + (1 - v) * (H - T - B); }
    var svg = s("svg", { class: "chart", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Probability that the gate blocks, against the true drop in tool-call accuracy" });
    [0, .2, .4, .6, .8, 1].forEach(function (v) {
      svg.appendChild(s("line", { class: "grid", x1: L, x2: W - R, y1: Y(v), y2: Y(v) }));
      svg.appendChild(s("text", { x: L - 8, y: Y(v) + 4, "text-anchor": "end", text: Math.round(v * 100) + "%" }));
    });
    [0].concat(xs).forEach(function (v) { svg.appendChild(s("text", { x: X(v), y: H - 20, "text-anchor": "middle", text: v })); });
    svg.appendChild(s("text", { x: (L + W - R) / 2, y: H - 4, "text-anchor": "middle", text: "true drop in tool-call accuracy (points)" }));
    svg.appendChild(s("line", { x1: X(limit), x2: X(limit), y1: T, y2: H - B, stroke: "var(--accent)", "stroke-dasharray": "4 4" }));
    svg.appendChild(s("text", { class: "hi", x: X(limit) + 6, y: T + 10, text: "limit " + limit + " pts" }));
    svg.appendChild(s("line", { x1: L, x2: W - R, y1: Y(.8), y2: Y(.8), stroke: "var(--soft)", "stroke-dasharray": "2 4" }));
    sims.forEach(function (sim, k) {
      var pts = [[0, sim.false_block_rate]].concat(xs.map(function (x) { return [x, sim.power[x] != null ? sim.power[x] : sim.power[String(x)] ]; }));
      var d = pts.map(function (q, i) { return (i ? "L" : "M") + X(q[0]).toFixed(1) + " " + Y(q[1]).toFixed(1); }).join(" ");
      svg.appendChild(s("path", { d: d, fill: "none", stroke: k ? "var(--soft)" : "var(--ink)", "stroke-width": 2, "stroke-dasharray": k ? "5 4" : "" }));
      pts.forEach(function (q) { svg.appendChild(s("circle", { cx: X(q[0]), cy: Y(q[1]), r: 3, fill: k ? "var(--soft)" : "var(--ink)" })); });
    });
    return svg;
  }

  function graderChart(gr) {
    var models = Object.keys(gr);
    var keys = [["final_answer", "Final answer (judge)"], ["state", "Environment state"], ["bfcl", "BFCL check"], ["step", "Step-level"]];
    var W = 720, L = 170, R = 60, rowH = 22, gap = 16, T = 24;
    var H = T + models.length * (keys.length * rowH + gap) + 24;
    function X(v) { return L + v / 100 * (W - L - R); }
    var svg = s("svg", { class: "chart", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Pass rate of each grader on the same runs" });
    [0, 20, 40, 60, 80, 100].forEach(function (g) {
      svg.appendChild(s("line", { class: "grid", x1: X(g), x2: X(g), y1: T - 6, y2: H - 22 }));
      svg.appendChild(s("text", { x: X(g), y: H - 6, "text-anchor": "middle", text: g + "%" }));
    });
    var y = T;
    models.forEach(function (m) {
      svg.appendChild(s("text", { class: "ttl", x: 4, y: y + 4, text: MODEL_NAME[m] || m }));
      keys.forEach(function (k, i) {
        var o = gr[m][k[0]];
        var yy = y + 8 + i * rowH;
        svg.appendChild(s("text", { x: L - 10, y: yy + 11, "text-anchor": "end", text: k[1] }));
        if (!o) { svg.appendChild(s("text", { x: L + 4, y: yy + 11, text: "not run" })); return; }
        svg.appendChild(s("rect", { x: L, y: yy + 2, width: X(o.pct) - L, height: 12, fill: k[0] === "step" ? "var(--accent)" : "var(--cobalt)", opacity: k[0] === "step" ? 1 : .55 }));
        svg.appendChild(s("line", { x1: X(o.lo), x2: X(o.hi), y1: yy + 8, y2: yy + 8, stroke: "var(--ink)", "stroke-width": 1.5 }));
        svg.appendChild(s("text", { class: "lab", x: X(Math.max(o.hi, o.pct)) + 6, y: yy + 12, text: o.k + "/" + o.n }));
      });
      y += keys.length * rowH + gap;
    });
    return svg;
  }

  /* ---------------------------------------------------------------- trajectory viewer */
  function viewer(V, R) {
    var labels = (R.failures && R.failures.labels) || {};
    var sets = V.run_sets;
    var cur = { set: sets[0], i: 0 };
    var seg = $("runset");
    sets.forEach(function (k) {
      var b = h("button", { type: "button", role: "radio", "aria-checked": String(k === cur.set), text: RUNSET_NAME[k] || k });
      b.addEventListener("click", function () { cur.set = k; cur.i = 0; sync(); });
      seg.appendChild(b);
    });
    function list() { return V.tasks.filter(function (t) { return t.runs[cur.set]; }); }
    var sel = $("tsel");
    function fillSelect() {
      sel.innerHTML = "";
      list().forEach(function (t, i) {
        var r = t.runs[cur.set];
        sel.appendChild(h("option", { value: i, text: t.id + "  (" + (r.failure === "pass" ? "passes" : r.failure.replace(/_/g, " ")) + ")" }));
      });
      sel.value = cur.i;
    }
    sel.addEventListener("change", function () { cur.i = +sel.value; render(); });
    $("tprev").addEventListener("click", function () { var n = list().length; cur.i = (cur.i - 1 + n) % n; sel.value = cur.i; render(); });
    $("tnext").addEventListener("click", function () { var n = list().length; cur.i = (cur.i + 1) % n; sel.value = cur.i; render(); });
    function sync() {
      Array.prototype.forEach.call(seg.children, function (b, j) { b.setAttribute("aria-checked", String(sets[j] === cur.set)); });
      fillSelect(); render();
    }
    function chip(name, v, title) {
      var c = v == null ? "na" : (v ? "ok" : "bad");
      return h("span", { class: "vd " + c, title: title }, [h("i"), name + (v == null ? ": not judged" : v ? ": pass" : ": fail")]);
    }
    function cell(side, c, extra) {
      if (!c) return h("div", { class: "cell empty " + side });
      var kids = [h("code", null, [h("span", { class: c.mutated ? "mut" : "rd" }), c.call])];
      if (extra) kids.push(h("span", { class: "dep", text: extra }));
      kids.push(h("span", { class: "out", text: c.output === "" ? "(no output)" : c.output }));
      return h("div", { class: "cell call " + side + (c.error ? " err" : "") }, kids);
    }
    function render() {
      var t = list()[cur.i], r = t.runs[cur.set], card = $("vcard");
      card.innerHTML = "";
      var head = h("div", { class: "vhead" }, [
        h("span", { class: "vid", text: t.id }),
        h("span", { class: "vmeta", text: t.domain.replace(/\+/g, " + ") + ", " + t.variant.replace(/_/g, " ") + ", " + t.difficulty }),
        h("div", { class: "verdicts" }, [
          chip("Final answer", r.final_answer, "LLM judge that sees only the replies and the reference"),
          chip("State", r.state, "environment state after every turn equals the ground truth"),
          chip("BFCL", r.bfcl, "state plus BFCL's response and empty-turn checks"),
          chip("Step", r.step, "BFCL plus no unrequested state changes and no dependency order violations")
        ])
      ]);
      card.appendChild(head);
      var why = r.failure === "pass" ? "Every grader in this repository passes the run." :
        (labels[r.failure] || r.failure) + (r.failure_turn != null ? " (turn " + (r.failure_turn + 1) + ")" : "");
      card.appendChild(h("div", { class: "vwhy" }, [h("b", { text: r.failure === "pass" ? "passes" : "step-level failure" }), why]));
      card.appendChild(h("div", { class: "lanes-h", "aria-hidden": "true" }, [h("span"), h("span", { text: "expected path (ground truth)" }), h("span", { text: "this run" })]));
      var fd = r.divergence && r.divergence.first_divergence;
      for (var ti = 0; ti < t.users.length; ti++) {
        var turn = h("section", { class: "turn", "aria-label": "Turn " + (ti + 1) });
        var user = t.users[ti];
        turn.appendChild(h("div", { class: "tuser" }, [h("span", { class: "tn", text: "T" + (ti + 1) }),
          h("p", null, [user, t.holdout && t.holdout[String(ti)] ? h("span", { class: "hold", text: "  (tools added this turn: " + t.holdout[String(ti)].join(", ") + ")" }) : null])]));
        var tr = r.turns[ti], gt = t.gt[ti] || [];
        var rows = h("div", { class: "rows" });
        if (!gt.length && (!tr || !tr.calls.length)) rows.appendChild(h("div", { class: "row" }, [h("span", { class: "ix" }), h("div", { class: "cell empty gt" }), h("span", { class: "link" }), h("div", { class: "cell empty agent" })]));
        var marked = false;
        (tr ? tr.rows : []).forEach(function (row, k) {
          var g = row.g != null ? gt[row.g] : null, a = row.a != null ? tr.calls[row.a] : null;
          var isFirst = fd && fd.turn === ti && !marked && row.tag !== "equal";
          if (isFirst) {
            marked = true;
            var what = row.tag === "insert" ? "the run makes a call the expected path does not" : row.tag === "delete" ? "the run skips an expected call" : "the run makes a different call";
            rows.appendChild(h("div", { class: "fdtag" }, [h("span", { text: "first divergence" }), what]));
          }
          var dep = g && g.after && g.after.length ? "after #" + g.after.map(function (x) { return x + 1; }).join(", #") : "";
          rows.appendChild(h("div", { class: "row " + row.tag + (isFirst ? " first" : "") }, [
            h("span", { class: "ix", text: String(k + 1) }), cell("gt", g, dep), h("span", { class: "link", "aria-hidden": "true" }), cell("agent", a)
          ]));
        });
        if (!tr) rows.appendChild(p("The run stopped before this turn.", "out"));
        turn.appendChild(rows);
        if (tr) turn.appendChild(h("div", { class: "reply" }, [h("span", { class: "rk", text: "reply" }), h("p", { text: tr.reply || "(no reply)" })]));
        if (r.divergence && r.divergence.state_diff_turn === ti && r.divergence.state_diff.length) {
          var tb = h("table", null, [h("thead", null, [h("tr", null, [h("th", { text: "state field" }), h("th", { text: "after this run" }), h("th", { text: "expected" })])])]);
          var body = h("tbody");
          r.divergence.state_diff.forEach(function (d) {
            body.appendChild(h("tr", null, [h("td", { text: d.path }), h("td", { class: "a", text: String(d.agent) }), h("td", { class: "e", text: String(d.expected) })]));
          });
          tb.appendChild(body);
          turn.appendChild(h("div", { class: "sdiff" }, [h("div", { class: "sk", text: "State differs after turn " + (ti + 1) }), tb]));
        }
        card.appendChild(turn);
      }
    }
    sync();
  }

  /* ---------------------------------------------------------------- quotes (fetched verbatim; see README) */
  var QUOTES = [
    { q: "The outcome is the final state in the environment at the end of the trial. A flight-booking agent might say “Your flight has been booked” at the end of the transcript, but the outcome is whether a reservation exists in the environment’s SQL database.",
      who: "Grace, Hadfield, Olivares and De Jonghe, Anthropic, “Demystifying evals for AI agents”", url: "https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents" },
    { q: "There is a common instinct to check that agents followed very specific steps like a sequence of tool calls in the right order. We’ve found this approach too rigid and results in overly brittle tests, as agents regularly find valid approaches that eval designers didn’t anticipate.",
      who: "Same article", url: "https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents" },
    { q: "We expect that given a user request, there can be multiple ways to fulfill the demand, which we are not able to measure, but the end state, or end result, should be consistent with ground truth labelling.",
      who: "Mao, Yan, Ji et al., “BFCL V3 \u2022 Multi-Turn & Multi-Step Function Calling”", url: "https://gorilla.cs.berkeley.edu/blogs/13_bfcl_v3_multi_turn.html" },
    { q: "Once error analysis reveals which workflows fail most often, move to step-level diagnostics to understand why they’re failing.",
      who: "Hamel Husain and Shreya Shankar, “AI Evals: Everything You Need to Know”", url: "https://hamel.dev/blog/posts/evals-faq/" }
  ];
  function quotes() {
    var box = $("quotes");
    QUOTES.forEach(function (x) {
      box.appendChild(h("blockquote", null, [h("p", { text: x.q }), h("cite", null, [h("a", { href: x.url, text: x.who })])]));
    });
    box.appendChild(p("This repository takes the position in between: the environment state is the primary check; on top of it, the step-level grader adds only the path rules that do not punish a valid alternative route. It flags state-changing calls beyond what the ground truth makes, and it flags dependent calls in the wrong order, where dependence is measured by executing both orders rather than read off the ground-truth sequence. Extra reads, retries and exploration are allowed. BFCL's own method-order checker is present in its code but commented out."));
  }

  /* ---------------------------------------------------------------- sections */
  function golden(R) {
    var b = $("golden-body"), d = R.dataset, pii = R.pii, c = R.contamination;
    b.appendChild(p("The set is " + d.n + " tasks drawn from the " + d.population + " BFCL multi-turn tasks (" + esc(d.source) + "), " +
      "stratified by variant and by (domain, difficulty) with a fixed seed (" + d.seed + "). The tasks cover " + d.scenarios + " distinct scenarios, " +
      d.turns + " user turns and " + d.ground_truth_calls + " ground-truth calls, of which " + d.ground_truth_state_changing_calls +
      " change state (measured by executing them). Of " + d.ground_truth_call_pairs_within_turn + " pairs of calls within a turn, " +
      d.ground_truth_order_dependent_pairs + " are order-dependent: swapping them changes the state or an output. " +
      d.empty_ground_truth_turns + " turns have an empty ground truth; the correct behaviour there is to ask for a missing value or say no tool fits."));
    var v = d.strata.variant, df = d.strata.difficulty;
    b.appendChild(table(["Stratum", "Tasks in set", "Population"],
      Object.keys(v).map(function (k) { return ["variant: " + k.replace(/_/g, " "), v[k], d.population_strata.variant[k]]; })
        .concat(Object.keys(df).map(function (k) { return ["difficulty: " + k, df[k], d.population_strata.difficulty[k]]; }))));
    b.appendChild(h("h3", { text: "PII scrubbing, measured" }));
    var cfg = pii.configs, names = Object.keys(cfg);
    b.appendChild(p("Names, user names, credentials, card numbers and identifiers in the user messages, the initial environments and the ground truth are replaced by consistent surrogates. Each scrubbed task is re-executed and kept only if its ground truth still produces the same outputs; " +
      Object.keys(d.pii.surrogates_rejected_by_execution_check).length + " kinds of surrogate were rolled back that way. The detector was measured on " + pii.sample.texts + " texts with " + pii.sample.labels +
      " labelled spans. The labeller was " + esc(pii.sample.labeller) + "."));
    b.appendChild(table(["Detector", "Precision [95% CI]", "Recall [95% CI]", "Detections", "Labels found"],
      names.map(function (n) {
        var x = cfg[n];
        return [n.replace(/_/g, " "), f1(100 * x.precision) + " [" + f1(100 * x.precision_ci[0]) + ", " + f1(100 * x.precision_ci[1]) + "]",
          f1(100 * x.recall) + " [" + f1(100 * x.recall_ci[0]) + ", " + f1(100 * x.recall_ci[1]) + "]", x.detections, x.labels_found + " / " + x.labels];
      }), { mark: function (i) { return names[i] === "pipeline"; } }));
    b.appendChild(h("h3", { text: "Contamination checks" }));
    var cont = c.continuation, cm = Object.keys(cont);
    if (cm.length) {
      b.appendChild(p("Membership probe: each model sees the first half of a scenario's first user message, once told it comes from BFCL (guided) and once asked only to continue the text (general). A model that memorised the benchmark completes the guided version closer to the real second half. Scores are ROUGE-L against the real continuation."));
      b.appendChild(table(["Model", "Texts", "ROUGE-L guided", "ROUGE-L general", "Guided minus general [95% CI]", "8+ exact words, guided / general", "Declined, guided / general"],
        cm.map(function (m) {
          var x = cont[m];
          return [MODEL_NAME[m] || m, x.texts, x.rouge_l_guided.toFixed(3), x.rouge_l_general.toFixed(3),
            x.diff.toFixed(3) + " [" + x.diff_lo.toFixed(3) + ", " + x.diff_hi.toFixed(3) + "]", x.exact_8_words_guided + " / " + x.exact_8_words_general,
            (x.declined_guided || 0) + " / " + (x.declined_general || 0)];
        })));
      b.appendChild(p("A reply that declines (“I can't reproduce that entry”) scores near zero, so for a model that declines most guided prompts the probe says nothing about memorisation. Haiku 5.5 ran the probes with reasoning off; with it on, reasoning used the whole 120-token budget and most replies had no text."));
    } else b.appendChild(p("The membership probe has not been run."));
    var pm = Object.keys(c.paraphrase).filter(function (k) { return k !== "generated"; });
    if (pm.length) {
      var gen = c.paraphrase.generated;
      b.appendChild(p("Paraphrase gap: " + gen.accepted + " of " + gen.subset + " sampled tasks were reworded by a third model with every literal value kept (a rewrite that dropped a value was rejected). If a model scores higher on the public wording than on a paraphrase with the same content, part of its score may come from having seen the public text."));
      b.appendChild(table(["Model", "Tasks", "Public wording", "Paraphrase", "Scrubbed (golden)", "Public minus paraphrase [95% CI]"],
        pm.map(function (m) {
          var x = c.paraphrase[m];
          return [MODEL_NAME[m] || m, x.tasks, ci(x.public), ci(x.paraphrase), ci(x.scrubbed_golden), ci(x.public_minus_paraphrase)];
        })));
    } else b.appendChild(p("The paraphrase study has not been run."));
  }

  function baseline(R) {
    var b = $("baseline-body"), B = R.baseline, ms = Object.keys(B).filter(function (k) { return MODEL_NAME[k]; });
    b.appendChild(p("Each model runs every task three times through the same loop (up to 12 model calls per turn, tools executed in process). Nova Lite runs at temperature 0. Claude Haiku 5.5 on Bedrock rejects a temperature setting, so it runs at its default; for both models the spread across the three runs is reported, not hidden. Intervals are 95% bootstrap intervals that resample scenarios, because the four variants of one scenario share most of their content."));
    var rows = [];
    ms.forEach(function (m) {
      [["step", "step-level"], ["bfcl", "BFCL check"], ["state", "state only"]].forEach(function (g, i) {
        var o = B[m][g[0]];
        rows.push({ label: g[1], sub: i === 0 ? MODEL_NAME[m] : "", mean: o.mean, lo: o.lo, hi: o.hi, runs: o.per_run, hi_light: g[0] === "step" });
      });
    });
    b.appendChild(figure(2, ciChart(rows, { title: "pass rate (%), mean of three runs; dots are single runs", aria: "Pass rate of each model under each grader with intervals" }),
      "Pass rate under each grader, mean of three runs with a 95% cluster-bootstrap interval. Small dots are the three single runs."));
    b.appendChild(table(["Model", "Step-level [95% CI]", "Single runs", "Tasks passing 0/1/2/3 runs", "Flaky tasks", "Same calls in all runs"],
      ms.map(function (m) {
        var x = B[m], k = x.passes_of_k;
        return [MODEL_NAME[m], ci(x.step), x.step.per_run.map(f1).join(", "), [k["0"], k["1"], k["2"], k["3"]].join(" / "), x.flaky_tasks, x.identical_calls_all_runs + " of " + x.tasks];
      })));
    b.appendChild(table(["Model"].concat(Object.keys(B[ms[0]].by_variant).map(function (v) { return v.replace(/_/g, " "); })),
      ms.map(function (m) { var bv = B[m].by_variant; return [MODEL_NAME[m]].concat(Object.keys(bv).map(function (v) { return ci(bv[v]); })); })));
    if (B.paired_haiku_minus_nova_step) b.appendChild(p("Paired difference, Haiku minus Nova Lite, step-level: " + ci(B.paired_haiku_minus_nova_step) + " points."));
  }

  function graders(R) {
    var b = $("graders-body"), G = R.graders, F = R.failures, Lb = R.labels;
    b.appendChild(p("The same recorded runs (first run of each model) are graded four ways. The final-answer grader is an LLM judge (Qwen3 235B, a different family from both agents) that sees each request, the reply, and the correct calls with their outputs, but not the agent's calls. The state grader compares the environment after every turn. The BFCL check adds BFCL's own response and empty-turn checks. The step-level grader adds the two path rules."));
    b.appendChild(figure(3, graderChart(G), "Runs passing each grader, with 95% Wilson intervals. The step-level grader is the strictest by construction; the question is how many runs it fails that the others pass."));
    var ms = Object.keys(G);
    b.appendChild(table(["Model", "Final answer", "State", "BFCL", "Step-level", "Right answer, wrong path", "State pass, step fail"],
      ms.map(function (m) {
        var x = G[m];
        return [MODEL_NAME[m], wci(x.final_answer), wci(x.state), wci(x.bfcl), wci(x.step), x.right_answer_wrong_path ? wci(x.right_answer_wrong_path) : "n/a", x.state_pass_step_fail];
      }), { left: [0] }));
    b.appendChild(p("“Right answer, wrong path” counts runs the judge passes and the step-level grader fails. Runs with at least one state-changing call beyond the ground truth: " +
      ms.map(function (m) { return MODEL_NAME[m] + " " + G[m].runs_with_unrequested_mutation; }).join(", ") + "; with a dependency order violation: " +
      ms.map(function (m) { return MODEL_NAME[m] + " " + G[m].runs_with_order_violation; }).join(", ") + "."));
    b.appendChild(h("h3", { text: "Failure categories, all baseline runs" }));
    var cats = Object.keys(F.labels).sort(function (a, b) { return (a === "pass" ? -1 : 0) - (b === "pass" ? -1 : 0); });
    b.appendChild(table(["Category", "What it means"].concat(Object.keys(F.by_model).map(function (m) { return MODEL_NAME[m]; })),
      cats.map(function (c) { return [c.replace(/_/g, " "), F.labels[c]].concat(Object.keys(F.by_model).map(function (m) { return F.by_model[m].counts[c]; })); }),
      { left: [0, 1] }));
    b.appendChild(h("h3", { text: "Do the graders agree with labels?" }));
    if (Lb) {
      var keys = Object.keys(Lb).filter(function (k) { return Lb[k] && Lb[k].kappa != null; });
      b.appendChild(p(Lb.n + " runs were labelled from the full transcript and the reference, without seeing any grader output (" + esc(Lb.sample) + "). Labeller: " + esc(Lb.labeller) + "."));
      b.appendChild(table(["Grader vs label", "Agreement", "Cohen's kappa [95% CI]", "Grader passes, label fails", "Grader fails, label passes"],
        keys.map(function (k) { var x = Lb[k]; return [k.replace(/_/g, " "), wci(x.agreement), x.kappa.toFixed(2) + " [" + x.kappa_lo.toFixed(2) + ", " + x.kappa_hi.toFixed(2) + "]", x.grader_pass_label_fail, x.grader_fail_label_pass]; }),
        { left: [0] }));
      var dd = Lb.step_minus_judge_agreement_pts, lc = Lb.label_counts;
      b.appendChild(p("Labels: goal met " + lc.goal_met + ", path acceptable " + lc.path_ok + ", both " + lc.both + ". The sample over-represents runs where graders disagree, so these are not population rates." +
        (dd ? " Paired difference in agreement with goal-and-path, step-level minus answer judge: " + (dd.mean > 0 ? "+" : "") + dd.mean.toFixed(1) + " points [" + dd.lo.toFixed(1) + ", " + dd.hi.toFixed(1) + "]." : "")));
    } else b.appendChild(p("Labels have not been collected yet."));
  }

  function gate(R) {
    var b = $("gate-body"), g = R.gate;
    if (!g) { b.appendChild(p("The gate statistics need at least two baseline runs.")); return; }
    b.appendChild(p("A pull request that changes the agent carries one recording of the golden set made with the changed code. CI replays it with no model and no credentials: each request the code builds must hash to the recorded request (otherwise the recording is stale and the job fails with “re-record”), every tool call is re-executed against a fresh environment, and the step-level pass rate (tool-call accuracy) is compared with the mean of " + g.k + " recordings of the main branch. The gate blocks when the drop exceeds " + g.limit_pts + " points."));
    var e = g.empirical, sp = g.simulated_posterior, su = g.simulated_plugin;
    b.appendChild(p("Run-to-run noise, measured: across the " + g.k + " baseline runs of Haiku 5.5, single-run accuracy was " + e.accuracy_per_run.map(f1).join(", ") + "%. Leaving each run out and gating it against the mean of the others blocked " + e.leave_one_out_blocks + " of " + g.k + "; gating every run against every other single run blocked " + e.pair_blocks + " of " + e.pairs + " (largest drop " + f1(e.max_pair_drop_pts) + " points). " + sp.flaky_tasks + " of " + g.tasks + " tasks changed outcome between runs."));
    b.appendChild(figure(4, powerChart([sp, su], g.limit_pts),
      "Probability that the gate blocks a candidate whose true accuracy is lower by the given number of points, from 20,000 simulated pairs of baseline (" + g.k + " runs) and candidate (1 run). Solid: per-task pass probabilities drawn from a Jeffreys posterior given the observed passes (wider than the truth for tasks that always passed). Dashed: plug-in probabilities (narrower). At zero drop the curve is the false-block rate."));
    b.appendChild(table(["Quantity", "Posterior model", "Plug-in model"], [
      ["false-block rate at no change", f1(100 * sp.false_block_rate) + "%", f1(100 * su.false_block_rate) + "%"],
      ["standard deviation of the measured drop under no change", f1(sp.null_drop_sd_pts) + " pts", f1(su.null_drop_sd_pts) + " pts"],
      ["smallest drop blocked 80% of the time", (sp.min_detectable_drop_80_pts == null ? "> 10" : sp.min_detectable_drop_80_pts) + " pts", (su.min_detectable_drop_80_pts == null ? "> 10" : su.min_detectable_drop_80_pts) + " pts"],
      ["limit that would give 5% false blocks", f1(g.limit_for_5pct_false_blocks_posterior) + " pts", f1(g.limit_for_5pct_false_blocks_plugin) + " pts"]
    ], { left: [0] }));
    var rep = g.reports, names = { main_r0: "main branch, unchanged (one baseline recording)", reworded: "benign change: system prompt reworded", proactive: "regression: prompt tells the agent not to ask and to take extra steps", stale: "reworded recording replayed under the old prompt" };
    var rk = Object.keys(rep);
    if (rk.length) {
      b.appendChild(h("h3", { text: "The recorded pull requests" }));
      b.appendChild(table(["Change", "Decision", "Accuracy", "Baseline", "Drop (pts)", "Newly failing tasks"],
        rk.map(function (k) {
          var x = rep[k];
          return [names[k] || k, x.decision, x.decision === "stale" ? "n/a" : f1(x.candidate_accuracy), f1(x.baseline_accuracy), x.decision === "stale" ? "n/a" : f1(x.drop_pts), x.decision === "stale" ? x.stale_tasks.length + " stale" : x.newly_failing.length];
        }), { left: [0], mark: function (i) { return rep[rk[i]].decision === "block"; } }));
    }
    var sb = g.stale_before_fix;
    if (sb) b.appendChild(p("The stale check found a bug in the environment code. The first gate check of the regression recording reported " + sb.stale_tasks.length + " stale tasks although the code had not changed. All of them call post_tweet: BFCL's posting environment stores its mutable default mentions list in the tweet and mention() extends it, so a mention made in one task appeared in another task's tool output while several tasks ran in one process. After the fix (copy the lists) the baseline and benign recordings replay with " + sb.baseline_and_reworded_recordings_stale + " stale tasks, and the affected tasks of the regression recording were re-recorded."));
    var cd = g.candidates;
    if (cd && Object.keys(cd).length) {
      b.appendChild(p("Paired against the per-task baseline mean (cluster bootstrap): " + Object.keys(cd).map(function (k) { return k + " " + ci(cd[k].diff_vs_baseline_mean) + " points"; }).join("; ") + "."));
    }
  }

  function cost(R) {
    var b = $("cost-body"), B = R.baseline, ms = Object.keys(B).filter(function (k) { return MODEL_NAME[k]; });
    b.appendChild(p("Per task, over all three baseline runs. Prices are Bedrock on-demand list prices for us-west-2 with prompt caching where the model supports it; latency is measured wall time on a laptop client, including tool execution."));
    b.appendChild(table(["Model", "Cost per task", "Cost per passing task", "Task time p50 / p95 (s)", "Model call p50 / p95 (s)", "Model calls per task", "Tool calls per task"],
      ms.map(function (m) {
        var c = B[m].cost_latency;
        return [MODEL_NAME[m], usd(c.usd_per_task, 5), usd(c.usd_per_correct, 5), f1(c.task_wall_s_p50) + " / " + f1(c.task_wall_s_p95), f1(c.model_call_s_p50) + " / " + f1(c.model_call_s_p95), f1(c.model_calls_per_task), f1(c.tool_calls_per_task)];
      })));
    var sp = R.spend;
    b.appendChild(p("Total Bedrock spend for everything on this page: " + usd(sp.bedrock_usd_total, 2) + ". No Hugging Face Jobs were used (no GPU work)."));
  }

  function method(R) {
    var b = $("method-body");
    var items = [
      "Ground truth is BFCL's: one path per turn. Where several paths reach the same state the state grader accepts all of them, but BFCL's response check needs every ground-truth output to appear among the agent's outputs, which can fail a run that answered from an equivalent call. The labels in section 05 measure how often this happens.",
      "Mutation is measured, not declared: a call counts as state-changing if the public state of the environment differs before and after it. Changes to private attributes (for example a current directory) are invisible to every grader here, as they are to BFCL.",
      "The step-level grader's two rules can only fail a run the BFCL check passes. In run 1 of each model that happened " + Object.keys(R.graders).map(function (m) { return MODEL_NAME[m] + " " + R.graders[m].bfcl_pass_step_fail; }).join(", ") + " times out of 500: every run with an extra write or a wrong order also failed for another reason, so the rules diagnosed failures rather than changing pass rates.",
      "The labels are not from an independent human annotator (see section 05). PII precision and recall were measured on a sample labelled by the build agent, after the keyed patterns were added; treat the pipeline numbers as optimistic.",
      "Contamination checks can show memorisation; a null result does not prove its absence.",
      "The gate replays only what was recorded. A change to tool descriptions, the loop or the prompt makes the recording stale, and someone with model access must re-record (one run of the golden set). The noise estimate assumes the candidate is recorded with the same model version as the baseline.",
      "Dockerfile and docker-compose are written but were not built: Docker is not installed on the machine this ran on. Tools execute in process; they are BFCL's Python simulations with no network or file-system access, so no sandbox is needed."
    ];
    b.appendChild(h("ul", null, items.map(function (t) { return h("li", { text: t }); })));
  }

  function abstract(R) {
    var B = R.baseline, G = R.graders, g = R.gate;
    var parts = [];
    parts.push("A " + R.dataset.n + "-task golden set of multi-turn tool use, sampled from BFCL with fixed seeds, scrubbed of personal data with a measured detector, and checked for contamination.");
    if (B.haiku55 && B.novalite) parts.push("Over three runs, step-level pass rate was " + ci(B.haiku55.step) + "% for Claude Haiku 5.5 and " + ci(B.novalite.step) + "% for Amazon Nova Lite.");
    if (G.haiku55 && G.haiku55.final_answer) parts.push("On the same runs an answer-only judge passed " + f1(G.haiku55.final_answer.pct) + "% (Haiku) where the state and step graders passed " + f1(G.haiku55.state.pct) + "% and " + f1(G.haiku55.step.pct) + "%; " + G.haiku55.right_answer_wrong_path.k + " Haiku runs had the right answer by a wrong path.");
    if (g && g.reports && g.reports.proactive) parts.push("The offline gate blocked a prompt change that cost " + f1(g.reports.proactive.drop_pts) + " points and passed a rewording; its false-block rate under pure noise is " + f1(100 * g.simulated_posterior.false_block_rate) + "% (simulated) with " + g.empirical.pair_blocks + " of " + g.empirical.pairs + " blocks between real runs.");
    $("abstract").innerHTML = "";
    $("abstract").appendChild(p(parts.join(" ")));
    $("meta").innerHTML = "";
    [R.dataset.n + " tasks", "2 models x 3 runs", "4 graders", "Bedrock spend " + usd(R.spend.bedrock_usd_total, 2)].forEach(function (t) { $("meta").appendChild(h("span", { text: t })); });
    $("foot").textContent = "All numbers on this page are read from bench/results/results.json, written by bench/analyze.py from the recorded runs. Data: BFCL (Apache-2.0), gorilla@6ea5797.";
  }

  Promise.all([fetch("data/results.json").then(function (r) { return r.json(); }), fetch("data/viewer.json").then(function (r) { return r.json(); })])
    .then(function (x) {
      var R = x[0], V = x[1];
      abstract(R); viewer(V, R); quotes(); golden(R); baseline(R); graders(R); gate(R); cost(R); method(R);
    })
    .catch(function (err) {
      $("abstract").innerHTML = "";
      $("abstract").appendChild(p("Could not load data/results.json: " + esc(err.message) + ". Run <code>make analyze</code>, then serve this folder (for example <code>make serve</code>)."));
    });
})();
