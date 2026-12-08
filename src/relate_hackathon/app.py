"""Local demo app: ask as a customer, edit the knowledge base, review, watch the graph.

Single-threaded on purpose: the embedded Relate store has one writer.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from . import graph, viz

SEED = Path(__file__).resolve().parents[2] / "data" / "sources"


def seed(db) -> None:
    for file in sorted(SEED.glob("*.md")):
        graph.upsert_source(db, file.stem, file.read_text(encoding="utf-8"))


def serve(db, port: int = 8000) -> None:
    state = {"before": None}  # graph as it was just before the last revision

    def api_state(_body):
        return {"sources": graph.sources(db), "answers": graph.overview(db)}

    def api_ask(body):
        from .agent import answer_question

        customer, question = body["customer"].strip(), body["question"].strip()
        if not customer or not question:
            raise ValueError("customer and question are required")
        trace: dict = {}
        answer = answer_question(db, customer, question, trace=trace)
        for search in trace["searches"]:  # the page needs neither the full text nor the ids
            search["hits"] = [
                {"heading": h["heading"], "source": h["source"], "matched": h["matched"],
                 "cited": h["passage_id"] in trace["cited"]}
                for h in search["hits"]
            ]
        return {"answer": answer, "searches": trace["searches"]}

    def api_revise(body):
        before = viz.snapshot(db)
        result = graph.upsert_source(db, body["source_id"], body["markdown"])
        if result["added"] or result["changed"] or result["removed"]:
            state["before"] = before
        return result

    def api_review(_body):
        from .agent import review_stale_answers

        if not graph.stale_answers(db):
            return {"summary": "Nothing to correct: no answer already sent cites a passage that "
                               "changed. Edit a section listed under \"Cited by sent answers\"."}
        return {"summary": review_stale_answers(db)}

    def api_reset(_body):
        graph.reset(db)
        seed(db)
        state["before"] = None
        return {"ok": True}

    routes = {"/api/state": api_state, "/api/ask": api_ask, "/api/revise": api_revise,
              "/api/review": api_review, "/api/reset": api_reset}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, content_type: str, body: str) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _api(self, handler) -> None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                self._send(200, "application/json", json.dumps(handler(body)))
            except (ValueError, KeyError) as error:
                self._send(400, "application/json", json.dumps({"error": str(error)}))
            except Exception as error:  # noqa: BLE001 - shown in the page, the demo must not die
                self._send(500, "application/json",
                           json.dumps({"error": f"{type(error).__name__}: {error}"}))

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?")[0]
            if path == "/":
                self._send(200, "text/html", PAGE)
            elif path == "/graph":
                self._send(200, "text/html", viz.render(viz.snapshot(db), state["before"]))
            elif path == "/api/state":
                self._api(api_state)
            else:
                self._send(404, "text/plain", "not found")

        def do_POST(self) -> None:  # noqa: N802
            handler = routes.get(self.path)
            if handler is None:
                self._send(404, "text/plain", "not found")
            else:
                self._api(handler)

        def log_message(self, *args) -> None:  # keep the terminal quiet
            pass

    if not graph.sources(db):
        seed(db)
    server = HTTPServer(("127.0.0.1", port), Handler)
    print(f"Recall demo running on http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Recall demo</title>
<style>
  :root { --bg:#f7f7f5; --panel:#fff; --ink:#1c1d1f; --muted:#6b6f76; --line:#c9ccd1;
          --accent:#1d5fbf; --stale:#b3261e; --valid:#1f7a4d; --corrected:#1d5fbf; --field:#fff; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#17181a; --panel:#1f2023; --ink:#ececec; --muted:#9a9ea6; --line:#4a4d53;
            --accent:#8ab4f8; --stale:#ff8a80; --valid:#5fcf94; --corrected:#8ab4f8; --field:#17181a; }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--ink);
         font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
  main { display: grid; grid-template-columns: minmax(340px, 400px) 1fr; height: 100vh; }
  #side { overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 12px;
          border-right: 1px solid var(--line); }
  iframe { width: 100%; height: 100%; border: 0; background: var(--bg); }
  header { display: flex; justify-content: space-between; align-items: baseline; }
  h1 { font-size: 18px; margin: 0; }
  h2 { font-size: 12px; letter-spacing: .07em; color: var(--muted); margin: 0 0 8px; }
  section { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 12px; }
  input, textarea, select { width: 100%; font: inherit; color: var(--ink); background: var(--field);
          border: 1px solid var(--line); border-radius: 6px; padding: 7px 9px; margin-bottom: 8px; }
  textarea { resize: vertical; }
  #markdown { font: 12.5px/1.45 ui-monospace, Consolas, monospace; min-height: 210px; }
  button { font: inherit; padding: 7px 14px; border-radius: 6px; border: 1px solid var(--ink);
           background: var(--ink); color: var(--bg); cursor: pointer; }
  button.quiet { background: transparent; color: var(--muted); border-color: var(--line); padding: 3px 9px; font-size: 12px; }
  button:disabled { opacity: .5; cursor: wait; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
  .out { margin: 10px 0 0; padding: 9px 11px; border-left: 3px solid var(--accent);
         background: var(--bg); border-radius: 0 6px 6px 0; white-space: pre-wrap; }
  .out.err { border-color: var(--stale); color: var(--stale); }
  .out:empty { display: none; }
  .hint { margin: 0 0 8px; color: var(--muted); font-size: 12.5px; }
  #trace:empty { display: none; }
  #trace { margin-top: 10px; font-size: 12.5px; }
  #trace h3 { font-size: 11px; letter-spacing: .07em; color: var(--muted); margin: 0 0 6px; }
  #trace .query { margin: 8px 0 4px; color: var(--muted); }
  #trace .hit { display: flex; align-items: center; gap: 6px; padding: 2px 0; }
  #trace .hit.unused { opacity: .55; }
  #trace .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .badge { font-size: 10px; font-weight: 650; letter-spacing: .04em; padding: 1px 6px;
           border-radius: 999px; border: 1px solid var(--line); color: var(--muted); white-space: nowrap; }
  .badge.vector { border-color: var(--accent); color: var(--accent); }
  .badge.cited { border-color: var(--valid); color: var(--valid); }
  ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 9px; }
  li { border-left: 3px solid var(--line); padding-left: 9px; }
  li.valid { border-color: var(--valid); } li.stale { border-color: var(--stale); } li.corrected { border-color: var(--corrected); }
  .tag { font-size: 10.5px; font-weight: 650; letter-spacing: .06em; text-transform: uppercase; }
  .valid .tag { color: var(--valid); } .stale .tag { color: var(--stale); } .corrected .tag { color: var(--corrected); }
  .who { color: var(--muted); } .fix { margin-top: 4px; font-style: italic; }
  @media (max-width: 820px) { main { grid-template-columns: 1fr; height: auto; } iframe { height: 80vh; } }
</style>
</head>
<body>
<main>
  <div id="side">
    <header><h1>Recall</h1><button class="quiet" id="reset" title="Empty the graph and reload the original knowledge base">Reset demo</button></header>

    <section>
      <h2>1 &middot; A CUSTOMER ASKS</h2>
      <div class="chips" id="examples"></div>
      <input id="customer" placeholder="Customer name" aria-label="Customer name">
      <textarea id="question" rows="2" placeholder="Question" aria-label="Question"></textarea>
      <button id="ask">Answer</button>
      <p class="out" id="ask-out"></p>
      <div id="trace"></div>
    </section>

    <section>
      <h2>2 &middot; THE KNOWLEDGE BASE CHANGES</h2>
      <select id="source" aria-label="Source"></select>
      <p class="hint" id="cited"></p>
      <textarea id="markdown" spellcheck="false" aria-label="Source text"></textarea>
      <button id="revise">Publish revision</button>
      <p class="out" id="revise-out"></p>
    </section>

    <section>
      <h2>3 &middot; THE AGENT CORRECTS ITSELF</h2>
      <button id="review">Draft corrections for stale answers</button>
      <p class="out" id="review-out"></p>
    </section>

    <section>
      <h2>ANSWERS SENT</h2>
      <ul id="answers"></ul>
    </section>
  </div>
  <iframe id="graph" src="/graph" title="Provenance graph"></iframe>
</main>
<script>
const EXAMPLES = [
  ["Alice Martin", "If I cancel today, when does my plan stop?"],
  ["Bob Durand", "On which day of the month am I billed?"],
  ["Chloe Petit", "How much does mobile data cost in Japan?"],
  ["Dana Roy", "I'm relocating and want to stop my subscription. How long will I keep paying?"],
];
const $ = id => document.getElementById(id);
let sources = [];

async function call(path, body) {
  const res = await fetch(path, body === undefined ? {} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function show(id, text, isError) { const el = $(id); el.textContent = text; el.classList.toggle("err", !!isError); }

async function refresh(view = "after") {
  const state = await call("/api/state");
  sources = state.sources;
  const chosen = $("source").value;
  $("source").replaceChildren(...sources.map(s => new Option(`${s.title} (v${s.version})`, s.id)));
  if (sources.some(s => s.id === chosen)) $("source").value = chosen;
  fillSource();
  $("answers").replaceChildren(...state.answers.map(a => {
    const li = document.createElement("li");
    li.className = a.status;
    const add = (cls, text) => { const d = document.createElement("div"); d.className = cls; d.textContent = text; li.append(d); };
    add("tag", a.status);
    add("who", `${a.customer}: ${a.question}`);
    if (a.correction) add("fix", "Correction: " + a.correction);
    return li;
  }));
  if (!state.answers.length) $("answers").textContent = "No answer yet.";
  $("graph").src = "/graph?t=" + Date.now() + (view ? "#" + view : "");
}

function fillSource() {
  const source = sources.find(s => s.id === $("source").value);
  $("markdown").value = source ? source.markdown : "";
  $("cited").textContent = !source ? "" : source.cited.length
    ? "Cited by sent answers: " + source.cited.map(c => `${c.heading} (${c.customers.join(", ")})`).join("; ") +
      ". Editing one of these sections makes those answers stale."
    : "No sent answer cites this source yet, so editing it will not make any answer stale.";
}

async function run(button, outId, busy, work) {
  const buttons = document.querySelectorAll("button");
  buttons.forEach(b => b.disabled = true);
  show(outId, busy);
  try { await work(); } catch (error) { show(outId, error.message, true); }
  buttons.forEach(b => b.disabled = false);
}

$("examples").replaceChildren(...EXAMPLES.map(([customer, question]) => {
  const b = document.createElement("button");
  b.className = "quiet"; b.textContent = customer.split(" ")[0];
  b.onclick = () => { $("customer").value = customer; $("question").value = question; };
  return b;
}));
$("source").onchange = fillSource;

$("ask").onclick = () => run($("ask"), "ask-out", "The agent is searching the knowledge base…", async () => {
  $("trace").replaceChildren();
  const {answer, searches} = await call("/api/ask", {customer: $("customer").value, question: $("question").value});
  show("ask-out", answer);
  showTrace(searches);
  await refresh("after");
});

// What the agent searched for, which index found each passage, and what it cited.
function showTrace(searches) {
  const make = (tag, cls, text) => { const e = document.createElement(tag); e.className = cls; e.textContent = text; return e; };
  const box = $("trace");
  box.replaceChildren();
  if (!searches.length) return;
  box.append(make("h3", "", "HOW THE AGENT FOUND IT"));
  for (const search of searches) {
    box.append(make("div", "query", `Searched: “${search.query}”`));
    for (const hit of search.hits) {
      const row = make("div", "hit" + (hit.cited ? "" : " unused"), "");
      row.append(make("span", "name", hit.heading));
      row.title = `${hit.source} — ${hit.heading}`;
      if (hit.matched.includes("vector")) row.append(make("span", "badge vector", "meaning"));
      if (hit.matched.includes("keyword")) row.append(make("span", "badge", "keywords"));
      if (hit.cited) row.append(make("span", "badge cited", "cited"));
      box.append(row);
    }
  }
}

$("revise").onclick = () => run($("revise"), "revise-out", "Publishing…", async () => {
  const r = await call("/api/revise", {source_id: $("source").value, markdown: $("markdown").value});
  const touched = r.changed.length + r.removed.length + r.added.length;
  show("revise-out", touched
    ? `${r.changed.length} passage(s) changed, ${r.added.length} added, ${r.removed.length} removed. ` +
      (r.stale_answers.length
        ? `${r.stale_answers.length} answer(s) already sent cited them and are now stale.`
        : "No answer already sent cited them, so nobody needs a correction.")
    : "Nothing changed in this source.");
  await refresh("after");
});

$("review").onclick = () => run($("review"), "review-out", "The agent is reading what changed…", async () => {
  const {summary} = await call("/api/review", {});
  show("review-out", summary);
  await refresh("after");
});

$("reset").onclick = () => run($("reset"), "ask-out", "", async () => {
  await call("/api/reset", {});
  ["ask-out", "revise-out", "review-out"].forEach(id => show(id, ""));
  $("trace").replaceChildren();
  await refresh();
});

refresh();
</script>
</body>
</html>
"""
