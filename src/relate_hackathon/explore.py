"""Interactive explorer for a large provenance graph: one standalone HTML page, no dependency.

Force-directed layout on a canvas. Click any node to light up its lineage: what it rests on
(upstream) and who it reaches (downstream), the same traversals Recall runs in Cypher.
"""
from __future__ import annotations

import json

from .viz import snapshot


def render(db) -> str:
    data = json.dumps(snapshot(db, terms=True)).replace("</", "<\\/")
    return PAGE.replace("__DATA__", data)


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Recall: graph explorer</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; background: #0b0f17; color: #dbe3ee;
    font: 13px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; overflow: hidden; }
  canvas { position: fixed; inset: 0; width: 100vw; height: 100vh; display: block; cursor: grab; }
  canvas.over { cursor: pointer; } canvas.drag { cursor: grabbing; }
  .bar { position: fixed; top: 12px; left: 12px; right: 352px; display: flex; gap: 8px; align-items: center;
    flex-wrap: wrap; pointer-events: none; }
  .bar > * { pointer-events: auto; }
  .card { background: rgba(17, 23, 34, .9); border: 1px solid #263042; border-radius: 10px; padding: 8px 12px;
    backdrop-filter: blur(6px); }
  h1 { font-size: 15px; margin: 0; font-weight: 650; }
  .muted { color: #8492a6; }
  input { background: #0b0f17; border: 1px solid #263042; border-radius: 7px; color: inherit; padding: 6px 9px;
    font: inherit; width: 210px; }
  button { background: #141b28; border: 1px solid #263042; border-radius: 999px; color: inherit; padding: 5px 11px;
    font: inherit; cursor: pointer; }
  button:hover { border-color: #4b5d7a; } button.on { background: #24324a; border-color: #6ea8fe; }
  button i, .legend i { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }
  .legend { position: fixed; left: 12px; bottom: 12px; display: grid; grid-template-columns: auto auto; gap: 2px 16px; }
  .legend span { white-space: nowrap; }
  aside { position: fixed; top: 12px; right: 12px; bottom: 12px; width: 328px; overflow-y: auto; }
  aside h2 { font-size: 11px; letter-spacing: .08em; text-transform: uppercase; color: #8492a6; margin: 14px 0 4px; }
  aside h2:first-child { margin-top: 0; }
  aside .title { font-size: 15px; font-weight: 650; margin: 2px 0 6px; }
  aside p { margin: 4px 0; }
  aside .big { font-size: 26px; font-weight: 700; line-height: 1.1; }
  aside a { display: block; color: #dbe3ee; text-decoration: none; padding: 2px 0; cursor: pointer;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  aside a:hover { color: #6ea8fe; }
  .tag { display: inline-block; border-radius: 999px; padding: 1px 8px; font-size: 11px; font-weight: 600;
    color: #0b0f17; }
  #tip { position: fixed; pointer-events: none; display: none; max-width: 320px; z-index: 5; }
  code { color: #9fc5ff; font-size: 12px; }
</style>
</head>
<body>
<canvas id="c"></canvas>
<div class="bar">
  <div class="card"><h1>Recall <span class="muted">graph explorer</span></h1><div class="muted" id="stats"></div></div>
  <div class="card"><input id="q" placeholder="Search a customer, passage, term…"></div>
  <div class="card" id="filters"></div>
</div>
<div class="card legend" id="legend"></div>
<aside class="card" id="panel"></aside>
<div class="card" id="tip"></div>
<script>
const DATA = __DATA__;
const COLORS = {Source: "#ffd166", Passage: "#2dd4bf", Outdated: "#55657d", Term: "#f472b6", Customer: "#6ea8fe",
  Question: "#7b8798", Correction: "#b392f0", valid: "#4ade80", stale: "#f87171", pending: "#fb923c",
  corrected: "#38bdf8"};
const RADIUS = {Source: 11, Term: 7, Passage: 6, Answer: 4.2, Correction: 4.2, Customer: 3.6, Question: 2.4};
// Edge types read in the direction of impact: what a change at one end reaches at the other.
const IMPACT = {FROM: -1, CITES: -1, BASED_ON: -1, TO_CHECK: -1, MENTIONS: -1, CORRECTS: 1, GIVEN_TO: 1, ANSWERS: 1};

const nodes = DATA.nodes, index = new Map(nodes.map((n, i) => [n.id, i]));
const edges = DATA.edges.map(e => ({s: index.get(e.from), t: index.get(e.to), type: e.type}))
  .filter(e => e.s !== undefined && e.t !== undefined);
const N = nodes.length;
const deg = new Uint16Array(N), down = nodes.map(() => []), up = nodes.map(() => []), around = nodes.map(() => []);
for (const e of edges) {
  deg[e.s]++; deg[e.t]++; around[e.s].push(e.t); around[e.t].push(e.s);
  const dir = IMPACT[e.type];
  if (dir === 1) { down[e.s].push(e.t); up[e.t].push(e.s); }
  if (dir === -1) { down[e.t].push(e.s); up[e.s].push(e.t); }
}
const told = new Map(DATA.edges.filter(e => e.type === "GIVEN_TO").map(e => [e.from, nodes[index.get(e.to)].props.name]));
const color = n => n.label === "Answer" ? COLORS[n.props.status] || COLORS.valid
  : n.label === "Passage" && !n.props.current ? COLORS.Outdated : COLORS[n.label] || "#888";
const short = (s, n = 46) => !s ? "" : s.length > n ? s.slice(0, n - 1) + "…" : s;
function name(n) {
  const p = n.props;
  return n.label === "Customer" ? p.name : n.label === "Source" ? p.title : n.label === "Term" ? p.name
    : n.label === "Passage" ? `${p.heading} (v${p.version}${p.current ? "" : ", outdated"})`
    : n.label === "Answer" ? `${told.get(n.id) || "?"}: ${short(p.text, 40)}` : short(p.text);
}
const radius = nodes.map(n => (RADIUS[n.label] || 4) * (n.label === "Passage" && !n.props.current ? .75 : 1)
  + (n.label === "Passage" || n.label === "Term" ? Math.min(6, Math.sqrt(deg[index.get(n.id)]) * .5) : 0));
const fill = nodes.map(color);

// ---- layout: a small force simulation (repulsion, springs, gravity)
const x = new Float32Array(N), y = new Float32Array(N), vx = new Float32Array(N), vy = new Float32Array(N);
const spread = Math.sqrt(N) * 14;
for (let i = 0; i < N; i++) { const a = Math.random() * 6.283, r = Math.sqrt(Math.random()) * spread;
  x[i] = Math.cos(a) * r; y[i] = Math.sin(a) * r; }
let alpha = 1, pinned = -1;
function tick() {
  const cut = 260 * 260, rep = 55 * alpha;
  for (let i = 0; i < N; i++) {
    const xi = x[i], yi = y[i];
    for (let j = i + 1; j < N; j++) {
      const dx = xi - x[j], dy = yi - y[j]; let d2 = dx * dx + dy * dy;
      if (d2 > cut) continue;
      if (d2 < 4) d2 = 4;
      const f = rep / d2;
      vx[i] += dx * f; vy[i] += dy * f; vx[j] -= dx * f; vy[j] -= dy * f;
    }
  }
  for (const e of edges) {
    const dx = x[e.t] - x[e.s], dy = y[e.t] - y[e.s], d = Math.sqrt(dx * dx + dy * dy) || 1;
    const f = (d - 26) / d * alpha * .9 / Math.min(deg[e.s], deg[e.t]);
    const bias = deg[e.s] / (deg[e.s] + deg[e.t]);
    vx[e.t] -= dx * f * bias; vy[e.t] -= dy * f * bias;
    vx[e.s] += dx * f * (1 - bias); vy[e.s] += dy * f * (1 - bias);
  }
  for (let i = 0; i < N; i++) {
    if (i === pinned) { vx[i] = vy[i] = 0; continue; }
    vx[i] = (vx[i] - x[i] * .012 * alpha) * .62; vy[i] = (vy[i] - y[i] * .012 * alpha) * .62;
    x[i] += vx[i]; y[i] += vy[i];
  }
  alpha *= .993;
}

// ---- selection: lineage of a node, upstream (rests on) and downstream (reaches)
function walk(start, next) {
  const seen = new Set([start]), queue = [start];
  while (queue.length) for (const m of next[queue.shift()]) if (!seen.has(m)) { seen.add(m); queue.push(m); }
  return seen;
}
let selected = -1, lit = null, litLabel = "";
function select(i) {
  selected = i; activeFilter = "";
  if (i < 0) { lit = null; panelHome(); syncFilters(); glide(null); return; }
  const below = walk(i, down), above = walk(i, up);
  lit = new Set([...below, ...above]);
  if (lit.size === 1) for (const m of around[i]) lit.add(m);
  panelNode(i, below, above); syncFilters(); glide(lit);
}

// ---- drawing
const canvas = document.getElementById("c"), ctx = canvas.getContext("2d");
let W = 0, H = 0, k = 1, tx = 0, ty = 0, moved = false, hover = -1;
function resize() { const r = devicePixelRatio || 1; W = innerWidth; H = innerHeight;
  canvas.width = W * r; canvas.height = H * r; ctx.setTransform(r, 0, 0, r, 0, 0); }
addEventListener("resize", resize); resize();
let goal = null;  // set of nodes the view is gliding to; null = the whole graph
function fit() {
  let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
  for (let i = 0; i < N; i++) if (!goal || goal.has(i)) { a = Math.min(a, x[i]); c = Math.max(c, x[i]); b = Math.min(b, y[i]); d = Math.max(d, y[i]); }
  if (a === Infinity) return;
  const w = W - 360, target = Math.min(w / (c - a + 90), (H - 150) / (d - b + 90), 2.5);
  k += (target - k) * .15; tx += (w / 2 - (a + c) / 2 * k - tx) * .15; ty += (H / 2 + 25 - (b + d) / 2 * k - ty) * .15;
}
function glide(set) { goal = set; moved = false; glideUntil = performance.now() + 900; }
let glideUntil = 0;
function draw() {
  ctx.clearRect(0, 0, W, H);
  ctx.save(); ctx.translate(tx, ty); ctx.scale(k, k);
  const dim = lit !== null;
  ctx.lineWidth = .6 / Math.sqrt(k);
  ctx.strokeStyle = dim ? "rgba(130,150,180,.035)" : "rgba(130,150,180,.16)";
  ctx.beginPath();
  for (const e of edges) if (!dim || !(lit.has(e.s) && lit.has(e.t))) { ctx.moveTo(x[e.s], y[e.s]); ctx.lineTo(x[e.t], y[e.t]); }
  ctx.stroke();
  if (dim) {
    ctx.lineWidth = 1.3 / Math.sqrt(k);
    for (const e of edges) if (lit.has(e.s) && lit.has(e.t)) {
      ctx.strokeStyle = e.type === "TO_CHECK" ? "rgba(251,146,60,.95)" : "rgba(170,195,235,.6)";
      ctx.setLineDash(e.type === "TO_CHECK" ? [4, 3] : []);
      ctx.beginPath(); ctx.moveTo(x[e.s], y[e.s]); ctx.lineTo(x[e.t], y[e.t]); ctx.stroke();
    }
    ctx.setLineDash([]);
  }
  for (let pass = 0; pass < 2; pass++) for (let i = 0; i < N; i++) {
    const on = !dim || lit.has(i);
    if ((pass === 1) !== (dim && on)) continue;
    ctx.globalAlpha = on ? 1 : .13;
    ctx.fillStyle = fill[i];
    ctx.beginPath(); ctx.arc(x[i], y[i], radius[i] * (dim && on ? 1.25 : 1), 0, 6.283); ctx.fill();
    if (i === selected || i === hover) { ctx.lineWidth = 2 / k; ctx.strokeStyle = "#fff"; ctx.stroke(); }
  }
  ctx.globalAlpha = 1;
  ctx.textAlign = "center"; ctx.fillStyle = "#e8eef7";
  for (let i = 0; i < N; i++) {
    const n = nodes[i], on = dim && lit.has(i);
    const always = n.label === "Source" || (n.label === "Term" && deg[i] > 3);
    const show = dim ? (on && (lit.size < 60 || n.label === "Customer" || n.label === "Passage" || n.label === "Term" || n.label === "Source" || k > 2.2)) || (always && k > .5)
      : always || (k > 2.4 && n.label !== "Question") || (k > 1.3 && n.label === "Passage");
    if (!show) continue;
    ctx.globalAlpha = dim && !on ? .3 : 1;
    ctx.font = `${n.label === "Source" ? 600 : 400} ${(n.label === "Source" ? 12 : 10) / Math.max(k, .55)}px system-ui, sans-serif`;
    ctx.fillText(short(name(n), 34), x[i], y[i] - radius[i] - 4 / k);
  }
  ctx.globalAlpha = 1; ctx.restore();
}
function frame() {
  if (alpha > .004) { tick(); tick(); }
  if (!moved && (alpha > .004 || performance.now() < glideUntil)) fit();
  draw(); requestAnimationFrame(frame);
}

// ---- interaction
const at = ev => { const px = (ev.clientX - tx) / k, py = (ev.clientY - ty) / k; let best = -1, bd = Infinity;
  for (let i = 0; i < N; i++) { const dx = x[i] - px, dy = y[i] - py, d = dx * dx + dy * dy, r = radius[i] + 5 / k;
    if (d < r * r && d < bd && (!lit || lit.has(i) || d < radius[i] * radius[i])) { bd = d; best = i; } }
  return best; };
let dragNode = -1, panning = false, last = null, downAt = null;
const tip = document.getElementById("tip");
canvas.addEventListener("pointerdown", ev => { canvas.setPointerCapture(ev.pointerId); downAt = [ev.clientX, ev.clientY];
  dragNode = at(ev); panning = dragNode < 0; last = [ev.clientX, ev.clientY]; canvas.classList.add("drag"); });
canvas.addEventListener("pointermove", ev => {
  if (dragNode >= 0) { pinned = dragNode; x[dragNode] = (ev.clientX - tx) / k; y[dragNode] = (ev.clientY - ty) / k;
    alpha = Math.max(alpha, .12); moved = true; }
  else if (panning) { tx += ev.clientX - last[0]; ty += ev.clientY - last[1]; last = [ev.clientX, ev.clientY]; moved = true; }
  else {
    hover = at(ev); canvas.classList.toggle("over", hover >= 0);
    if (hover >= 0) { const n = nodes[hover];
      tip.replaceChildren(el("div", "muted", n.label + (n.label === "Answer" ? " · " + n.props.status : "")), el("div", "", name(n)));
      tip.style.display = "block"; tip.style.left = Math.min(ev.clientX + 14, innerWidth - 340) + "px"; tip.style.top = ev.clientY + 14 + "px";
    } else tip.style.display = "none";
  }
});
canvas.addEventListener("pointerup", ev => { canvas.classList.remove("drag");
  const click = Math.hypot(ev.clientX - downAt[0], ev.clientY - downAt[1]) < 4;
  if (click) select(dragNode);
  dragNode = -1; pinned = -1; panning = false; });
canvas.addEventListener("wheel", ev => { ev.preventDefault(); moved = true;
  const f = Math.exp(-ev.deltaY * .0015), nk = Math.min(8, Math.max(.08, k * f));
  tx = ev.clientX - (ev.clientX - tx) * nk / k; ty = ev.clientY - (ev.clientY - ty) * nk / k; k = nk; }, {passive: false});

// ---- side panel
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
const panel = document.getElementById("panel");
function link(i) { const a = el("a", "", name(nodes[i])); a.title = name(nodes[i]); a.onclick = () => focus(i); return a; }
function focus(i) { select(i); }
function group(title, ids, limit = 8) {
  if (!ids.length) return [];
  const out = [el("h2", "", `${title} (${ids.length})`)];
  for (const i of ids.slice(0, limit)) out.push(link(i));
  if (ids.length > limit) out.push(el("p", "muted", `and ${ids.length - limit} more`));
  return out;
}
const of = (set, label, self) => [...set].filter(i => i !== self && nodes[i].label === label);
function tag(text, c) { const t = el("span", "tag", text); t.style.background = c; return t; }
function panelNode(i, below, above) {
  const n = nodes[i], p = n.props, kids = [];
  const head = el("p"); head.append(tag(n.label === "Answer" ? "Answer · " + p.status : n.label, fill[i]));
  kids.push(head, el("div", "title", n.label === "Passage" ? `${p.heading} (v${p.version})` : name(n)));
  if (n.label === "Passage" && !p.current) kids.push(el("p", "muted", "Outdated version, kept so that old answers stay explainable."));
  if (p.text && n.label !== "Question") kids.push(el("p", "", p.text));
  if (p.note) kids.push(el("p", "muted", "Confirmed still valid: " + p.note));
  if (p.reason) kids.push(el("p", "muted", "Reason: " + p.reason));
  const reached = of(below, "Customer", i);
  if (n.label !== "Customer" && n.label !== "Question") {
    kids.push(el("h2", "", "Reaches"), el("div", "big", String(reached.length)),
      el("p", "muted", `customer${reached.length === 1 ? "" : "s"} were told something that rests on this`));
  }
  kids.push(...group("Customers", reached), ...group("Answers", [...of(below, "Answer", i), ...of(above, "Answer", i)]),
    ...group("Corrections", [...of(below, "Correction", i), ...of(above, "Correction", i)]),
    ...group("Passages", [...of(above, "Passage", i), ...of(below, "Passage", i)]),
    ...group("Shared terms", of(above, "Term", i)), ...group("Sources", of(above, "Source", i)));
  kids.push(el("h2", "", "How"), el("p", "muted", "Lit: everything this node rests on, and everyone it reaches. The same traversals Recall runs in Cypher. Click the background to clear."));
  panel.replaceChildren(...kids); panel.scrollTop = 0;
}
function panelHome() {
  const count = l => nodes.filter(n => n.label === l).length;
  const status = s => nodes.filter(n => n.label === "Answer" && n.props.status === s).length;
  const hot = nodes.map((n, i) => i).filter(i => nodes[i].label === "Passage" && nodes[i].props.current)
    .map(i => [i, of(walk(i, down), "Customer", i).length]).sort((a, b) => b[1] - a[1]).slice(0, 6);
  const kids = [el("h2", "", "What you are looking at"),
    el("p", "", "Every answer a support agent gave, linked to the passages it cited and the customer who received it. When a passage changes, the path to the customers is already there."),
    el("h2", "", "Answers"),
    el("p", "", `${count("Answer")} answers to ${count("Customer")} customers, from ${count("Source")} documents (${count("Passage")} passage versions).`),
    el("p", "", `${status("stale")} stale · ${status("pending")} awaiting approval · ${status("corrected")} corrected · ${status("valid")} valid`),
    el("h2", "", "Load-bearing passages")];
  for (const [i, c] of hot) { const a = link(i); a.textContent = `${c} customers · ${nodes[i].props.heading}`; kids.push(a); }
  kids.push(el("h2", "", "Try"), el("p", "muted", "Click a yellow source or a pink shared term to see everyone it reaches. Click a customer to see everything they were told and why. Scroll to zoom, drag to move."));
  panel.replaceChildren(...kids);
}

// ---- filters, search, legend
const FILTERS = [["stale", "Stale", n => n.label === "Answer" && n.props.status === "stale"],
  ["pending", "Awaiting approval", n => n.label === "Answer" && n.props.status === "pending"],
  ["corrected", "Corrected", n => n.label === "Answer" && n.props.status === "corrected"],
  ["confirmed", "Confirmed by review", n => n.label === "Answer" && n.props.status === "valid" && n.props.note],
  ["across", "Flagged across documents", null]];
let activeFilter = "";
function applyFilter(key) {
  if (activeFilter === key) { select(-1); return; }
  let hits;
  if (key === "across") hits = new Set(edges.filter(e => e.type === "TO_CHECK").flatMap(e => [e.s, e.t]));
  else { const test = FILTERS.find(f => f[0] === key)[2]; hits = new Set(nodes.map((n, i) => i).filter(i => test(nodes[i]))); }
  selected = -1; lit = new Set(hits);
  for (const i of hits) if (nodes[i].label === "Answer") for (const m of around[i]) if (nodes[m].label !== "Source") lit.add(m);
  activeFilter = key; syncFilters(); glide(lit);
  panel.replaceChildren(el("h2", "", FILTERS.find(f => f[0] === key)[1]), el("div", "big", String(key === "across" ? edges.filter(e => e.type === "TO_CHECK").length : hits.size)),
    el("p", "muted", key === "across" ? "answers flagged because a passage in ANOTHER document, mentioning the same term, changed" : "answers, shown with their customer, question, passages and corrections"),
    ...group("Customers", of(lit, "Customer", -1), 14));
}
const filters = document.getElementById("filters");
for (const [key, label] of FILTERS) { const b = el("button", "", label); b.dataset.key = key;
  const dot = el("i"); dot.style.background = COLORS[key] || (key === "across" ? "#fb923c" : "#4ade80"); b.prepend(dot);
  b.onclick = () => applyFilter(key); filters.append(b, " "); }
function syncFilters() { for (const b of filters.querySelectorAll("button")) b.classList.toggle("on", b.dataset.key === activeFilter); }
document.getElementById("q").addEventListener("input", ev => {
  const q = ev.target.value.trim().toLowerCase();
  if (q.length < 2) { select(-1); return; }
  const hits = nodes.map((n, i) => i).filter(i => nodes[i].label !== "Question" && nodes[i].label !== "Answer" && name(nodes[i]).toLowerCase().includes(q));
  if (hits.length === 1) { focus(hits[0]); return; }
  selected = -1; activeFilter = ""; syncFilters(); lit = new Set(hits); glide(hits.length ? lit : null);
  panel.replaceChildren(...(group(`Matches for "${q}"`, hits, 30).length ? group(`Matches for "${q}"`, hits, 30) : [el("p", "muted", "No match.")]));
});
const legend = document.getElementById("legend");
for (const [label, c] of [["Source document", COLORS.Source], ["Customer", COLORS.Customer], ["Passage (current)", COLORS.Passage],
  ["Question", COLORS.Question], ["Passage (outdated)", COLORS.Outdated], ["Correction", COLORS.Correction],
  ["Shared term", COLORS.Term], ["Answer: valid", COLORS.valid], ["Answer: stale", COLORS.stale],
  ["Answer: awaiting approval", COLORS.pending], ["Answer: corrected", COLORS.corrected]]) {
  const s = el("span", "", label), dot = el("i"); dot.style.background = c; s.prepend(dot); legend.append(s); }
document.getElementById("stats").textContent = `${N.toLocaleString("en")} nodes · ${edges.length.toLocaleString("en")} relationships`;
panelHome(); frame();
</script>
</body>
</html>
"""
