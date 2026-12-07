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

    ask = commands.add_parser("ask", help="answer a customer question and record its provenance")
    ask.add_argument("--customer", required=True)
    ask.add_argument("question")

    commands.add_parser("review", help="draft corrections for answers made stale by a revision")
    commands.add_parser("status", help="show every answer, its status and its citations")

    args = parser.parse_args()
    db = graph.connect(args.db)
    try:
        if args.command == "load":
            for file in args.files:
                result = graph.upsert_source(db, file.stem, file.read_text(encoding="utf-8"))
                print(json.dumps(result, indent=2))
        elif args.command == "ask":
            from .agent import answer_question

            print(answer_question(db, args.customer, args.question))
        elif args.command == "review":
            from .agent import review_stale_answers

            print(review_stale_answers(db))
        elif args.command == "status":
            for row in graph.overview(db):
                print(f"[{row['status']:9}] {row['answer_id']}  {row['customer']}: {row['question']}")
                print(f"            cites {', '.join(row['cites'])}")
                if row["correction"]:
                    print(f"            correction: {row['correction']}")
    finally:
        db.close()
