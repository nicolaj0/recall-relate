"""`recall demo` end to end (no LLM call), and read-only commands leave the store untouched.

    uv run python tests/test_demo.py
"""
import contextlib
import io
import shutil
import sys
import tempfile
from pathlib import Path

import relate_hackathon
from relate_hackathon import demo, graph

DATA = Path(__file__).resolve().parent.parent / "data"


def cli(*argv: str) -> str:
    """Run the `recall` command line in this process and return what it printed."""
    printed = io.StringIO()
    old = sys.argv
    sys.argv = ["recall", *argv]
    try:
        with contextlib.redirect_stdout(printed):
            relate_hackathon.main()
    finally:
        sys.argv = old
    return printed.getvalue()


def main() -> None:
    # The scenario, on an empty store.
    db = graph.connect(":memory:")
    lines: list[str] = []
    rows = {row["customer"]: row for row in demo.run(db, db_path=":memory:", out=lines.append)}
    text = "\n".join(lines)
    assert "PRE-WRITTEN" in text and "recall serve" in text, text

    assert {name: row["status"] for name, row in rows.items()} == {
        "Alice Martin": "corrected", "Chloe Petit": "pending",
        "Emma Leroy": "valid", "Bob Durand": "valid", "Farid Benali": "corrected"}, rows
    assert [k["status"] for k in rows["Alice Martin"]["corrections"]] == ["sent"], rows
    assert [k["status"] for k in rows["Chloe Petit"]["corrections"]] == ["draft"], rows
    assert rows["Emma Leroy"]["note"] and not rows["Emma Leroy"]["corrections"], rows
    assert any(p.endswith("@v2") for p in rows["Emma Leroy"]["cites"]), rows  # follows the new version
    assert not rows["Bob Durand"]["note"] and len(rows["Bob Durand"]["cites"]) == 1, rows
    assert not graph.stale_answers(db)
    # The impact preview named the three customers before anything was published.
    preview = text[text.index("\n3. "):text.index("\n4. ")]
    assert all(name in preview for name in ("Alice Martin", "Chloe Petit", "Emma Leroy")), preview
    assert "Bob Durand" not in preview, preview

    # A non-empty store is refused, and left as it was, unless reset is asked for.
    before = graph.overview(db)
    try:
        demo.run(db, out=lambda _line: None)
        raise AssertionError("the demo erased a non-empty store")
    except SystemExit as refusal:
        assert "--reset" in str(refusal), refusal
    assert graph.overview(db) == before
    again = demo.run(db, reset=True, db_path=":memory:", out=lambda _line: None)
    assert len(again) == len(before) and {r["answer_id"] for r in again}.isdisjoint(
        r["answer_id"] for r in before), again
    db.close()

    with tempfile.TemporaryDirectory() as folder:
        # Through the command line, on a file; the file then holds the end state.
        store = str(Path(folder) / "run.rl")
        assert "6. Final status" in cli("--db", store, "demo")
        assert "[corrected] " in cli("--db", store, "status")
        try:
            cli("--db", store, "demo")
            raise AssertionError("the demo erased a non-empty store")
        except SystemExit:
            pass
        assert "6. Final status" in cli("--db", store, "demo", "--reset")

        # Read-only commands leave the sample graph byte-identical.
        sample = Path(folder) / "sample.rl"
        shutil.copy(DATA / "demo.rl", sample)
        original = sample.read_bytes()
        assert "[corrected] " in cli("--db", str(sample), "status")
        cli("--db", str(sample), "viz", str(Path(folder) / "graph.html"))
        cli("--db", str(sample), "snapshot", str(Path(folder) / "before.json"))
        assert "Notice period" in cli("--db", str(sample), "search", "notice period")
        cli("--db", str(sample), "impact", str(DATA / "revisions" / "cancellation.md"))
        assert sample.read_bytes() == original, "a read-only command modified the store"
        assert sorted(p.name for p in Path(folder).iterdir()) == [
            "before.json", "graph.html", "run.rl", "sample.rl"], list(Path(folder).iterdir())

        ro = graph.connect(str(sample), read_only=True)
        try:
            graph.reset(ro)
            raise AssertionError("a read-only connection accepted a write")
        except AssertionError:
            raise
        except Exception:
            pass
        ro.close()
        assert sample.read_bytes() == original

    print("ok")


if __name__ == "__main__":
    main()
