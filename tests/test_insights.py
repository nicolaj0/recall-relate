"""Visible Cypher of the impact preview and load-bearing passages, without any LLM call.

    uv run python tests/test_insights.py
"""
from pathlib import Path

from relate_hackathon import graph

DATA = Path(__file__).resolve().parent.parent / "data"

NOTICE = "cancellation#notice-period@v1"
FEE = "cancellation#early-termination-fee@v1"


def main() -> None:
    db = graph.connect(":memory:")
    for f in sorted((DATA / "sources").glob("*.md")):
        graph.upsert_source(db, f.stem, f.read_text(encoding="utf-8"))

    assert graph.hot_passages(db) == [], graph.hot_passages(db)
    assert graph.format_hot([]) == "No sent answer rests on any passage yet."

    alice = graph.record_answer(db, "Alice Martin", "When does my cancellation take effect?",
                                "30 days after your request.", [NOTICE])
    graph.record_answer(db, "Bob Durand", "How long is the notice?", "30 days.", [NOTICE])
    graph.record_answer(db, "Bob Durand", "Notice period again?", "Still 30 days.", [NOTICE])
    graph.record_answer(db, "Chloe Petit", "Is there a fee to cancel?",
                        "50 EUR on 12-month plans.", [FEE])

    # Two customers rest on the notice period, one on the fee.
    hot = graph.hot_passages(db)
    assert [h["passage_id"] for h in hot] == [NOTICE, FEE], hot
    assert hot[0]["customers"] == ["Alice Martin", "Bob Durand"] and hot[0]["answers"] == 3, hot
    assert hot[1]["customers"] == ["Chloe Petit"] and hot[1]["answers"] == 1, hot
    assert hot[0]["heading"] == "Notice period" and hot[0]["source"], hot
    assert [h["passage_id"] for h in graph.hot_passages(db, limit=1)] == [NOTICE]
    assert "Alice Martin, Bob Durand" in graph.format_hot(hot).splitlines()[0]

    # The preview returns the Cypher it really ran, and still names who is affected.
    revision = (DATA / "revisions" / "cancellation.md").read_text(encoding="utf-8")
    preview = graph.impact(db, "cancellation", revision)
    assert preview["cypher"] and all("MATCH" in q for q in preview["cypher"]), preview
    assert preview["cypher"] == [graph.IMPACT_CITING, graph.IMPACT_CORRECTING, graph.IMPACT_RELATED]
    assert preview["customers"] == ["Alice Martin", "Bob Durand"] and preview["answers"] == 3, preview

    # After the revision nobody rests on the notice period any more...
    graph.upsert_source(db, "cancellation", revision)
    assert [h["passage_id"] for h in graph.hot_passages(db)] == [FEE]
    # ...until a correction based on its new version is drafted, then approved.
    new = "cancellation#notice-period@v2"
    draft = graph.save_correction(db, alice, "It is now 14 days.", [new])
    drafted = next(h for h in graph.hot_passages(db) if h["passage_id"] == new)
    assert drafted["customers"] == ["Alice Martin"] and drafted["answers"] == 1, drafted
    graph.approve_correction(db, draft)
    approved = next(h for h in graph.hot_passages(db) if h["passage_id"] == new)
    assert approved["customers"] == ["Alice Martin"] and approved["answers"] == 1, approved
    # A correction relying on a passage is seen by the preview too.
    again = graph.impact(db, "cancellation", revision.replace("14 days", "7 days"))
    assert again["customers"] == ["Alice Martin"], again

    db.close()
    print("ok")


if __name__ == "__main__":
    main()
