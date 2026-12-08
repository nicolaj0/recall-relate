"""Recall: a support agent that knows which of its past answers became wrong."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import graph


def main() -> None:
    parser = argparse.ArgumentParser(prog="recall", description=__doc__)
    parser.add_argument("--db", default=None, help="graph store (default: ./recall.rl)")
    commands = parser.add_subparsers(dest="command", required=True)

    load = commands.add_parser("load", help="load or revise sources from markdown files")
    load.add_argument("files", nargs="+", type=Path, help="one file per source; the file name is the source id")

    preview = commands.add_parser("impact", help="show which sent answers a revision would break, without publishing it")
    preview.add_argument("files", nargs="+", type=Path, help="revised markdown; the file name is the source id")
    preview.add_argument("--cypher", action="store_true", help="also print the graph queries that produced the result")
    commands.add_parser("hot", help="rank the passages most customers' answers rest on (risky to edit)")

    ask = commands.add_parser("ask", help="answer a customer question and record its provenance")
    ask.add_argument("--customer", required=True)
    ask.add_argument("question")

    commands.add_parser("review", help="review answers made stale by a revision: confirm them or draft corrections")
    for name, text in (("approve", "approve a draft correction: it is sent to the customer"),
                       ("reject", "reject a draft correction: the answer goes back to review")):
        commands.add_parser(name, help=text).add_argument("correction_id")
    commands.add_parser("status", help="show every answer, its status and its citations")

    snap = commands.add_parser("snapshot", help="save the current graph, to compare against later")
    snap.add_argument("file", type=Path)

    viz = commands.add_parser("viz", help="write a standalone HTML view of the graph")
    viz.add_argument("file", type=Path)
    viz.add_argument("--before", type=Path, help="snapshot taken before a revision, for a before/after toggle")
    viz.add_argument("--open", action="store_true", help="open the page in the browser")

    find = commands.add_parser("search", help="run the hybrid search alone and show which index found what")
    find.add_argument("query")

    web = commands.add_parser("serve", help="run the interactive demo in the browser")
    web.add_argument("--port", type=int, default=8000)
    web.add_argument("--mock", action="store_true",
                     help="pre-written answers and review decisions: no LLM call, no API key")

    demo = commands.add_parser("demo", help="play the whole story with pre-written answers: no API key needed")
    demo.add_argument("--reset", action="store_true", help="erase the store first if it is not empty")

    big = commands.add_parser("scale", help="fill an empty store with a large synthetic scenario (no API key)")
    big.add_argument("--customers", type=int, default=400)
    big.add_argument("--reset", action="store_true", help="erase the store first if it is not empty")
    look = commands.add_parser("explore", help="write an interactive explorer of the whole graph (HTML)")
    look.add_argument("file", type=Path, nargs="?", default=Path("explore.html"))
    look.add_argument("--open", action="store_true", help="open it in the browser")

    args = parser.parse_args()
    # These commands only read: the file is left byte-identical (see graph.connect).
    db = graph.connect(args.db, read_only=args.command in ("status", "viz", "snapshot", "search", "impact", "hot", "explore"))
    try:
        if args.command == "load":
            for file in args.files:
                result = graph.upsert_source(db, file.stem, file.read_text(encoding="utf-8"))
                print(json.dumps(result, indent=2))
        elif args.command == "impact":
            for file in args.files:
                result = graph.impact(db, file.stem, file.read_text(encoding="utf-8"))
                print(graph.format_impact(result))
                if args.cypher:
                    print("\nThe graph queries behind this ($ids = passages that would change):\n\n"
                          + "\n\n".join(result["cypher"]))
        elif args.command == "hot":
            print(graph.format_hot(graph.hot_passages(db)))
        elif args.command == "ask":
            from .agent import answer_question

            print(answer_question(db, args.customer, args.question))
        elif args.command == "review":
            from .agent import review_stale_answers

            print(review_stale_answers(db))
        elif args.command in ("approve", "reject"):
            decide = graph.approve_correction if args.command == "approve" else graph.reject_correction
            print(f"{args.command}: answer {decide(db, args.correction_id)}")
        elif args.command == "search":
            for hit in graph.search_passages(db, args.query):
                found_by = " + ".join(hit["matched"])
                print(f"{hit['score']:.4f}  {found_by:16}  {hit['source']} / {hit['heading']}")
        elif args.command == "serve":
            from .app import serve

            serve(db, args.port, mock=args.mock)
        elif args.command == "demo":
            from .demo import run

            run(db, reset=args.reset, db_path=args.db)
        elif args.command == "scale":
            from .scale import build

            if args.reset:
                graph.reset(db)
            build(db, customers=args.customers)
            print(f"explore it: uv run recall {'--db ' + args.db + ' ' if args.db else ''}explore --open")
        elif args.command == "explore":
            from .explore import render as explore

            args.file.write_text(explore(db), encoding="utf-8")
            print(f"explorer written to {args.file}")
            if args.open:
                import webbrowser

                webbrowser.open(args.file.resolve().as_uri())
        elif args.command == "snapshot":
            from .viz import snapshot

            args.file.write_text(json.dumps(snapshot(db)), encoding="utf-8")
            print(f"snapshot saved to {args.file}")
        elif args.command == "viz":
            from .viz import render, snapshot

            before = json.loads(args.before.read_text(encoding="utf-8")) if args.before else None
            args.file.write_text(render(snapshot(db), before), encoding="utf-8")
            print(f"graph written to {args.file}")
            if args.open:
                import webbrowser

                webbrowser.open(args.file.resolve().as_uri())
        elif args.command == "status":
            for row in graph.overview(db):
                print(f"[{row['status']:9}] {row['answer_id']}  {row['customer']}: {row['question']}")
                print(f"            cites {', '.join(row['cites'])}")
                if row["note"]:
                    print(f"            still valid: {row['note']}")
                for k in row["corrections"]:
                    print(f"            correction {k['id']} [{k['status']}]: {k['text']}")
    finally:
        db.close()
