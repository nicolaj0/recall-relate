"""Graph logic end to end, without any LLM call.

    uv run python tests/test_graph.py
"""
from pathlib import Path

from relate_hackathon import graph

DATA = Path(__file__).resolve().parent.parent / "data"


def load(db, folder: str) -> list[dict]:
    return [
        graph.upsert_source(db, f.stem, f.read_text(encoding="utf-8"))
        for f in sorted((DATA / folder).glob("*.md"))
    ]


def main() -> None:
    db = graph.connect(":memory:")

    first = load(db, "sources")
    assert sum(len(r["added"]) for r in first) == 9, first

    hits = graph.search_passages(db, "How long is the notice period to cancel?")
    assert hits and hits[0]["passage_id"] == "cancellation#notice-period@v1", hits

    # No word in common with the passage: only the vector index can find it.
    semantic = graph.search_passages(db, "Stopping my subscription")
    assert semantic[0]["passage_id"].startswith("cancellation#"), semantic
    assert all(hit["matched"] == ["vector"] for hit in semantic), semantic
    # Found by both indexes.
    assert set(hits[0]["matched"]) == {"vector", "keyword"}, hits

    notice = graph.record_answer(db, "Alice Martin", "When does my cancellation take effect?",
                                 "30 days after your request.", ["cancellation#notice-period@v1"])
    fee = graph.record_answer(db, "Bob Durand", "Is there a fee to cancel?",
                              "50 EUR on 12-month plans.", ["cancellation#early-termination-fee@v1"])
    travel = graph.record_answer(db, "Chloe Petit", "How much is data in Japan?",
                                 "4 EUR per day with a Travel Pass.",
                                 ["roaming#roaming-outside-the-european-union@v1"])

    # Reloading identical sources changes nothing, not even the source version.
    assert all(not (r["added"] or r["changed"] or r["removed"]) for r in load(db, "sources"))
    listed = {s["id"]: s for s in graph.sources(db)}
    assert all(s["version"] == 1 for s in listed.values()), listed
    assert listed["cancellation"]["markdown"].count("## ") == 3
    assert listed["cancellation"]["cited"] == [
        {"heading": "Notice period", "customers": ["Alice Martin"]},
        {"heading": "Early termination fee", "customers": ["Bob Durand"]},
    ], listed["cancellation"]["cited"]

    revised = {r["source"]: r for r in load(db, "revisions")}
    assert revised["cancellation"]["changed"] == ["cancellation#notice-period@v1"]
    assert revised["cancellation"]["stale_answers"] == [notice]
    assert revised["roaming"]["stale_answers"] == [travel]

    stale = graph.stale_answers(db)
    assert sorted(s["answer_id"] for s in stale) == sorted([notice, travel]), stale
    alice = next(s for s in stale if s["answer_id"] == notice)
    assert alice["customer"] == "Alice Martin"
    assert alice["changes"][0]["new_passage_id"] == "cancellation#notice-period@v2"
    assert "14 days" in alice["changes"][0]["new_text"]

    # Old passages are no longer searchable or citable.
    assert all(h["passage_id"].endswith("@v2") or "notice" not in h["passage_id"]
               for h in graph.search_passages(db, "notice period"))
    try:
        graph.record_answer(db, "Dan", "q", "a", ["cancellation#notice-period@v1"])
        raise AssertionError("outdated passage accepted")
    except ValueError:
        pass

    graph.save_correction(db, notice, "It is now 14 days.", ["cancellation#notice-period@v2"])
    status = {row["answer_id"]: row["status"] for row in graph.overview(db)}
    assert status == {notice: "corrected", fee: "valid", travel: "stale"}, status

    from relate_hackathon import viz

    snap = viz.snapshot(db)
    assert {n["label"] for n in snap["nodes"]} == {
        "Source", "Passage", "Customer", "Question", "Answer", "Correction"}
    assert {"from": f"Answer:{notice}", "type": "CITES",
            "to": "Passage:cancellation#notice-period@v1"} in snap["edges"]
    page = viz.render(snap, before=snap)
    assert "/*DATA*/" not in page and "cancellation#notice-period@v2" in page

    db.close()
    print("ok")


if __name__ == "__main__":
    main()
