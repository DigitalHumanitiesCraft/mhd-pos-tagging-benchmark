// Every number comes from data/*.json (built by `mhd-bench site-data`).
// The page itself compares a predicted tag with the gold tag, adds up and takes
// shares. It runs no statistics. State lives in the hash, so every view can be linked.

const VIEW = document.getElementById("view");
const STATUS = document.getElementById("status");
const REPO = "https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark";
const MAIN_GROUP = "v2-c200";
// The sentence on the first page: M033, second sentence of the text.
const HERO = { doc: "M033", sentence: 1 };

const GROUP_TITLES = {
  "v2-c200": "Text in pieces of 200 words",
  "v2-c2000": "Whole text in one call",
  "v2-c20-local": "Local model, pieces of 20 words",
  "paper-c200": "Before the parser fix, pieces of 200 words",
  "paper-c2000": "Before the parser fix, whole text",
};

const GROUP_SHORT = {
  "v2-c200": "200 words",
  "v2-c2000": "whole text",
  "v2-c20-local": "20 words",
  "paper-c200": "200 words, before the fix",
  "paper-c2000": "whole text, before the fix",
};

const TAG_NAMES = {
  NOM: "Noun", NAM: "Proper noun", ADJ: "Adjective", ADV: "Adverb", DET: "Determiner",
  POS: "Possessive", PRO: "Pronoun", PRP: "Preposition", NEG: "Negation", NUM: "Numeral",
  SCNJ: "Subordinating conjunction", CCNJ: "Coordinating conjunction", VRB: "Full verb",
  VEX: "Auxiliary verb", VEM: "Modal verb", INJ: "Interjection",
};

/* ---------- helpers ---------- */

function h(name, attrs, ...children) {
  const el = document.createElement(name);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}
function s(name, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}
const cache = new Map();
function load(path) {
  if (!cache.has(path)) {
    const request = fetch(`data/${path}`).then((r) => {
      if (!r.ok) throw new Error(`data/${path} answered ${r.status}`);
      return r.json();
    });
    request.catch(() => cache.delete(path));
    cache.set(path, request);
  }
  return cache.get(path);
}
const nf = new Intl.NumberFormat("en-US");
const int = (n) => nf.format(n);
const pct = (x, d = 2) => (x === null || x === undefined ? "none" : (x * 100).toFixed(d));
const share = (x) => (x === null || x === undefined ? "none" : `${pct(x, 1)}%`);
const pp = (x) => (x > 0 ? "+" : x < 0 ? "\u2212" : "") + Math.abs(x).toFixed(2);
const pval = (p) => (p < 0.0001 ? "< 0.0001" : p.toFixed(4));
const num = (text, cls = "") => h("td", { class: `num ${cls}` }, text);
function duration(sec) {
  if (sec === null || sec === undefined) return "not logged";
  const min = Math.round(sec / 60);
  return min < 1 ? `${Math.round(sec)} s` : min < 120 ? `${min} min` : `${(sec / 3600).toFixed(1)} h`;
}
const short = (id) => id.slice(id.lastIndexOf("/") + 1);
const groupOf = (id) => id.slice(0, id.indexOf("/"));
const runFile = (id) => `runs/${id.replace("/", "__")}.json`;

function select(label, options, value, onchange) {
  const sel = h("select", { onchange: (e) => onchange(e.target.value) },
    options.map((o) => (o.options
      ? h("optgroup", { label: o.label }, o.options.map((i) => h("option", { value: i[0], selected: i[0] === value }, i[1])))
      : h("option", { value: o[0], selected: o[0] === value }, o[1]))));
  return h("label", {}, h("span", {}, label), sel);
}
function table(caption, heads, rows, cls = "") {
  return h("div", { class: "scroll", tabindex: "0", role: "region", "aria-label": caption },
    h("table", { class: cls },
      h("caption", {}, h("span", {}, caption)),
      h("thead", {}, h("tr", {}, heads.map((x) => (Array.isArray(x)
        ? h("th", { scope: "col", class: x[1] }, x[0]) : h("th", { scope: "col" }, x))))),
      h("tbody", {}, rows)));
}

/* ---------- state ---------- */

function readHash() {
  const [view, query] = location.hash.slice(1).split("?");
  return { view: view || "start", params: new URLSearchParams(query || "") };
}
function go(view, params) {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString();
  location.hash = q ? `${view}?${q}` : view;
}
const link = (view, params, text) =>
  h("a", { href: `#${view}?${new URLSearchParams(params)}` }, text);

/* ---------- plots ---------- */

function scaleFor(values) {
  const lo = Math.floor(Math.min(...values) * 100);
  const hi = Math.ceil(Math.max(...values) * 100);
  const step = hi - lo > 20 ? 10 : hi - lo > 6 ? 2 : 1;
  const ticks = [];
  for (let t = lo; t <= hi; t += step) ticks.push(t);
  return { x: (v) => ((v * 100 - lo) / (hi - lo)) * 100, ticks, pos: (t) => ((t - lo) / (hi - lo)) * 100 };
}
function plotSvg(scale, marks, label) {
  const svg = s("svg", { role: "img", "aria-label": label });
  for (const t of scale.ticks) svg.append(s("line", { class: "grid", x1: `${scale.pos(t)}%`, x2: `${scale.pos(t)}%`, y1: 0, y2: 26 }));
  marks.forEach((m) => svg.append(m));
  return h("div", { class: "plot" }, svg);
}
const axis = (scale) => h("div", { class: "axis", "aria-hidden": "true" },
  scale.ticks.map((t) => h("span", { style: `left:${scale.pos(t)}%` }, `${t}%`)));
