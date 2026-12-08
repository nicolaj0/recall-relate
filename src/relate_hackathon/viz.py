"""Standalone HTML view of the provenance graph, with an optional before/after toggle."""
from __future__ import annotations

import json


def snapshot(db, terms: bool = False) -> dict:
    """The whole graph as plain data: {nodes: [{id, label, props}], edges: [{from, type, to}]}."""
    nodes = [
        {"id": f"{row['label']}:{row['props']['id']}", "label": row["label"],
         "props": {k: v for k, v in row["props"].items() if k != "embedding"}}
        for row in (r.data() for r in db.execute(
            "MATCH (n) WHERE $terms OR NOT n:Term RETURN labels(n)[0] AS label, properties(n) AS props",
            {"terms": terms}))
    ]
    edges = [
        {"from": f"{row['la']}:{row['a']}", "type": row["type"], "to": f"{row['lb']}:{row['b']}"}
        for row in (r.data() for r in db.execute(
            "MATCH (a)-[r]->(b) WHERE $terms OR NOT b:Term RETURN labels(a)[0] AS la, a.id AS a, "
            "type(r) AS type, labels(b)[0] AS lb, b.id AS b", {"terms": terms}))
    ]
    return {"nodes": nodes, "edges": edges}


def render(after: dict, before: dict | None = None) -> str:
    data = json.dumps({"before": before, "after": after}).replace("</", "<\\/")
    return TEMPLATE.replace("/*DATA*/null", data)


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Recall graph</title>
<style>
  :root {
    --bg: #f7f7f5; --panel: #ffffff; --ink: #1c1d1f; --muted: #6b6f76; --line: #c9ccd1;
    --node: #ffffff; --node-border: #9aa0a8;
    --valid: #1f7a4d; --valid-bg: #e4f4ea;
    --stale: #b3261e; --stale-bg: #fbe6e4;
    --corrected: #1d5fbf; --corrected-bg: #e3edfb;
    --pending: #9a5b00; --pending-bg: #fbf0d9;
    --correction: #6b3fa0; --correction-bg: #efe7f8;
    --outdated-bg: #ececec;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #17181a; --panel: #1f2023; --ink: #ececec; --muted: #9a9ea6; --line: #4a4d53;
      --node: #26282c; --node-border: #6d727a;
      --valid: #5fcf94; --valid-bg: #173326;
      --stale: #ff8a80; --stale-bg: #3d1c1a;
      --corrected: #8ab4f8; --corrected-bg: #1a2a44;
      --pending: #f2b955; --pending-bg: #3a2c10;
      --correction: #c9a6f5; --correction-bg: #2c2140;
      --outdated-bg: #2a2b2e;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 20px 24px 32px; background: var(--bg); color: var(--ink);
         font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
  header { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 20px; margin-bottom: 14px; }
  h1 { font-size: 18px; margin: 0; font-weight: 650; }
  .toggle { display: inline-flex; border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
  .toggle button { font: inherit; padding: 6px 16px; border: 0; background: var(--panel);
                   color: var(--ink); cursor: pointer; }
  .toggle button[aria-pressed="true"] { background: var(--ink); color: var(--bg); }
  #summary { color: var(--muted); }
  .legend { display: flex; flex-wrap: wrap; gap: 6px 16px; color: var(--muted); font-size: 12.5px;
            margin-bottom: 10px; }
  .legend i { display: inline-block; width: 12px; height: 12px; border-radius: 3px;
              border: 1.5px solid; vertical-align: -2px; margin-right: 5px; }
  .card { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 8px; }
  svg { display: block; width: 100%; height: auto; }
  .col { fill: var(--muted); font-size: 11px; letter-spacing: .08em; font-weight: 600; }
  .edge { fill: none; stroke: var(--line); stroke-width: 1.4; transition: opacity .45s, stroke .45s; }
  .edge.SUPERSEDED_BY { stroke: var(--muted); stroke-dasharray: 5 4; }
  .edge.SUPERSEDES { stroke: var(--correction); stroke-dasharray: 5 4; }
  .edge.CORRECTS, .edge.BASED_ON { stroke: var(--correction); stroke-dasharray: 2 4; }
  .edge.TO_CHECK { stroke: var(--pending); stroke-width: 2.2; stroke-dasharray: 7 4; }
  .edge.broken { stroke: var(--stale); stroke-width: 2.2; }
  .node { cursor: pointer; transition: opacity .45s; }
  .node rect { fill: var(--node); stroke: var(--node-border); stroke-width: 1.4; transition: fill .45s, stroke .45s; }
  .node .cap { fill: var(--muted); font-size: 9.5px; letter-spacing: .07em; font-weight: 600; }
  .node .lbl { fill: var(--ink); font-size: 12.5px; }
  .node.valid rect { fill: var(--valid-bg); stroke: var(--valid); }
  .node.valid .cap { fill: var(--valid); }
  .node.stale rect { fill: var(--stale-bg); stroke: var(--stale); stroke-width: 2.2; }
  .node.stale .cap { fill: var(--stale); }
  .node.corrected rect { fill: var(--corrected-bg); stroke: var(--corrected); }
  .node.corrected .cap { fill: var(--corrected); }
  .node.pending rect { fill: var(--pending-bg); stroke: var(--pending); stroke-width: 2.2; }
  .node.pending .cap { fill: var(--pending); }
  .node.dropped rect { fill: var(--outdated-bg); stroke-dasharray: 5 4; }
  .node.dropped .lbl { fill: var(--muted); text-decoration: line-through; }
  .node.Correction rect { fill: var(--correction-bg); stroke: var(--correction); }
  .node.Correction .cap { fill: var(--correction); }
  .node.outdated rect { fill: var(--outdated-bg); stroke-dasharray: 5 4; }
  .node.outdated .lbl { fill: var(--muted); text-decoration: line-through; }
  .node.selected rect { stroke-width: 3; }
  .hidden { opacity: 0; pointer-events: none; }
  #detail { margin-top: 12px; padding: 12px 14px; min-height: 64px; }
  #detail h2 { font-size: 12px; margin: 0 0 4px; color: var(--muted); letter-spacing: .06em; }
  #detail p { margin: 0; max-width: 90ch; }
</style>
</head>
<body>
<header>
  <h1>Recall &mdash; provenance graph</h1>
  <div class="toggle" id="toggle" hidden>
    <button type="button" data-state="before">Before revision</button>
    <button type="button" data-state="after">After revision</button>
  </div>
  <span id="summary"></span>
</header>
<div class="legend">
  <span><i style="background:var(--valid-bg);border-color:var(--valid)"></i>valid answer</span>
  <span><i style="background:var(--stale-bg);border-color:var(--stale)"></i>stale answer (a passage it rests on changed)</span>
  <span><i style="background:var(--pending-bg);border-color:var(--pending)"></i>draft correction awaiting approval</span>
  <span><i style="background:var(--corrected-bg);border-color:var(--corrected)"></i>corrected answer</span>
  <span><i style="background:var(--correction-bg);border-color:var(--correction)"></i>correction</span>
  <span><i style="background:transparent;border-color:var(--pending);border-style:dashed"></i>to check: a related passage in another document changed</span>
  <span><i style="background:var(--outdated-bg);border-color:var(--node-border);border-style:dashed"></i>outdated passage</span>
</div>
<div class="card"><svg id="graph" role="img" aria-label="Provenance graph"></svg></div>
<div class="card" id="detail"><h2>DETAILS</h2><p>Click a node to read its full text.</p></div>
<script>
const DATA = /*DATA*/null;
const NS = "http://www.w3.org/2000/svg";
const COLS = ["CUSTOMER", "QUESTION", "ANSWER", "PASSAGE", "SOURCE"];
const COL = {Customer: 0, Question: 1, Answer: 2, Correction: 2, Passage: 3, Source: 4};
const W = 210, H = 44, GAP = 78, ROW = 60, PAD = 16, TOP = 30;

const states = {after: index(DATA.after), before: DATA.before ? index(DATA.before) : null};
function index(snap) {
  return {nodes: new Map(snap.nodes.map(n => [n.id, n])),
          edges: new Set(snap.edges.map(e => e.from + "|" + e.type + "|" + e.to))};
}

// Layout is computed once from the "after" graph (nothing is ever deleted), so a node
// keeps the same place in both views.
const all = DATA.after;
const byId = new Map(all.nodes.map(n => [n.id, n]));
const out = (id, type) => all.edges.filter(e => e.from === id && e.type === type).map(e => e.to);
const into = (id, type) => all.edges.filter(e => e.to === id && e.type === type).map(e => e.from);
const of = label => all.nodes.filter(n => n.label === label);
const pos = new Map();

const sources = of("Source").sort((a, b) => a.id.localeCompare(b.id));
const passages = sources.flatMap(s => into(s.id, "FROM").map(id => byId.get(id))
  .sort((a, b) => a.props.key.localeCompare(b.props.key) || a.props.version - b.props.version));
const answers = of("Answer").sort((a, b) => String(a.props.created_at).localeCompare(String(b.props.created_at)));
const middle = answers.flatMap(a => [a, ...into(a.id, "CORRECTS").map(id => byId.get(id))]);
const height = Math.max(passages.length, middle.length, 1) * ROW;
const x = col => PAD + col * (W + GAP);
const spread = (list, col) => list.forEach((n, i) =>
  pos.set(n.id, {x: x(col), y: TOP + (i + 0.5) * height / list.length - H / 2}));
const mean = ids => ids.reduce((s, id) => s + pos.get(id).y, 0) / ids.length;

spread(passages, 3);
spread(middle, 2);
sources.forEach(s => pos.set(s.id, {x: x(4), y: mean(into(s.id, "FROM"))}));
of("Question").forEach(q => pos.set(q.id, {x: x(1), y: mean(into(q.id, "ANSWERS"))}));
of("Customer").map(c => ({c, y: mean(out(c.id, "ASKED"))})).sort((a, b) => a.y - b.y)
  .reduce((floor, {c, y}) => { y = Math.max(y, floor); pos.set(c.id, {x: x(0), y}); return y + H + 10; }, 0);

const svg = document.getElementById("graph");
svg.setAttribute("viewBox", `0 0 ${x(4) + W + PAD} ${TOP + height + PAD}`);
const el = (name, attrs, parent, text) => {
  const node = document.createElementNS(NS, name);
  for (const k in attrs) node.setAttribute(k, attrs[k]);
  if (text !== undefined) node.textContent = text;
  parent.appendChild(node);
  return node;
};
COLS.forEach((name, i) => el("text", {x: x(i), y: 14, class: "col"}, svg, name));

const edgeEls = all.edges.filter(e => pos.has(e.from) && pos.has(e.to)).map(e => {
  let a = pos.get(e.from), b = pos.get(e.to), d;
  if (a.x === b.x) {
    const ay = a.y + H / 2, by = b.y + H / 2;
    d = Math.abs(ay - by) <= ROW * 1.1
      ? `M${a.x + W / 2},${ay} L${b.x + W / 2},${by}`
      : `M${a.x + W},${ay} C${a.x + W + 34},${ay} ${a.x + W + 34},${by} ${b.x + W},${by}`;
  } else {
    if (a.x > b.x) [a, b] = [b, a];
    const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2, m = (x1 + x2) / 2;
    d = `M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}`;
  }
  const path = el("path", {d, class: "edge " + e.type}, svg);
  el("title", {}, path, e.type);
  return {e, path, key: e.from + "|" + e.type + "|" + e.to};
});

const cut = (text, max) => text.length > max ? text.slice(0, max - 1).trimEnd() + "…" : text;
const describe = n => {
  const p = n.props;
  switch (n.label) {
    case "Customer": return {cap: "CUSTOMER", text: p.name, cls: ""};
    case "Question": return {cap: "QUESTION", text: p.text, cls: ""};
    case "Answer": return {cap: "ANSWER · " + p.status, text: p.text, cls: p.status};
    case "Correction": return {cap: "CORRECTION · " + p.status, text: p.text,
                               cls: p.status === "rejected" || p.status === "obsolete" ? "dropped" : ""};
    case "Passage": return {cap: "PASSAGE v" + p.version + " · " + (p.current ? "current" : "outdated"),
                            text: p.heading, full: p.heading + " — " + p.text, cls: p.current ? "" : "outdated"};
    default: return {cap: "SOURCE · v" + p.version, text: p.title, cls: ""};
  }
};

let current = states.before ? "before" : "after", selected = null;
const nodeEls = all.nodes.filter(n => pos.has(n.id)).map(n => {
  const p = pos.get(n.id);
  const g = el("g", {transform: `translate(${p.x},${p.y})`, tabindex: 0}, svg);
  el("rect", {width: W, height: H, rx: 8}, g);
  const cap = el("text", {x: 10, y: 16, class: "cap"}, g);
  const lbl = el("text", {x: 10, y: 33, class: "lbl"}, g);
  const title = el("title", {}, g);
  const pick = () => { selected = n.id; draw(); };
  g.addEventListener("click", pick);
  g.addEventListener("keydown", ev => { if (ev.key === "Enter" || ev.key === " ") pick(); });
  return {id: n.id, label: n.label, g, cap, lbl, title};
});

function draw() {
  const state = states[current];
  for (const n of nodeEls) {
    const here = state.nodes.get(n.id);
    if (!here) { n.g.setAttribute("class", "node hidden"); continue; }
    const d = describe(here);
    n.cap.textContent = d.cap;
    n.lbl.textContent = cut(d.text, 31);
    n.title.textContent = d.full || d.text;
    n.g.setAttribute("class", `node ${n.label} ${d.cls}${n.id === selected ? " selected" : ""}`);
  }
  for (const {e, path, key} of edgeEls) {
    const target = state.nodes.get(e.to);
    const broken = e.type === "CITES" && target && !target.props.current;
    path.setAttribute("class", `edge ${e.type}${state.edges.has(key) ? "" : " hidden"}${broken ? " broken" : ""}`);
  }
  const counts = {};
  for (const n of state.nodes.values()) if (n.label === "Answer") counts[n.props.status] = (counts[n.props.status] || 0) + 1;
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  document.getElementById("summary").textContent = total
    ? `${total} answer${total > 1 ? "s" : ""}: ` + ["valid", "stale", "pending", "corrected"].filter(s => counts[s]).map(s => `${counts[s]} ${s}`).join(", ")
    : "no answers yet";
  for (const b of document.querySelectorAll("#toggle button")) b.setAttribute("aria-pressed", b.dataset.state === current);
  const chosen = selected && state.nodes.get(selected);
  if (chosen) {
    const d = describe(chosen), box = document.getElementById("detail");
    box.querySelector("h2").textContent = d.cap;
    box.querySelector("p").textContent = d.full || d.text;
  }
}

if (states.before) {
  const toggle = document.getElementById("toggle");
  toggle.hidden = false;
  toggle.addEventListener("click", ev => { if (ev.target.dataset.state) { current = ev.target.dataset.state; draw(); } });
  if (location.hash === "#after") current = "after";
}
draw();
</script>
</body>
</html>
"""
