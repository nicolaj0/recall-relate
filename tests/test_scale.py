"""The large synthetic scenario and its explorer page. No LLM call."""
from relate_hackathon import explore, graph, scale


def main() -> None:
    db = graph.connect(":memory:")
    counts = scale.build(db, customers=30, out=lambda _line: None)
    assert counts["Customer"] == 30 and counts["Answer"] >= 30, counts
    assert counts["Source"] == 11 and counts["Passage"] > 44, counts  # revisions added versions
    assert counts["Correction"] > 0 and counts["Term"] > 0, counts
    statuses = {row["status"] for row in graph.overview(db)}
    assert "valid" in statuses and "corrected" in statuses, statuses
    try:
        scale.build(db, customers=5, out=lambda _line: None)
        raise AssertionError("a non-empty store must be refused")
    except ValueError:
        pass
    page = explore.render(db)
    assert '"label": "Term"' in page and "__DATA__" not in page and "embedding" not in page
    db.close()
    print("ok")


if __name__ == "__main__":
    main()