const ciMark = (scale, [a, b]) => s("line", { class: "ci", x1: `${scale.x(a)}%`, x2: `${scale.x(b)}%`, y1: 13, y2: 13 });
const dotMark = (scale, v, behind) => s("circle", { class: behind ? "dot behind" : "dot", cx: `${scale.x(v)}%`, cy: 13, r: 5.5 });

/* ---------- results ---------- */

async function results(params) {
  const [meta, board, variance, deltas, hero] = await Promise.all([
    load("meta.json"), load("leaderboard.json"), load("variance.json"), load("deltas.json"),
    load(`tokens/${HERO.doc}.json`)]);
  const key = Object.hasOwn(board.groups, params.get("group")) ? params.get("group") : MAIN_GROUP;
  const { runs } = board.groups[key];
  const tied = runs.filter((r) => r.indistinguishable_from_best).length;
  return [
    h("h1", {}, `${runs.length > 1 ? `The best of ${runs.length} model setups` : runs[0].model} tags ${pct(runs[0].accuracy, 1)}% of the words as the experts did`),
    h("p", { class: "lead" },
      `${runs.length > 1 ? `${tied} of the ${runs.length}, the best included, are too close to call. ` : ""}The test set is ${int(meta.benchmark.tokens_evaluable)} words from ${meta.benchmark.documents} Middle High German texts from the Referenzkorpus Mittelhochdeutsch, with tags checked by experts.`),
    heroSentence(hero, meta, key),
    leaderboard(meta, board, key, variance, deltas),
    board.groups[key].runs.length > 1 ? pairSection(board.groups[key], key, params) : null,
    varianceSection(variance),
    deltaSection(deltas),
  ];
}

function heroSentence(doc, meta, key) {
  const runIdx = doc.runs.map((r, i) => [r, i]).filter(([r]) => groupOf(r) === key).map(([, i]) => i);
  let disputed = false;
  const items = doc.sentences[HERO.sentence].map((t) => {
    if (!t.p) return h("li", { class: "gl plain" }, h("span", { class: "g" }), h("span", { class: "w", lang: "gmh" }, t.f), h("span", { class: "x" }));
    const counts = new Map();
    for (const i of runIdx) {
      const tag = doc.tags[t.p[i]];
      if (tag !== t.g) counts.set(tag, (counts.get(tag) || 0) + 1);
    }
    if (t.va && counts.size) disputed = true;
    const wrong = [...counts].sort((a, b) => b[1] - a[1])
      .map(([tag, n]) => (runIdx.length === 1 ? `the model says ${tag}` : n === runIdx.length ? `all ${n} say ${tag}` : `${n} of ${runIdx.length} say ${tag}`)).join(", ");
    return h("li", { class: `gl ${wrong ? "wrong" : ""}` },
      h("span", { class: "g" }, t.g), h("span", { class: "w", lang: "gmh" }, t.f), h("span", { class: "x" }, wrong));
  });
  return h("figure", { class: "hero-figure" },
    h("ol", { class: "gloss hero" }, items),
    h("figcaption", { class: "note" },
      `From the ${doc.title}. Above each word the tag given by the experts, below it in red what the ${runIdx.length === 1 ? "model says" : "models say"} instead. `,
      disputed ? link("about", { section: "vex" }, "Why the verb is disputed") : null));
}

