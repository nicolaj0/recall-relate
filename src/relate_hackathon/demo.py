"""`recall demo`: the whole story end to end, with no API key.

The answers and the review decisions below are pre-written; everything else is the real
graph: the sources are loaded, the answers recorded with their citations, the revisions
published, and the stale answers found by the same traversals the agent uses.
`recall serve` (or `recall ask` / `recall review`) runs the real agent instead.
"""
from __future__ import annotations

from pathlib import Path

from . import graph

DATA = Path(__file__).resolve().parents[2] / "data"

# (customer, question, pre-written answer, keys of the passages it cites)
ANSWERS = [
    ("Alice Martin", "If I cancel today, when does my plan stop?",
     "Your cancellation takes effect 30 days after we receive your request. You are billed "
     "as usual during these 30 days.",
     ["cancellation#notice-period"]),
    ("Chloe Petit", "How much does mobile data cost in Japan?",
     "Japan is outside the European Union, so you need a Travel Pass: 4 EUR per day of use, "
     "with 1 GB of data per day.",
     ["roaming#roaming-outside-the-european-union"]),
    ("Emma Leroy", "Can I use my mobile data in Spain?",
     "Yes. Spain is in the European Union: your data works there at no extra cost, up to "
     "15 GB per month, then 2 EUR per GB.",
     ["roaming#roaming-in-the-european-union"]),
    ("Bob Durand", "On which day of the month am I billed?",
     "Your plan is billed on the 5th of each month, for the month to come.",
     ["billing#billing-date"]),
    ("Farid Benali", "How will a Travel Pass show up on my bill?",
     "Each day you use a Travel Pass adds 4 EUR to your next monthly bill, on a separate line "
     "of the invoice.",
     ["billing#travel-pass-charges"]),
]

# Pre-written review decisions, by customer: ("confirm", reason) or
# ("correct", correction text, reason, approve it?).
REVIEW = {
    "Emma Leroy": ("confirm",
                   "The passage only gained three countries (Norway, Iceland, Liechtenstein). "
                   "What Emma was told about Spain is unchanged."),
    "Alice Martin": ("correct",
                     "An update to what we told you: the notice period is now 14 days, not 30. "
                     "Your cancellation takes effect 14 days after we receive your request.",
                     "The notice period went from 30 to 14 days.", True),
    "Chloe Petit": ("correct",
                    "An update to what we told you: the Travel Pass now costs 6 EUR per day of "
                    "use (not 4) and includes 2 GB of data per day (not 1).",
                    "The Travel Pass price and allowance changed.", False),
    "Farid Benali": ("correct",
                     "An update to what we told you: a Travel Pass now costs 6 EUR per day of "
                     "use, so each day adds 6 EUR to your bill, not 4.",
                     "Knowledge base inconsistency: \"Billing and refunds / Travel Pass charges\" "
                     "still says 4 EUR while the roaming document now says 6 EUR.", True),
}


def _current_ids(db, keys: list[str]) -> list[str]:
    """Current passage id of each key ('source#heading-slug'), whatever its version."""
    ids = []
    for key in keys:
        rows = graph._rows(db, "MATCH (p:Passage {key: $key, current: true}) RETURN p.id AS id",
                           {"key": key})
        if not rows:
            raise ValueError(f"the demo needs the passage {key!r}, missing from data/sources")
        ids.append(rows[0]["id"])
    return ids


def _print_status(db, out) -> None:
    for row in graph.overview(db):
        out(f"  [{row['status']:9}] {row['customer']}: {row['question']}")
        out(f"              cites {', '.join(row['cites'])}")
        if row["note"]:
            out(f"              still valid: {row['note']}")
        for k in row["corrections"]:
            out(f"              correction {k['id']} [{k['status']}]: {k['text']}")


