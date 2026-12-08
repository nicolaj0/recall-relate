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


def status_of(db) -> dict:
    return {row["answer_id"]: row["status"] for row in graph.overview(db)}


def main() -> None:
    db = graph.connect(":memory:")

    first = load(db, "sources")
    assert sum(len(r["added"]) for r in first) == 10, first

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

    # Impact preview: names who would be affected, and writes nothing.
    from relate_hackathon import viz

    def canon(snap: dict) -> tuple:
        return (sorted(map(repr, snap["nodes"])), sorted(map(repr, snap["edges"])))

    untouched = canon(viz.snapshot(db))
    previews = {
        f.stem: graph.impact(db, f.stem, f.read_text(encoding="utf-8"))
        for f in sorted((DATA / "revisions").glob("*.md"))
    }
    cancel = previews["cancellation"]
    assert cancel["customers"] == ["Alice Martin"] and cancel["answers"] == 1, cancel
    assert [c["heading"] for c in cancel["changed"]] == ["Notice period"], cancel
    assert "30 days" in cancel["changed"][0]["old_text"] and "14 days" in cancel["changed"][0]["new_text"]
    assert cancel["changed"][0]["answers"] == [
        {"answer_id": notice, "customer": "Alice Martin",
         "question": "When does my cancellation take effect?"}], cancel
    assert not cancel["removed"] and not cancel["added"], cancel  # Bob's passage is untouched
    assert previews["roaming"]["customers"] == ["Chloe Petit"], previews["roaming"]
    dropped = graph.impact(db, "cancellation", "# Cancelling your plan\n\n## Refunds\n\nNone.\n")
    assert dropped["customers"] == ["Alice Martin", "Bob Durand"] and dropped["answers"] == 2, dropped
    assert len(dropped["removed"]) == 3 and dropped["added"] == ["Refunds"], dropped
    same = graph.impact(db, "billing", (DATA / "sources" / "billing.md").read_text(encoding="utf-8"))
    assert not (same["changed"] or same["removed"] or same["added"] or same["customers"]), same
    assert canon(viz.snapshot(db)) == untouched, "impact() wrote to the graph"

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

    # Review, outcome 1: the change does not affect the answer. It is valid again,
    # says why, and now follows the new version of the passage.
    assert graph.confirm_answer(db, travel, "Pretend the price was not quoted.") == "valid"
    row = next(r for r in graph.overview(db) if r["answer_id"] == travel)
    assert row["note"] and "roaming#roaming-outside-the-european-union@v2" in row["cites"], row

    # Review, outcome 2: a draft correction, which a human rejects, then approves.
    draft = graph.save_correction(db, notice, "It is now 15 days.", ["cancellation#notice-period@v2"],
                                  "The notice period changed.")
    assert status_of(db) == {notice: "pending", fee: "valid", travel: "valid"}
    assert graph.reject_correction(db, draft) == notice
    assert status_of(db)[notice] == "stale"
    draft = graph.save_correction(db, notice, "It is now 14 days.", ["cancellation#notice-period@v2"])
    graph.approve_correction(db, draft)
    assert status_of(db)[notice] == "corrected"
    try:
        graph.approve_correction(db, draft)
        raise AssertionError("a correction was approved twice")
    except ValueError:
        pass

    from relate_hackathon import viz

    snap = viz.snapshot(db)
    assert {n["label"] for n in snap["nodes"]} == {
        "Source", "Passage", "Customer", "Question", "Answer", "Correction"}
    assert {"from": f"Answer:{notice}", "type": "CITES",
            "to": "Passage:cancellation#notice-period@v1"} in snap["edges"]
    page = viz.render(snap, before=snap)
    assert "/*DATA*/" not in page and "cancellation#notice-period@v2" in page

    # The same passage changes again: the corrected answer is stale again, the review
    # sees the correction the customer last received, and the new correction is chained.
    third = (DATA / "revisions" / "cancellation.md").read_text(encoding="utf-8").replace("14 days", "7 days")
    again = graph.upsert_source(db, "cancellation", third)
    assert again["stale_answers"] == [notice], again
    alice = next(s for s in graph.stale_answers(db) if s["answer_id"] == notice)
    assert alice["correction"] == "It is now 14 days.", alice
    assert [c["new_passage_id"] for c in alice["changes"]] == ["cancellation#notice-period@v3"], alice
    assert graph.impact(db, "cancellation", third.replace("7 days", "9 days"))["customers"] == []
    second = graph.save_correction(db, notice, "It is now 7 days.", ["cancellation#notice-period@v3"])
    assert {"from": f"Correction:{second}", "type": "SUPERSEDES",
            "to": f"Correction:{draft}"} in viz.snapshot(db)["edges"]

    assert graph.impact(db, "cancellation", third.replace("7 days", "9 days"))["customers"] == ["Alice Martin"]
    # A draft whose passage changes before approval is dropped, not sent.
    fourth = third.replace("7 days", "10 days")
    assert graph.upsert_source(db, "cancellation", fourth)["stale_answers"] == [notice]
    states = [k["status"] for k in next(r for r in graph.overview(db) if r["answer_id"] == notice)["corrections"]]
    assert states == ["rejected", "sent", "obsolete"], states
    # The confirmed answer is checked against the version it was confirmed on.
    roaming = (DATA / "revisions" / "roaming.md").read_text(encoding="utf-8").replace("6 EUR", "8 EUR")
    assert graph.upsert_source(db, "roaming", roaming)["stale_answers"] == [travel]
    japan = next(s for s in graph.stale_answers(db) if s["answer_id"] == travel)
    assert [c["old_text"].count("6 EUR") for c in japan["changes"]] == [1], japan

    db.close()
    print("ok")


if __name__ == "__main__":
    main()