function leaderboard(meta, board, key, variance, deltas) {
  const group = board.groups[key];
  const info = meta.groups.find((g) => g.key === key);
  const scale = scaleFor(group.runs.flatMap((r) => r.wilson));
  const several = group.runs.length > 1;
  const heads = ["Model", ["Accuracy", "num"], [h("div", {}, "With 95% interval", axis(scale)), ""], ["Without haben, s\u00een, werden", "num"], ["Macro F1", "num"], ["Run time", "num"]];
  if (several) heads.splice(2, 0, "Against the best");
  const rows = group.runs.flatMap((r) => {
    const id = `d-${r.id.replace(/[^a-z0-9]/gi, "-")}`;
    const detail = h("tr", { class: "detail", id, hidden: true }, h("td", { colspan: heads.length }, h("div", { class: "in-view" }, runDetail(r))));
    const button = h("button", {
      class: "expand", type: "button", "aria-expanded": "false", "aria-controls": id,
      onclick: (e) => {
        detail.hidden = !detail.hidden;
        e.currentTarget.setAttribute("aria-expanded", String(!detail.hidden));
      },
    }, r.model);
    const cells = [
      h("th", { scope: "row" }, button, h("span", { class: "route" }, r.route ? `through ${r.route}` : "tool not recorded")),
      num(`${pct(r.accuracy)}%`, "strong"),
      h("td", { style: "width:30%" }, plotSvg(scale, [ciMark(scale, r.wilson), dotMark(scale, r.accuracy, several && !r.indistinguishable_from_best)],
        `${pct(r.accuracy)}%, interval ${pct(r.wilson[0])} to ${pct(r.wilson[1])}%`)),
    ];
    if (several) cells.splice(2, 0, h("td", { class: r.indistinguishable_from_best ? "dim" : "" },
      r.id === group.best ? "highest score" : r.indistinguishable_from_best ? "too close to call" : "behind"));
    cells.push(num(`${pct(r.va_excluded.accuracy)}%`), num(`${pct(r.macro_f1, 1)}%`), num(duration(r.wall_seconds), r.wall_seconds ? "" : "dim"));
    return [h("tr", {}, cells), detail];
  });
  const options = [
    { label: "Current runs", options: meta.groups.filter((g) => !g.archived).map((g) => [g.key, GROUP_TITLES[g.key] || g.title]) },
    { label: "Archived runs", options: meta.groups.filter((g) => g.archived).map((g) => [g.key, GROUP_TITLES[g.key] || g.title]) }];
  return h("section", {},
    h("h2", {}, "Accuracy"),
    h("div", { class: "filters" }, select("Runs made the same way", options, key, (v) => go("results", { group: v }))),
    groupNote(info, deltas.parser[0].truncated.tokens, deltas.parser[0].tokens),
    table(`${GROUP_TITLES[key] || info.title}: ${int(group.runs[0].tokens)} words each. Open a model for how it was run.`, heads, rows, "wide"),
    several ? h("ul", { class: "legend" },
      h("li", {}, legendSvg(false), "best, or too close to it to call"),
      h("li", {}, legendSvg(true), "behind the best"),
      h("li", {}, `${group.robust_pairs} of ${group.family_size} pairs of models differ after correction for multiple tests`)) : null,
    h("p", { class: "note" }, `Compare models only inside one table. Each row shows one run, and the same model run again has landed up to ${(Math.max(...variance.models.map((m) => m.summary.accuracy.range)) * 100).toFixed(2)} points away, see `,
      link("results", { group: key, section: "variance" }, "three runs of one model"), "."),
    h("p", { class: "note" }, "The three models on the ", h("a", { href: "#start" }, "start page"), " come from another run, of 19 December, with every text sent whole. The words differ too. There, \u201cpractically equal\u201d means that the gap to the best is under 1 point, its margin of error included. Here, \u201cbehind\u201d means that the statistical test can tell the two runs apart, even when the gap is smaller than that."));
}
function legendSvg(behind) {
  const svg = s("svg", { viewBox: "0 0 30 14", class: "key", "aria-hidden": "true" });
  svg.append(s("line", { x1: 2, x2: 28, y1: 7, y2: 7, class: "ci" }));
  svg.append(s("circle", { class: behind ? "dot behind" : "dot", cx: 15, cy: 7, r: 5 }));
  return svg;
}
function groupNote(info, cut, total) {
  const archived = `Runs made before a parser fix: ${int(cut)} of the ${int(total)} words, those broken across a line, reached the models cut off. Kept for the record.`;
  const notes = {
    "v2-c2000": "Each text goes to the model whole, in a single call. claude-fable-5-2 and gemini-4-carbon-low were run three times, this table shows the first run.",
    "v2-c20-local": "An open model on a laptop with 8 GB of graphics memory. It loses count on longer lists, so it got pieces of 20 words. Its numbers do not compare with the other tables.",
    "paper-c200": archived,
    "paper-c2000": archived,
  };
  return notes[info.key] ? h("p", {}, notes[info.key]) : null;
}
function runDetail(r) {
  const item = (k, v) => [h("div", {}, h("dt", {}, k), h("dd", {}, v))];
  const isolation = r.isolated === true ? "yes, the user's own instructions were kept out"
    : r.isolated === false ? "no, the tool also loads the user's own instructions" : "not checked";
  const source = { flag: "set for this run", "model id": "part of the model name", "model default": "left at the model's default", "not recorded": "not recorded" };
  return [
    h("dl", {},
      item("Correct", `${int(r.correct)} of ${int(r.tokens)} words`),
      item("95% interval", `${pct(r.wilson[0])} to ${pct(r.wilson[1])}%`),
      item("Without haben, s\u00een, werden", `${int(r.va_excluded.correct)} of ${int(r.va_excluded.tokens)} words`),
      item("Reached through", `${r.route || "not recorded"}${r.route_source === "logged" ? "" : " (from the paper draft, not logged)"}`),
      item("Isolated from user settings", isolation),
      item("Reasoning level", r.reasoning ? `${r.reasoning}, ${source[r.reasoning_source] || r.reasoning_source}` : source[r.reasoning_source] || "not recorded"),
      item("Calls to the model", r.calls === null ? "not logged" : int(r.calls)),
      item("Aborted attempts before", r.date && r.calls !== null ? String(r.failed_attempts) : "not logged"),
      item(groupOf(r.id).startsWith("paper") ? "Date of the file, not of the run" : "Date", r.date || "not recorded"),
      item("Settings fingerprint", h("code", {}, r.config_hash))),
    h("p", {}, link("errors", { run: r.id }, "See its errors"), " or ", link("text", { run: r.id }, "read the texts with its tags"), "."),
  ];
}