def run(db, reset: bool = False, db_path: str | None = None, out=print) -> list[dict]:
    """Play the scenario on `db` and return the final overview.

    Refuses a non-empty store unless `reset` is true: the store may hold someone's data.
    """
    nodes = graph._rows(db, "MATCH (n) RETURN count(n) AS n")[0]["n"]
    if nodes and not reset:
        raise SystemExit(
            f"recall demo: the store already holds {nodes} nodes and the demo starts from an "
            "empty graph.\nRun it on another file (recall --db demo-run.rl demo), or add "
            "--reset to erase this store first.")
    if nodes:
        graph.reset(db)

    path = db_path or graph.DEFAULT_DB
    db_option = "" if db_path is None else f"--db {db_path} "

    out("Recall demo - Nimbus Mobile (fictional operator)")
    out("In this mode the answers and the review decisions are PRE-WRITTEN: no LLM call, no")
    out("API key. The graph work is real. `recall serve` runs the real agent (Anthropic key).")

    out("\n1. Load the knowledge base")
    for file in sorted((DATA / "sources").glob("*.md")):
        result = graph.upsert_source(db, file.stem, file.read_text(encoding="utf-8"))
        out(f"  {file.name}: {len(result['added'])} passages")

    out("\n2. Customers ask; each answer is stored with the passages it cites")
    for customer, question, answer, keys in ANSWERS:
        ids = _current_ids(db, keys)
        answer_id = graph.record_answer(db, customer, question, answer, ids)
        out(f"  {customer}: {question}")
        out(f"    -> {answer}")
        out(f"    [{answer_id}] cites {', '.join(ids)}")

    revisions = sorted((DATA / "revisions").glob("*.md"))
    out("\n3. Two sources are about to be revised. Impact preview (read-only traversal):")
    for file in revisions:
        preview = graph.format_impact(graph.impact(db, file.stem, file.read_text(encoding="utf-8")))
        out("\n".join("  " + line for line in preview.splitlines()))

    out("\n4. Publish the revisions")
    for file in revisions:
        result = graph.upsert_source(db, file.stem, file.read_text(encoding="utf-8"))
        out(f"  {file.name}: {len(result['changed'])} passage(s) changed, "
            f"{len(result['stale_answers'])} answer(s) became stale")
    stale = graph.stale_answers(db)
    for row in stale:
        if row["changes"]:
            headings = ", ".join(c["heading"] for c in row["changes"])
            out(f"  stale: {row['customer']} [{row['answer_id']}] - changed underneath: {headings}")
        for r in row["related"]:
            out(f"  stale: {row['customer']} [{row['answer_id']}] - cites an UNCHANGED passage, but "
                f"\"{r['heading']}\" in another document changed and both mention \"{r['term']}\"")
    out("  Every other answer rests on passages that are not affected, and stays valid.")

    out("\n5. Review of the stale answers (pre-written decisions)")
    draft_left = None
    for row in stale:
        decision = REVIEW.get(row["customer"])
        if decision is None:
            out(f"  {row['customer']}: no pre-written decision, left stale")
        elif decision[0] == "confirm":
            graph.confirm_answer(db, row["answer_id"], decision[1])
            out(f"  {row['customer']}: CONFIRMED, not contacted. {decision[1]}")
        else:
            _, text, reason, approve = decision
            new_ids = [c["new_passage_id"] for c in row["changes"] + row["related"] if c["new_passage_id"]]
            correction_id = graph.save_correction(db, row["answer_id"], text, new_ids, reason)
            out(f"  {row['customer']}: CORRECTION drafted [{correction_id}]. {reason}")
            out(f"    -> {text}")
            if approve:
                graph.approve_correction(db, correction_id)
                out("    approved by a human: sent to the customer")
            else:
                draft_left = correction_id
                out("    left as a draft, waiting for a human")

    out("\n6. Final status")
    _print_status(db, out)

    out("\nLook at the graph:")
    if path == ":memory:":
        out("  (in-memory store: run the demo on a file to explore it afterwards)")
    else:
        if draft_left:
            out(f"  uv run recall {db_option}approve {draft_left}    # or: reject")
        out(f"  uv run recall {db_option}status")
        out(f"  uv run recall {db_option}viz graph.html --open")
        out(f"  relate query --database {path} "
            "\"MATCH (a:Answer)-[:CITES]->(p) RETURN a.status, p.id\"")
    out("Real agent, in the browser (needs ANTHROPIC_API_KEY): uv run recall serve")
    return graph.overview(db)
