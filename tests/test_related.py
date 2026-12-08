"""Across documents: a change in one source flags answers resting on another. No LLM.

    uv run python tests/test_related.py
"""
from pathlib import Path

from relate_hackathon import graph, viz

DATA = Path(__file__).resolve().parent.parent / "data"


def main() -> None:
    assert graph.terms("The Travel Pass costs 4 EUR. Outside the European Union, ask Nimbus Mobile.") == [
        "Travel Pass", "European Union", "Nimbus Mobile"]

    db = graph.connect(":memory:")
    for f in sorted((DATA / "sources").glob("*.md")):
        graph.upsert_source(db, f.stem, f.read_text(encoding="utf-8"))

    bill = graph.record_answer(db, "Farid Benali", "How will a Travel Pass show up on my bill?",
                               "4 EUR per day of use, on a separate line.",
                               ["billing#travel-pass-charges@v1"])
    date = graph.record_answer(db, "Bob Durand", "When am I billed?", "On the 5th.",
                               ["billing#billing-date@v1"])

    # The roaming document changes the Travel Pass price. Billing is not edited, but it
    # mentions the Travel Pass too: Farid's answer has to be checked, Bob's does not.
    revision = (DATA / "revisions" / "roaming.md").read_text(encoding="utf-8")
    preview = graph.impact(db, "roaming", revision)
    assert [(r["term"], r["customer"]) for r in preview["related"]] == [("Travel Pass", "Farid Benali")], preview
    result = graph.upsert_source(db, "roaming", revision)
    assert result["related_answers"] == [bill] and result["stale_answers"] == [bill], result
    status = {r["answer_id"]: r["status"] for r in graph.overview(db)}
    assert status == {bill: "stale", date: "valid"}, status

    farid = next(s for s in graph.stale_answers(db) if s["answer_id"] == bill)
    assert farid["changes"] == [], farid
    assert [r["term"] for r in farid["related"]] == ["Travel Pass"], farid
    assert "6 EUR" in farid["related"][0]["new_text"] and "4 EUR" in farid["related"][0]["old_text"]
    assert farid["cited"][0]["passage_id"] == "billing#travel-pass-charges@v1"
    assert {"from": f"Answer:{bill}", "type": "TO_CHECK",
            "to": "Passage:roaming#roaming-outside-the-european-union@v2"} in viz.snapshot(db)["edges"]
    assert all(n["label"] != "Term" for n in viz.snapshot(db)["nodes"])

    # The review drafts a correction based on the passage that changed; once approved
    # the flag is gone.
    draft = graph.save_correction(db, bill, "It is now 6 EUR per day.",
                                  ["roaming#roaming-outside-the-european-union@v2"],
                                  "Knowledge base inconsistency: billing still says 4 EUR.")
    graph.approve_correction(db, draft)
    assert all(e["type"] != "TO_CHECK" for e in viz.snapshot(db)["edges"])
    assert {r["answer_id"]: r["status"] for r in graph.overview(db)}[bill] == "corrected"

    db.close()
    print("ok")


if __name__ == "__main__":
    main()