function pairSection(group, key, params) {
  const ids = group.runs.map((r) => r.id);
  const current = ids.includes(params.get("vs")) ? params.get("vs") : group.best;
  const rows = group.pairs.filter((p) => p.a === current || p.b === current).map((p) => {
    const first = p.a === current;
    const diff = first ? p.diff_pp : -p.diff_pp;
    return { other: first ? p.b : p.a, diff, mine: first ? p.n_a_only : p.n_b_only, theirs: first ? p.n_b_only : p.n_a_only, p };
  }).sort((a, b) => ids.indexOf(a.other) - ids.indexOf(b.other));
  return h("section", {},
    h("h2", {}, "Is one model really better than another?"),
    h("p", {}, "Two models that score alike still err on different words. The statistical test looks only at the words where exactly one of the two is right. A difference counts here if it survives the correction for all pairs in the table, both word by word and sentence by sentence."),
    h("div", { class: "filters" }, select("Compare", ids.map((i) => [i, short(i)]), current, (v) => go("results", { group: key, vs: v }))),
    table(`${short(current)} against the other models`,
      ["Other model", ["Difference in points", "num"], [`Only ${short(current)} right`, "num"], ["Only the other right", "num"], ["p, corrected, by word", "num"], ["p, corrected, by sentence", "num"], "Verdict"],
      rows.map((r) => h("tr", {},
        h("th", { scope: "row" }, short(r.other)), num(pp(r.diff)), num(int(r.mine)), num(int(r.theirs)),
        num(pval(r.p.p_holm)), num(pval(r.p.sentence.p_holm)),
        h("td", { class: r.p.robust ? "strong" : "dim" }, r.p.robust ? (r.diff > 0 ? "better" : "worse") : "too close to call")))));
}

function varianceSection(variance) {
  const models = variance.models;
  const scale = scaleFor(models.flatMap((m) => m.summary.runs.map((r) => r.accuracy)));
  return h("section", { id: "variance" },
    h("h2", {}, "The same model, run three times"),
    h("p", {}, "Models do not answer the same way twice. These two were each run three times over the whole test set with nothing changed. Any gap between two models that is smaller than the spread below may be chance."),
    table("Three full runs each, whole text in one call",
      ["Model", h("div", {}, "Accuracy of each run", axis(scale)), ["Lowest", "num"], ["Highest", "num"], ["Spread in points", "num"], ["Same tag in all three", "num"]],
      models.map((m) => {
        const acc = m.summary.runs.map((r) => r.accuracy);
        const { min: lo, max: hi, range } = m.summary.accuracy;
        return h("tr", {}, h("th", { scope: "row" }, m.model),
          h("td", { style: "width:34%" }, plotSvg(scale, acc.map((a) => dotMark(scale, a)), acc.map((a) => `${pct(a)}%`).join(", "))),
          num(`${pct(lo)}%`), num(`${pct(hi)}%`), num((range * 100).toFixed(2), "strong"),
          num(`${int(m.summary.all_same.count)} of ${int(m.summary.all_same.tokens)}`));
      }), "wide"));
}

function deltaSection(deltas) {
  const rows = (list, name) => list.map((d) => h("tr", {},
    h("th", { scope: "row" }, name(d)), num(`${pct(d.before_correct / d.tokens)}%`), num(`${pct(d.after_correct / d.tokens)}%`),
    num(pp(d.diff_pp), "strong"), num(int(d.won)), num(int(d.lost)), num(pval(d.p_mcnemar))));
  const heads = (a, b) => ["Model", [a, "num"], [b, "num"], ["Points", "num"], ["Words gained", "num"], ["Words lost", "num"], ["p, not corrected", "num"]];
  return h("section", {},
    h("h2", {}, "How much the setup matters"),
    h("p", {}, "The same model scores differently depending on how it is asked. Each comparison below keeps the model and changes the way it was run. Each side is one run, so part of every difference is the spread shown above."),
    h("h3", {}, "Pieces of 200 words, or the whole text"),
    table("Current runs", heads("200 words", "Whole text"), rows(deltas.chunk, (d) => short(d.after))),
    h("h3", {}, "One model, two tools"),
    table("claude-opus-5-5 in pieces of 200 words. Both were set to high reasoning. In a short test this setting made no measurable difference in the claude tool, so the levels may not be equal.", heads("antigravity", "claude"), rows(deltas.route, (d) => short(d.after))),
    h("details", {}, h("summary", {}, "Before and after the parser fix"),
    table("Archived December runs against current runs. The fix sends whole words where a line break had cut them.", heads("Before", "After"),
      rows(deltas.parser, (d) => `${short(d.after)}${groupOf(d.after) === "v2-c2000" ? ", whole text" : ""}`))));
}

/* ---------- errors ---------- */

function runOptions(meta) {
  return meta.groups.map((g) => ({ label: GROUP_TITLES[g.key] || g.title, options: g.runs.map((r) => [r, `${short(r)}, ${GROUP_SHORT[g.key] || g.title}`]) }));
}
const firstRun = (meta) => meta.groups.find((g) => g.key === MAIN_GROUP).runs[0];
const knownRun = (meta, id) => (meta.groups.some((g) => g.runs.includes(id)) ? id : firstRun(meta));

async function errors(params) {
  const meta = await load("meta.json");
  const id = knownRun(meta, params.get("run"));
  const [run, review] = await Promise.all([load(runFile(id)), load("review_sets.json")]);
  const tags = [...run.per_tag].sort((a, b) => b.support - a.support);
  const total = run.confusions.reduce((n, c) => n + c.count, 0);
  const top = run.confusions.slice(0, 12);
  const bar = (v) => h("td", { class: "bar-cell" }, h("span", { class: "bar", style: `width:${(v * 100).toFixed(2)}%` }));
  return [
    h("h1", {}, "Where the models go wrong"),
    h("div", { class: "filters" }, select("Run", runOptions(meta), id, (v) => go("errors", { run: v }))),
    h("p", { class: "lead" }, `${short(id)} gives ${int(total)} words another tag than the experts. ${int(run.va.predicted_vrb)} of these are forms of haben, s\u00een and werden that it calls full verbs. `,
      link("about", { section: "vex" }, "That is largely a conflict of guidelines"), "."),
    h("div", { class: "cols" },
      h("section", {}, h("h2", {}, "Most frequent mix-ups"),
        table(`The ${top.length} most frequent of ${run.confusions.length} kinds`, ["Experts", "Model", ["Words", "num"], ["Share of errors", "num"]],
          top.map((c) => h("tr", {}, h("td", { title: TAG_NAMES[c.gold] }, c.gold), h("td", { title: TAG_NAMES[c.predicted] }, c.predicted), num(int(c.count)), num(`${pct(c.count / total, 1)}%`))))),
      h("section", {}, h("h2", {}, "By text"),
        table("Open a text to read it with the tags of this run", ["Text", ["Words", "num"], ["Accuracy", "num"]],
          run.per_document.map((d) => h("tr", {}, h("th", { scope: "row" }, link("text", { doc: d.id, run: id }, meta.documents.find((x) => x.id === d.id).title)), num(int(d.tokens)), num(`${pct(d.accuracy)}%`)))))),
    h("section", {}, h("h2", {}, "By part of speech"),
      table("Sorted by how often the tag occurs. F1 combines precision (how many words given this tag deserve it) and recall (how many that deserve it got it).",
        ["Tag", "Meaning", ["Words", "num"], ["Precision", "num"], ["Recall", "num"], ["F1", "num"], ""],
        tags.map((t) => h("tr", {}, h("th", { scope: "row" }, t.tag), h("td", {}, TAG_NAMES[t.tag] || ""), num(int(t.support)), num(share(t.precision)), num(share(t.recall)), num(share(t.f1), "strong"), bar(t.f1 || 0))), "wide")),
    reviewSection(review),
  ];
}

function reviewSection(review) {
  const rows = [];
  for (const set of review.gold["va-excluded"].sets) {
    const r = set.references[0];
    const source = review.runs[r.run];
    const rep = source.match(/rep-(\d)/);
    rows.push(h("tr", {}, h("th", { scope: "row" }, set.name), h("td", {}, short(source) + (rep ? `, run ${rep[1]}` : "")), num(int(r.flagged)), num(int(r.flagged_errors)), num(`${pct(r.hit_rate, 1)}%`), num(`${pct(r.catch_rate, 1)}%`)));
  }
  // The start page counts all verbs, this table does not: say how the two numbers fit.
  const all = review.gold.raw.sets.filter((s) => s.kind === "two families").flatMap((s) => s.references.map((r) => r.catch_rate));
  return h("section", {}, h("h2", {}, "Which words should a person check?"),
    h("p", {}, "Checking every word of a tagged text is too much work. You can check only the words where two models disagree, or where one model disagrees with itself when run again. More than half of these words are real errors. But most errors are not among them, because models often make the same mistake."),
    table(`Whole text in one call, ${int(review.gold["va-excluded"].tokens)} words, without the forms of haben, s\u00een and werden. Errors are counted for one model per row. With these verbs counted, the two pairs of different models find only ${pct(Math.min(...all), 0)} to ${pct(Math.max(...all), 0)}% of all errors.`,
      ["Words where these disagree", "Errors of", ["Words to check", "num"], ["Real errors among them", "num"], ["Share that are errors", "num"], ["Share of all errors found", "num"]], rows));
}

/* ---------- read the texts ---------- */

const PAGE = 40;
async function text(params) {
  const meta = await load("meta.json");
  const docId = meta.documents.some((d) => d.id === params.get("doc")) ? params.get("doc") : meta.documents[0].id;
  const id = knownRun(meta, params.get("run"));
  const onlyErrors = params.get("only") === "errors";
  const doc = await load(`tokens/${docId}.json`);
  const ri = doc.runs.indexOf(id);
  if (ri < 0) throw new Error(`${id} is not in the data for ${docId}`);
  const state = (change) => go("text", { doc: docId, run: id, only: onlyErrors ? "errors" : "", ...change });
  const isWrong = (t) => t.p && doc.tags[t.p[ri]] !== t.g;
  const sentences = doc.sentences.map((tokens, i) => ({ tokens, n: i + 1 })).filter((x) => !onlyErrors || x.tokens.some(isWrong));
  const words = doc.sentences.flat().filter((t) => t.p);
  const wrong = words.filter(isWrong).length;

  const panel = h("aside", { class: "word-panel empty", "aria-live": "polite" },
    h("p", {}, "Select a word to see its lemma, its original tag and what every current run said."));
  const hint = [...panel.childNodes];
  let pressed = null;
  const close = () => {
    if (!pressed) return;
    pressed.setAttribute("aria-pressed", "false");
    pressed.focus({ preventScroll: true });
    pressed = null;
    panel.classList.add("empty");
    panel.replaceChildren(...hint);
  };
  const choose = (btn, t) => {
    if (pressed === btn) { close(); return; }
    if (pressed) pressed.setAttribute("aria-pressed", "false");
    pressed = btn;
    btn.setAttribute("aria-pressed", "true");
    panel.classList.remove("empty");
    panel.replaceChildren(
      h("button", { type: "button", class: "close", "aria-label": "Close", onclick: close }, "\u00d7"), ...wordPanel(doc, t));
    panel.scrollTop = 0;
    // On a narrow screen the panel is a sheet at the bottom: keep the word above it.
    // Near the top of the page the sheet moves up with the first scroll, so look again.
    const uncover = (again) => requestAnimationFrame(() => {
      const word = btn.getBoundingClientRect(), sheet = panel.getBoundingClientRect();
      const covered = word.right > sheet.left && word.bottom > sheet.top && word.top < sheet.bottom;
      if (!covered) return;
      window.scrollBy(0, word.bottom - sheet.top + 12);
      if (again) uncover(again - 1);
    });
    uncover(2);
  };
  const body = h("div", {});
  const more = h("button", { class: "more dh-btn", type: "button" });
  let shown = 0;
  const addPage = () => {
    for (const x of sentences.slice(shown, shown + PAGE)) {
      const words = x.tokens.map((t) => {
        const bad = isWrong(t);
        const btn = h("button", {
          type: "button", class: `gl ${bad ? "wrong" : ""} ${t.p ? "" : "plain"}`, "aria-pressed": "false",
          "aria-label": t.p ? `${t.f}, ${t.g}${bad ? `, model says ${doc.tags[t.p[ri]]}` : ""}` : `${t.f}, not scored`,
        }, h("span", { class: "g" }, t.p ? t.g : ""), h("span", { class: "w", lang: "gmh" }, t.f), h("span", { class: "x" }, bad ? doc.tags[t.p[ri]] : ""));
        btn.addEventListener("click", () => choose(btn, t));
        return btn;
      });
      body.append(h("div", { class: "sentence" }, h("span", { class: "sn" }, String(x.n)), withMarks(x.tokens, words)));
    }
    shown = Math.min(shown + PAGE, sentences.length);
    const left = sentences.length - shown;
    more.hidden = left === 0;
    more.textContent = `Show ${Math.min(PAGE, left)} more of ${left} sentences`;
  };
  more.addEventListener("click", addPage);
  addPage();

  return [
    h("h1", {}, doc.title),
    h("div", { class: "filters" },
      select("Text", meta.documents.map((d) => [d.id, `${d.title} (${int(d.tokens_evaluable)} words)`]), docId, (v) => state({ doc: v })),
      select("Tags from", runOptions(meta), id, (v) => state({ run: v })),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: onlyErrors, onchange: (e) => state({ only: e.target.checked ? "errors" : "" }) }), "Only sentences with errors")),
    h("p", {}, `${short(id)} tags ${int(words.length - wrong)} of ${int(words.length)} words as the experts did. Above each word stands the experts' tag, below it in red the model's where it differs. Grey words, such as Latin, are not scored.`),
    h("div", { class: "reader", onkeydown: (e) => { if (e.key === "Escape") close(); } }, h("div", {}, sentences.length ? body : h("p", {}, "No errors in this text. Clear the filter to read it."), more), panel),
  ];
}

// A punctuation mark goes into one unbreakable group with the word before it.
function withMarks(tokens, elements) {
  const out = [];
  elements.forEach((el, i) => {
    const mark = !tokens[i].p && /^\p{P}+$/u.test(tokens[i].f);
    if (mark && out.length) out[out.length - 1].push(el);
    else out.push([el]);
  });
  return out.map((group) => (group.length > 1 ? h("span", { class: "keep" }, group) : group[0]));
}

function wordPanel(doc, t) {
  const out = [
    h("h2", { lang: "gmh" }, t.f),
    h("dl", {},
      t.l ? [h("dt", {}, "Lemma"), h("dd", { lang: "gmh" }, t.l)] : null,
      h("dt", {}, "Experts"), h("dd", {}, t.g ? `${t.g}, ${(TAG_NAMES[t.g] || "").toLowerCase()}` : "not scored"),
      h("dt", {}, "Tag in ReM"), h("dd", {}, t.h || "none"),
      t.f1 ? [h("dt", {}, "Sent before the fix"), h("dd", { lang: "gmh" }, t.f1)] : null)];
  if (t.va) out.push(h("p", { class: "note" }, "A form of haben, s\u00een or werden. ", link("about", { section: "vex" }, "The two guidelines disagree on these.")));
  if (t.p) {
    const groups = new Map();
    doc.runs.forEach((r, i) => {
      if (groupOf(r).startsWith("paper")) return;
      const g = groupOf(r);
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push([short(r) + (g === "variance" ? `, run ${r.match(/rep-(\d)/)[1]}` : ""), doc.tags[t.p[i]]]);
    });
    const names = { "v2-c200": "Pieces of 200 words", "v2-c2000": "Whole text", "v2-c20-local": "Local model", variance: "Repeated runs, whole text" };
    for (const [g, runs] of groups) {
      runs.sort((a, b) => a[0].localeCompare(b[0]));
      out.push(h("h3", {}, names[g] || g), h("table", {}, h("tbody", {}, runs.map(([n, tag]) =>
        h("tr", {}, h("td", {}, n), h("td", { class: `num ${tag === t.g ? "" : "tag-wrong"}` }, tag))))));
    }
  }
  return out;
}

/* ---------- about ---------- */

async function about() {
  const meta = await load("meta.json");
  const b = meta.benchmark;
  return [
    h("h1", {}, "What the numbers mean"),
    h("div", { class: "prose" },
      h("p", { class: "lead" }, "Every word in the test set already has a part of speech in the Referenzkorpus Mittelhochdeutsch (ReM). There a program proposed the tags and experts checked them. A model gets the bare words and has to give each one a tag. The score is the share of words where both agree."),
      h("h2", {}, "The test set"),
      h("p", {}, `${b.documents} texts, ${int(b.tokens_evaluable)} scored words in ${int(b.sentences)} sentences. The 73 finer tags of ReM were mapped to the ${meta.tags.length} broader ones of the Mittelhochdeutsche Begriffsdatenbank (MHDBDB). Left out of the score are punctuation, gaps, Latin, and a few conjunctions whose tag in ReM is open. The texts were not drawn as a balanced sample, so the numbers speak for these texts and not for Middle High German as a whole. The models may have seen the texts, or ReM itself, in training. Nobody outside the companies can check that.`),
      table("The texts", ["Text", "ReM", ["Words and marks", "num"], ["Scored words", "num"]], meta.documents.map((d) => h("tr", {}, h("th", { scope: "row" }, link("text", { doc: d.id }, d.title)), h("td", {}, d.id), num(int(d.tokens_total)), num(int(d.tokens_evaluable))))),
      h("h2", { id: "vex" }, "The dispute over haben, s\u00een and werden"),
      h("p", {}, `ReM gives every form of these three verbs an auxiliary tag, whatever it does in the sentence. The MHDBDB guideline, which is what the models are told, wants the auxiliary tag only next to a past participle and the full verb tag everywhere else. So a model that follows its instructions loses points on many of the ${int(b.tokens_va)} words concerned.`),
      h("p", {}, "That is why the results also show the accuracy without these words. It assumes nothing about who is right. A hand check of the disputed cases is planned."),
      h("h2", {}, "How to read the results"),
      h("ul", {},
        h("li", {}, "The interval says how far the accuracy could move with another sample of words of the same kind. It says nothing about other kinds of text: between the texts of this test set alone, scores differ by several points."),
        h("li", {}, "\u201cToo close to call\u201d means that the statistical test found no reliable difference. It does not prove that two models are equally good."),
        h("li", {}, "Most models were run once. The statistical test compares the two outputs at hand. Another run of the same models could turn out differently."),
        h("li", {}, "Macro F1 counts every tag equally, also one with five words. It moves a lot when a rare tag goes wrong."),
        h("li", {}, "Run times were taken on one computer and include waiting for the provider. Read them as a rough guide.")),
      h("h2", { id: "tags" }, "The tags"),
      table(`${meta.tags.length} tags of the MHDBDB are scored`, ["Tag", "Meaning"], meta.tags.map((t) => h("tr", {}, h("th", { scope: "row" }, t), h("td", {}, TAG_NAMES[t] || ""))), "tagset"),
      h("h2", {}, "What the models were told"),
      h("p", {}, "Every model got these instructions, word for word. Tools that are not isolated add instructions of their own, the results table says which."),
      h("details", {}, h("summary", {}, "Show the instructions"),
        h("pre", { class: "wrap", tabindex: "0" }, meta.prompt.system),
        h("p", {}, "The words follow as a numbered list:"),
        h("pre", { class: "wrap", tabindex: "0" }, meta.prompt.user_template)),
      h("h2", { id: "own" }, "Test your own tagger"),
      h("p", {}, "This works for any tagger, not only for language models. ", h("a", { href: "#start" }, "Get the benchmark"), ", which includes the test set. Add a column ", h("code", {}, "tag"), " to ", h("code", {}, "benchmark/v1/input.tsv"), " and fill it. Then score the file:"),
      h("figure", { class: "dh-code" }, h("pre", { id: "score-command" }, "uv run mhd-bench score my-tags.tsv"),
        copyButton(h("button", { type: "button", class: "dh-copy", "data-copy": "score-command", "aria-live": "polite" }, "Copy"))),
      h("p", {}, "To add your result to this page, open an issue in the ", h("a", { href: `${REPO}/issues` }, "repository"), "."),
      h("h2", { id: "cite" }, "Cite and reuse"),
      h("p", {}, "To cite the benchmark:"),
      h("p", {}, "Steiner, Christian (2026). ", h("em", {}, "MHD POS Tagging Benchmark"), " (Version 0.1.0) [Software]. Digital Humanities Craft. ", h("a", { href: REPO }, REPO)),
      h("p", {}, "The texts and tags come from ReM. If you use them, also cite the corpus:"),
      h("p", {}, meta.citation_rem),
      h("p", {}, `The excerpts and their tags may be shared under ${meta.licenses.rem}. The benchmark code is under ${meta.licenses.code}. The Middle High German words are set in Junicode by Peter S. Baker, the rest in Sora and Instrument Sans, all under the SIL Open Font License.`)),
  ];
}

/* ---------- router ---------- */

const VIEWS = { results, errors, text, about };
const TITLES = { start: "Use it", results: "Example results", errors: "Errors", text: "Read the texts", about: "About the benchmark" };
const START = document.getElementById("start");
const SUBNAV = document.getElementById("subnav");
let turn = 0;
let lastView = null;
// Set by a click on a link inside the page. Filters change the hash too, but they must not move the page.
let followed = false;

function move(view, params) {
  const target = params.get("section") && document.getElementById(params.get("section"));
  if (target && (followed || lastView !== view)) {
    // The focus goes along, so that Tab and a screen reader continue from there.
    target.tabIndex = -1;
    target.focus({ preventScroll: true });
    target.scrollIntoView();
  } else if (followed || (lastView !== null && lastView !== view)) window.scrollTo(0, 0);
  followed = false;
  lastView = view;
}
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[href^='#']");
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
  if (a.classList.contains("dh-skip")) {
    // "#main" is no view, so the address stays as it is.
    e.preventDefault();
    const main = document.getElementById("main");
    main.focus({ preventScroll: true });
    main.scrollIntoView();
    return;
  }
  followed = true;
  if (a.getAttribute("href") === location.hash) { e.preventDefault(); render(); }
});

async function render() {
  const mine = ++turn;
  let { view, params } = readHash();
  if (view !== "start" && !Object.hasOwn(VIEWS, view)) { view = "start"; params = new URLSearchParams(); }
  document.querySelectorAll("a[data-view]").forEach((a) => (a.dataset.view.split(" ").includes(view) ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  document.title = `${TITLES[view]}, MHD POS Benchmark`;
  START.hidden = view !== "start";
  SUBNAV.hidden = !["results", "errors", "text"].includes(view);
  // The start page is plain HTML. It needs no data.
  if (view === "start") {
    STATUS.hidden = true;
    VIEW.replaceChildren();
    move(view, params);
    return;
  }
  STATUS.hidden = VIEW.childElementCount > 0;
  const focused = document.activeElement && document.activeElement.closest(".filters")
    ? [...VIEW.querySelectorAll(".filters select, .filters input")].indexOf(document.activeElement) : -1;
  let content;
  try {
    content = await VIEWS[view](params);
  } catch (err) {
    console.error(err);
    content = [h("h1", {}, "The data could not be loaded"),
      h("p", { class: "error-box" }, `${err.message}. Reload the page. If you run it on your own computer, build the data first with `, h("code", {}, "mhd-bench site-data --out site/data"), " and open it through a web server, not as a file.")];
  }
  if (mine !== turn) return;
  STATUS.hidden = true;
  VIEW.replaceChildren(...content.filter(Boolean));
  if (focused >= 0) {
    const again = VIEW.querySelectorAll(".filters select, .filters input")[focused];
    if (again) again.focus({ preventScroll: true });
  }
  move(view, params);
}
window.addEventListener("hashchange", render);

// The text for the agent is long. It starts folded, and without this script it is all there.
const MORE = document.getElementById("agent-more");
function foldAgentText(folded) {
  document.getElementById("agent-text").classList.toggle("folded", folded);
  MORE.setAttribute("aria-expanded", String(!folded));
  MORE.textContent = folded ? "Show the whole text" : "Show less";
}
MORE.hidden = false;
MORE.addEventListener("click", () => foldAgentText(MORE.getAttribute("aria-expanded") === "true"));
foldAgentText(true);

function copyButton(button) {
  const label = button.textContent;
  button.addEventListener("click", async () => {
    const source = document.getElementById(button.dataset.copy);
    try {
      await navigator.clipboard.writeText(source.textContent.trim());
      button.textContent = "Copied";
    } catch {
      // No access to the clipboard: show and select the text, so that Ctrl+C works.
      foldAgentText(false);
      getSelection().selectAllChildren(source);
      button.textContent = "Selected, now press Ctrl+C";
    }
    button.dataset.state = button.textContent === "Copied" ? "copied" : "failed";
    setTimeout(() => { button.textContent = label; delete button.dataset.state; }, 2500);
  });
  return button;
}
document.querySelectorAll("button[data-copy]").forEach(copyButton);
render();
