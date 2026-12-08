"""Provenance graph on Relate: every answer stays linked to the passages it cited.

Model
-----
(:Source {id, title, version})
(:Passage {id, key, heading, text, version, current})-[:FROM]->(:Source)
(:Passage)-[:SUPERSEDED_BY]->(:Passage)            old version -> next version
(:Customer {id, name})-[:ASKED]->(:Question {id, text, asked_at})
(:Answer {id, text, status, note, created_at})-[:ANSWERS]->(:Question)
(:Answer)-[:GIVEN_TO]->(:Customer)
(:Answer)-[:CITES]->(:Passage)
(:Correction {id, text, reason, status, created_at})-[:CORRECTS]->(:Answer)
(:Correction)-[:BASED_ON]->(:Passage)
(:Correction)-[:SUPERSEDES]->(:Correction)         second correction -> the one before
(:Passage)-[:MENTIONS]->(:Term {id, name})         named things shared across documents
(:Answer)-[:TO_CHECK {term}]->(:Passage)           a passage in another document changed

Answer.status: valid -> stale (a passage it rests on changed), then after review either
back to valid (the change does not affect it; `note` says why) or pending (a draft
correction waits for a human) -> corrected (approved and sent) or stale again (rejected).
An answer also becomes stale when a passage of ANOTHER source changes and shares a term
with a passage the answer cites (TO_CHECK): the two documents may now contradict each other.
A corrected answer becomes stale again when the passage its correction relies on changes.
Correction.status: draft -> sent | rejected | obsolete (its passage changed before approval).
"""
from __future__ import annotations

import os
import re
from uuid import uuid4

import relate

DEFAULT_DB = os.environ.get("RECALL_DB", "./recall.rl")

SCHEMA = [
    "CREATE CONSTRAINT source_id IF NOT EXISTS FOR (s:Source) REQUIRE s.id IS UNIQUE",
    "CREATE CONSTRAINT passage_id IF NOT EXISTS FOR (p:Passage) REQUIRE p.id IS UNIQUE",
    "CREATE CONSTRAINT answer_id IF NOT EXISTS FOR (a:Answer) REQUIRE a.id IS UNIQUE",
    "CREATE CONSTRAINT customer_id IF NOT EXISTS FOR (c:Customer) REQUIRE c.id IS UNIQUE",
    "CREATE CONSTRAINT term_id IF NOT EXISTS FOR (t:Term) REQUIRE t.id IS UNIQUE",
    "CREATE FULLTEXT INDEX passage_ft IF NOT EXISTS FOR (p:Passage) ON EACH [p.heading, p.text]",
    "CREATE VECTOR INDEX passage_vec IF NOT EXISTS FOR (p:Passage) ON (p.embedding) "
    "OPTIONS {indexConfig: {`vector.dimensions`: 384, `vector.similarity_function`: 'cosine'}}",
]

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"  # 384 dimensions, runs locally, no API key
_model = None


def _embedder():
    global _model
    if _model is None:
        from fastembed import TextEmbedding

        _model = TextEmbedding(EMBEDDING_MODEL)
    return _model


def embed_passage(heading: str, text: str) -> list[float]:
    return [float(x) for x in next(iter(_embedder().passage_embed([f"{heading}. {text}"])))]


def embed_query(query: str) -> list[float]:
    return [float(x) for x in next(iter(_embedder().query_embed([query])))]


def connect(path: str | None = None, read_only: bool = False):
    """Open the store. With read_only, an existing file is opened without any write.

    A writable open rewrites pages of the .rl file even when no statement is run
    (relate-db 1.5.0), which would modify the tracked sample graph data/demo.rl.
    """
    path = path or DEFAULT_DB
    if read_only and os.path.isfile(path):
        return relate.connect(path, read_only=True)  # schema and embeddings already there
    db = relate.connect(path)
    for statement in SCHEMA:
        db.execute(statement)
    # Graphs created before vector search existed: embed their passages once.
    for row in _rows(db, "MATCH (p:Passage) WHERE p.embedding IS NULL "
                         "RETURN p.id AS id, p.heading AS heading, p.text AS text"):
        db.execute("MATCH (p:Passage {id: $id}) SET p.embedding = $e",
                   {"id": row["id"], "e": embed_passage(row["heading"], row["text"])})
    return db


def _rows(db, query: str, params: dict | None = None) -> list[dict]:
    return [row.data() for row in db.execute(query, params or {})]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


_TERM = re.compile(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b")
_LEADING = {"The", "A", "An", "Your", "Our", "If", "Without", "Outside", "Each", "Every"}


def terms(text: str) -> list[str]:
    """Named things a passage talks about: capitalised multi-word names such as
    "Travel Pass". Deliberately simple and deterministic, no LLM: two passages that
    mention the same name are about the same thing, whatever document they are in."""
    found = []
    for match in _TERM.findall(" ".join(text.split())):
        words = match.split()
        while words and words[0] in _LEADING:
            words = words[1:]
        name = " ".join(words)
        if len(words) > 1 and name not in found:
            found.append(name)
    return found


def parse_markdown(markdown: str) -> tuple[str, list[tuple[str, str]]]:
    """Split a source into (title, [(heading, text)]): '# ' is the title, each '## ' a passage."""
    title = ""
    sections: list[tuple[str, list[str]]] = []
    for line in markdown.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif line.startswith("# ") and not title:
            title = line[2:].strip()
        elif sections:
            sections[-1][1].append(line)
    parsed = [(h, " ".join(" ".join(body).split())) for h, body in sections]
    return title, [(h, t) for h, t in parsed if t]


def upsert_source(db, source_id: str, markdown: str) -> dict:
    """Create a source, or publish a new revision of it.

    Only passages whose text really changed get a new version; the old version is
    kept, linked with SUPERSEDED_BY, and every valid answer citing it becomes stale.
    """
    title, sections = parse_markdown(markdown)
    if not sections:
        raise ValueError(f"source {source_id!r} has no '## ' section")

    current = {
        row["key"]: row
        for row in _rows(
            db,
            "MATCH (p:Passage {current: true})-[:FROM]->(:Source {id: $id}) "
            "RETURN p.key AS key, p.id AS id, p.text AS text",
            {"id": source_id},
        )
    }
    added, changed, removed = [], [], []
    created: list[str] = []  # ids of the passages written by this revision
    existed = bool(current)

    db.autocommit = False  # one transaction for the whole revision
    try:
        db.execute(
            "MERGE (s:Source {id: $id}) "
            "SET s.title = $title, s.version = coalesce(s.version, 0) + 1, "
            "s.updated_at = toString(datetime())",
            {"id": source_id, "title": title or source_id},
        )
        for position, (heading, text) in enumerate(sections):
            key = f"{source_id}#{slug(heading)}"
            old = current.pop(key, None)
            if old is not None and old["text"] == text:
                db.execute("MATCH (p:Passage {id: $id}) SET p.position = $pos",
                           {"id": old["id"], "pos": position})
                continue
            version = 1 + _rows(
                db, "MATCH (p:Passage {key: $key}) RETURN count(p) AS n", {"key": key}
            )[0]["n"]
            new_id = f"{key}@v{version}"
            db.execute(
                "MATCH (s:Source {id: $sid}) "
                "CREATE (p:Passage {id: $id, key: $key, heading: $heading, text: $text, "
                "version: $version, position: $pos, current: true, embedding: $e})-[:FROM]->(s)",
                {"sid": source_id, "id": new_id, "key": key, "heading": heading,
                 "text": text, "version": version, "pos": position,
                 "e": embed_passage(heading, text)},
            )
            for name in terms(text):
                db.execute(
                    "MATCH (p:Passage {id: $id}) MERGE (t:Term {id: $tid}) SET t.name = $name "
                    "CREATE (p)-[:MENTIONS]->(t)",
                    {"id": new_id, "tid": slug(name), "name": name},
                )
            created.append(new_id)
            if old is None:
                added.append(new_id)
            else:
                db.execute(
                    "MATCH (o:Passage {id: $old}), (n:Passage {id: $new}) "
                    "SET o.current = false CREATE (o)-[:SUPERSEDED_BY]->(n)",
                    {"old": old["id"], "new": new_id},
                )
                changed.append(old["id"])
        for old in current.values():  # section deleted from the source
            db.execute("MATCH (p:Passage {id: $id}) SET p.current = false", {"id": old["id"]})
            removed.append(old["id"])

        stale = _rows(
            db,
            "MATCH (a:Answer {status: 'valid'})-[:CITES]->(p:Passage) WHERE p.id IN $ids "
            "WITH DISTINCT a SET a.status = 'stale' RETURN a.id AS id",
            {"ids": changed + removed},
        )
        # A correction resting on a changed passage: a draft is dropped, a sent one
        # makes its answer stale again, so the customer gets a second correction.
        stale += _rows(
            db,
            "MATCH (k:Correction {status: 'draft'})-[:BASED_ON]->(p:Passage) WHERE p.id IN $ids "
            "MATCH (k)-[:CORRECTS]->(a:Answer) "
            "WITH DISTINCT k, a SET k.status = 'obsolete', a.status = 'stale' RETURN a.id AS id",
            {"ids": changed + removed},
        )
        stale += _rows(
            db,
            "MATCH (k:Correction {status: 'sent'})-[:BASED_ON]->(p:Passage) WHERE p.id IN $ids "
            "MATCH (k)-[:CORRECTS]->(a:Answer {status: 'corrected'}) "
            "WITH DISTINCT a SET a.status = 'stale' RETURN a.id AS id",
            {"ids": changed + removed},
        )
        # Across documents: a passage of another source shares a term with a passage this
        # revision rewrote. Answers resting on that other passage may now be contradicted.
        related = _rows(
            db,
            "MATCH (n:Passage)-[:MENTIONS]->(t:Term)<-[:MENTIONS]-(o:Passage {current: true})"
            "-[:FROM]->(s:Source) WHERE n.id IN $ids AND s.id <> $source "
            "MATCH (a:Answer {status: 'valid'})-[:CITES]->(o) "
            "WITH DISTINCT a, n, t CREATE (a)-[:TO_CHECK {term: t.name}]->(n) RETURN a.id AS id",
            {"ids": [i for i in created if i not in added], "source": source_id},
        ) if existed else []
        if related:
            db.execute("MATCH (a:Answer) WHERE a.id IN $ids SET a.status = 'stale'",
                       {"ids": [row["id"] for row in related]})
        if existed and not (added or changed or removed):
            db.rollback()  # identical text: keep the source at its current version
        else:
            db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.autocommit = True

    return {
        "source": source_id,
        "added": added,
        "changed": changed,
        "removed": removed,
        "stale_answers": list(dict.fromkeys(row["id"] for row in stale + related)),
        "related_answers": list(dict.fromkeys(row["id"] for row in related)),
    }


def impact(db, source_id: str, markdown: str) -> dict:
    """What publishing this revision would break, without writing anything.

    Same change detection as upsert_source (same heading -> same key, text differs),
    then one traversal from the passages that would change or disappear to the valid
    answers citing them and the customers who received those answers.
    """
    _title, sections = parse_markdown(markdown)
    if not sections:
        raise ValueError(f"source {source_id!r} has no '## ' section")

    current = {
        row["key"]: row
        for row in _rows(
            db,
            "MATCH (p:Passage {current: true})-[:FROM]->(:Source {id: $id}) "
            "RETURN p.key AS key, p.id AS id, p.heading AS heading, p.text AS text, "
            "p.position AS position ORDER BY position",
            {"id": source_id},
        )
    }
    added, changed, removed = [], [], []
    for heading, text in sections:
        old = current.pop(f"{source_id}#{slug(heading)}", None)
        if old is None:
            added.append(heading)
        elif old["text"] != text:
            changed.append({"passage_id": old["id"], "heading": old["heading"],
                            "old_text": old["text"], "new_text": text, "answers": []})
    for old in current.values():  # section deleted from the source
        removed.append({"passage_id": old["id"], "heading": old["heading"],
                        "old_text": old["text"], "answers": []})

    by_passage = {entry["passage_id"]: entry for entry in changed + removed}
    customers: list[str] = []
    answer_ids: set[str] = set()
    params = {"ids": list(by_passage)}
    for row in _rows(  # answers citing the passage, then corrections relying on it
        db,
        IMPACT_CITING, params,
    ) + _rows(
        db,
        IMPACT_CORRECTING, params,
    ):
        by_passage[row["passage_id"]]["answers"].append(
            {"answer_id": row["answer_id"], "customer": row["customer"], "question": row["question"]})
        answer_ids.add(row["answer_id"])
        if row["customer"] not in customers:
            customers.append(row["customer"])

    # Across documents: answers citing a passage of another source that mentions the
    # same named thing as a passage this revision rewrites.
    names = {slug(name) for entry in changed
             for name in terms(entry["old_text"]) + terms(entry["new_text"])}
    related = [row for row in _rows(db, IMPACT_RELATED, {"terms": sorted(names), "source": source_id})
               if row["answer_id"] not in answer_ids]  # already counted as directly affected

    return {
        "source": source_id,
        "changed": changed,
        "removed": removed,
        "added": added,
        "customers": customers,
        "answers": len(answer_ids),
        "related": related,
        "cypher": [IMPACT_CITING, IMPACT_CORRECTING, IMPACT_RELATED],
    }


IMPACT_RELATED = """MATCH (t:Term)<-[:MENTIONS]-(o:Passage {current: true})
      -[:FROM]->(s:Source)
WHERE t.id IN $terms AND s.id <> $source
MATCH (c:Customer)<-[:GIVEN_TO]-(a:Answer {status: 'valid'})
      -[:CITES]->(o)
MATCH (a)-[:ANSWERS]->(q:Question)
RETURN t.name AS term, s.title AS source, o.heading AS heading,
       a.id AS answer_id, c.name AS customer, q.text AS question
ORDER BY term, answer_id"""


def format_impact(result: dict) -> str:
    """Plain-text rendering of impact(), for the command line."""
    if not (result["changed"] or result["removed"] or result["added"]):
        return f"{result['source']}: nothing would change in this source."
    lines = []
    n = len(result["customers"])
    if n:
        lines.append(f"{result['source']}: {n} customer{'s' if n > 1 else ''} would hold an outdated "
                     f"answer ({result['answers']} answer{'s' if result['answers'] > 1 else ''}).")
    else:
        lines.append(f"{result['source']}: no sent answer cites what you changed.")
    for verb, entries in (("changed", result["changed"]), ("removed", result["removed"])):
        for entry in entries:
            lines.append(f"  {verb}: {entry['heading']}")
            for answer in entry["answers"]:
                lines.append(f"    {answer['customer']}: {answer['question']}  [{answer['answer_id']}]")
            if not entry["answers"]:
                lines.append("    (no sent answer cites it)")
    for heading in result["added"]:
        lines.append(f"  added: {heading}")
    for row in result.get("related", []):
        lines.append(f"  to check, another document also mentions '{row['term']}' "
                     f"({row['source']} / {row['heading']}):")
        lines.append(f"    {row['customer']}: {row['question']}  [{row['answer_id']}]")
    return "\n".join(lines)


def sources(db) -> list[dict]:
    """Every source with its current text, rebuilt as markdown from its current passages."""
    rows = _rows(
        db,
        "MATCH (s:Source) OPTIONAL MATCH (p:Passage {current: true})-[:FROM]->(s) "
        "WITH s, p ORDER BY p.position "
        "RETURN s.id AS id, s.title AS title, s.version AS version, "
        "collect({heading: p.heading, text: p.text}) AS passages ORDER BY id",
    )
    cited = _rows(
        db,
        "MATCH (c:Customer)<-[:GIVEN_TO]-(:Answer {status: 'valid'})-[:CITES]->"
        "(p:Passage {current: true})-[:FROM]->(s:Source) "
        "WITH s, p, collect(DISTINCT c.name) AS customers ORDER BY p.position "
        "RETURN s.id AS id, collect({heading: p.heading, customers: customers}) AS cited",
    )
    cited_by_source = {row["id"]: row["cited"] for row in cited}
    for row in _rows(  # customers whose last correction relies on a current passage
        db,
        "MATCH (c:Customer)<-[:GIVEN_TO]-(a:Answer)<-[:CORRECTS]-(k:Correction)-[:BASED_ON]->"
        "(p:Passage {current: true})-[:FROM]->(s:Source) "
        "WHERE k.status IN ['draft', 'sent'] AND a.status IN ['pending', 'corrected'] "
        "RETURN DISTINCT s.id AS id, p.heading AS heading, c.name AS customer",
    ):
        entries = cited_by_source.setdefault(row["id"], [])
        entry = next((e for e in entries if e["heading"] == row["heading"]), None)
        if entry is None:
            entries.append({"heading": row["heading"], "customers": [row["customer"]]})
        elif row["customer"] not in entry["customers"]:
            entry["customers"].append(row["customer"])
    for row in rows:
        body = "".join(f"\n## {p['heading']}\n\n{p['text']}\n" for p in row.pop("passages") if p["heading"])
        row["markdown"] = f"# {row['title']}\n{body}"
        row["cited"] = cited_by_source.get(row["id"], [])
    return rows


def reset(db) -> None:
    """Empty the graph (demo rehearsals)."""
    db.execute("MATCH (n) DETACH DELETE n")


def search_passages(db, query: str, limit: int = 5) -> list[dict]:
    """Hybrid search over the current passages: vector index + full-text index.

    The two rankings are merged with reciprocal rank fusion, so a passage found by
    meaning and by keywords comes first. `matched` tells which index found it.
    """
    if not query.strip():
        return []
    pool = limit * 4  # the indexes also hold outdated versions, filtered out below
    rankings = {
        "vector": _rows(
            db,
            "CALL db.index.vector.queryNodes('passage_vec', $k, $q) YIELD node, score "
            "WITH node, score WHERE node.current "
            "RETURN node.id AS id ORDER BY score DESC LIMIT $limit",
            {"k": pool, "q": embed_query(query), "limit": limit},
        )
    }
    words = [w for w in re.findall(r"[A-Za-z0-9]+", query) if len(w) > 2]
    if words:
        rankings["keyword"] = _rows(
            db,
            "CALL db.index.fulltext.queryNodes('passage_ft', $q) YIELD node, score "
            "WITH node, score WHERE node.current "
            "RETURN node.id AS id ORDER BY score DESC LIMIT $limit",
            {"q": " ".join(words), "limit": limit},
        )

    fused: dict[str, dict] = {}
    for name, rows in rankings.items():
        for rank, row in enumerate(rows):
            hit = fused.setdefault(row["id"], {"score": 0.0, "matched": []})
            hit["score"] += 1 / (60 + rank)
            hit["matched"].append(name)
    best = sorted(fused, key=lambda i: fused[i]["score"], reverse=True)[:limit]

    details = {
        row["passage_id"]: row
        for row in _rows(
            db,
            "MATCH (p:Passage)-[:FROM]->(s:Source) WHERE p.id IN $ids "
            "RETURN p.id AS passage_id, s.title AS source, p.heading AS heading, p.text AS text",
            {"ids": best},
        )
    }
    return [
        {**details[i], "score": round(fused[i]["score"], 4), "matched": fused[i]["matched"]}
        for i in best
    ]


def _require_current(db, passage_ids: list[str]) -> list[str]:
    ids = list(dict.fromkeys(passage_ids))
    if not ids:
        raise ValueError("at least one passage_id is required")
    found = {
        row["id"]
        for row in _rows(
            db, "MATCH (p:Passage) WHERE p.id IN $ids AND p.current RETURN p.id AS id", {"ids": ids}
        )
    }
    missing = [i for i in ids if i not in found]
    if missing:
        raise ValueError(f"unknown or outdated passage ids: {missing}")
    return ids


def record_answer(db, customer: str, question: str, answer: str, passage_ids: list[str]) -> str:
    """Store an answer with its provenance. Returns the answer id."""
    ids = _require_current(db, passage_ids)
    answer_id = "ans-" + uuid4().hex[:8]
    db.execute(
        "MERGE (c:Customer {id: $cid}) SET c.name = $name "
        "CREATE (q:Question {id: $qid, text: $question, asked_at: toString(datetime())}) "
        "CREATE (a:Answer {id: $aid, text: $answer, status: 'valid', "
        "created_at: toString(datetime())}) "
        "CREATE (c)-[:ASKED]->(q) CREATE (a)-[:ANSWERS]->(q) CREATE (a)-[:GIVEN_TO]->(c) "
        "WITH a MATCH (p:Passage) WHERE p.id IN $ids CREATE (a)-[:CITES]->(p)",
        {"cid": slug(customer), "name": customer, "qid": "q-" + uuid4().hex[:8],
         "question": question, "aid": answer_id, "answer": answer, "ids": ids},
    )
    return answer_id


def stale_answers(db) -> list[dict]:
    """Answers to review: what the customer was last told, and what changed underneath.

    What a customer currently believes is the last correction they received, or the
    original answer if none was sent. `changes` lists the passages that belief rests on
    and that are no longer current.
    """
    rows = _rows(
        db,
        "MATCH (c:Customer)-[:ASKED]->(q:Question)<-[:ANSWERS]-(a:Answer {status: 'stale'}) "
        "OPTIONAL MATCH (k:Correction {status: 'sent'})-[:CORRECTS]->(a) "
        "WITH c, q, a, k ORDER BY k.created_at DESC "
        "WITH c, q, a, head(collect({id: k.id, text: k.text})) AS last "
        "RETURN a.id AS answer_id, c.name AS customer, q.text AS question, a.text AS answer, "
        "last.id AS correction_id, last.text AS correction ORDER BY answer_id",
    )
    for row in rows:
        correction_id = row.pop("correction_id")
        if correction_id:
            basis = "MATCH (:Correction {id: $id})-[:BASED_ON]->(p:Passage)"
        else:
            basis = "MATCH (:Answer {id: $id})-[:CITES]->(p:Passage)"
        passages = _rows(
            db,
            basis + "-[:FROM]->(s:Source) "
            "OPTIONAL MATCH (p)-[:SUPERSEDED_BY*]->(new:Passage {current: true}) "
            "RETURN p.id AS id, p.key AS key, p.version AS version, p.current AS current, "
            "s.title AS source, p.heading AS heading, "
            "p.text AS old_text, new.id AS new_passage_id, new.text AS new_text ORDER BY id",
            {"id": correction_id or row["answer_id"]},
        )
        latest: dict[str, dict] = {}  # a confirmed answer also cites the newer versions
        for p in passages:
            if p["version"] >= latest.get(p["key"], p)["version"]:
                latest[p["key"]] = p
        row["changes"] = [
            {key: p[key] for key in ("source", "heading", "old_text", "new_passage_id", "new_text")}
            for p in latest.values()
            if not p["current"]
        ]
        # Passages of other documents that changed and share a term with what this
        # answer rests on, and the (unchanged) passages it rests on, to compare.
        row["related"] = _rows(
            db,
            "MATCH (:Answer {id: $id})-[r:TO_CHECK]->(n:Passage)-[:FROM]->(s:Source) "
            "OPTIONAL MATCH (old:Passage)-[:SUPERSEDED_BY]->(n) "
            "RETURN r.term AS term, s.title AS source, n.heading AS heading, old.text AS old_text, "
            "n.id AS new_passage_id, n.text AS new_text, n.current AS current ORDER BY new_passage_id",
            {"id": row["answer_id"]},
        )
        row["cited"] = [
            {"passage_id": p["id"], "source": p["source"], "heading": p["heading"], "text": p["old_text"]}
            for p in latest.values() if p["current"]
        ] if row["related"] else []
    return rows


def _stale(db, answer_id: str) -> dict:
    for row in stale_answers(db):
        if row["answer_id"] == answer_id:
            return row
    raise ValueError(f"{answer_id!r} is not a stale answer")


def confirm_answer(db, answer_id: str, reason: str) -> str:
    """The change does not affect what the customer was told: clear the flag, keep the reason.

    The answer (or the correction the customer last received) now also points at the new
    version of each changed passage, so the next revision is checked against it again.
    """
    row = _stale(db, answer_id)
    new_ids = [c["new_passage_id"] for c in row["changes"] if c["new_passage_id"]]
    if row["correction"]:
        status = "corrected"
        db.execute(
            "MATCH (k:Correction {status: 'sent'})-[:CORRECTS]->(:Answer {id: $aid}) "
            "WITH k ORDER BY k.created_at DESC LIMIT 1 "
            "MATCH (p:Passage) WHERE p.id IN $ids CREATE (k)-[:BASED_ON]->(p)",
            {"aid": answer_id, "ids": new_ids},
        )
    else:
        status = "valid"
        db.execute(
            "MATCH (a:Answer {id: $aid}) MATCH (p:Passage) WHERE p.id IN $ids "
            "CREATE (a)-[:CITES]->(p)",
            {"aid": answer_id, "ids": new_ids},
        )
    db.execute("MATCH (a:Answer {id: $aid}) SET a.status = $status, a.note = $note",
               {"aid": answer_id, "status": status, "note": reason})
    db.execute("MATCH (:Answer {id: $aid})-[r:TO_CHECK]->() DELETE r", {"aid": answer_id})
    return status


def save_correction(db, answer_id: str, text: str, passage_ids: list[str], reason: str = "") -> str:
    """Attach a draft correction to a stale answer. A human approves or rejects it.

    Returns the correction id. If the customer already received a correction, the new
    one is chained to it with SUPERSEDES.
    """
    ids = _require_current(db, passage_ids)
    _stale(db, answer_id)
    correction_id = "cor-" + uuid4().hex[:8]
    db.execute(
        "MATCH (a:Answer {id: $aid}) SET a.status = 'pending' "
        "CREATE (k:Correction {id: $kid, text: $text, reason: $reason, status: 'draft', "
        "created_at: toString(datetime())})-[:CORRECTS]->(a) "
        "WITH k MATCH (p:Passage) WHERE p.id IN $ids CREATE (k)-[:BASED_ON]->(p)",
        {"aid": answer_id, "kid": correction_id, "text": text, "reason": reason, "ids": ids},
    )
    db.execute(
        "MATCH (old:Correction {status: 'sent'})-[:CORRECTS]->(:Answer {id: $aid}) "
        "WITH old ORDER BY old.created_at DESC LIMIT 1 "
        "MATCH (k:Correction {id: $kid}) CREATE (k)-[:SUPERSEDES]->(old)",
        {"aid": answer_id, "kid": correction_id},
    )
    return correction_id


def _decide(db, correction_id: str, correction_status: str, answer_status: str) -> str:
    done = _rows(
        db,
        "MATCH (k:Correction {id: $id, status: 'draft'})-[:CORRECTS]->(a:Answer) "
        "SET k.status = $k, k.decided_at = toString(datetime()), a.status = $a "
        "RETURN a.id AS id",
        {"id": correction_id, "k": correction_status, "a": answer_status},
    )
    if not done:
        raise ValueError(f"{correction_id!r} is not a draft correction")
    if correction_status == "sent":
        db.execute("MATCH (:Answer {id: $aid})-[r:TO_CHECK]->() DELETE r", {"aid": done[0]["id"]})
    return done[0]["id"]


def approve_correction(db, correction_id: str) -> str:
    """A human approved the draft: it is sent, the answer is corrected. Returns the answer id."""
    return _decide(db, correction_id, "sent", "corrected")


def reject_correction(db, correction_id: str) -> str:
    """A human rejected the draft: the answer goes back to the review queue."""
    return _decide(db, correction_id, "rejected", "stale")


def overview(db) -> list[dict]:
    """One row per answer: who, what, status, cited passages, review note, corrections."""
    rows = _rows(
        db,
        "MATCH (c:Customer)-[:ASKED]->(q:Question)<-[:ANSWERS]-(a:Answer) "
        "OPTIONAL MATCH (a)-[:CITES]->(p:Passage) "
        "WITH c, q, a, collect(p.id) AS cites "
        "OPTIONAL MATCH (k:Correction)-[:CORRECTS]->(a) "
        "WITH c, q, a, cites, k ORDER BY k.created_at "
        "RETURN a.id AS answer_id, a.status AS status, a.note AS note, c.name AS customer, "
        "q.text AS question, cites, a.created_at AS created_at, "
        "collect({id: k.id, text: k.text, status: k.status, reason: k.reason}) AS corrections "
        "ORDER BY created_at",
    )
    for row in rows:
        row["corrections"] = [k for k in row["corrections"] if k["id"]]
    return rows


# The two traversals impact() runs, kept as constants so that the page and the command
# line show exactly the text that was executed ($ids = passages that would change).
_IMPACT_TAIL = (
    "MATCH (a)-[:ANSWERS]->(q:Question)\n"
    "RETURN p.id AS passage_id, a.id AS answer_id,\n"
    "       c.name AS customer, q.text AS question\n"
    "ORDER BY a.created_at, answer_id"
)
IMPACT_CITING = (  # changed passage -> valid answers citing it -> customers
    "MATCH (c:Customer)<-[:GIVEN_TO]-(a:Answer {status: 'valid'})\n"
    "      -[:CITES]->(p:Passage)\n"
    "WHERE p.id IN $ids\n" + _IMPACT_TAIL
)
IMPACT_CORRECTING = (  # changed passage -> corrections relying on it -> answers -> customers
    "MATCH (p:Passage)<-[:BASED_ON]-(k:Correction)\n"
    "      -[:CORRECTS]->(a:Answer)-[:GIVEN_TO]->(c:Customer)\n"
    "WHERE p.id IN $ids AND k.status IN ['draft', 'sent']\n"
    "  AND a.status IN ['pending', 'corrected']\n" + _IMPACT_TAIL
)

_HOT_RETURN = (
    "RETURN p.id AS passage_id, s.title AS source, p.heading AS heading, "
    "collect(DISTINCT a.id) AS answers, collect(DISTINCT c.name) AS customers"
)
HOT_CITED = (
    "MATCH (c:Customer)<-[:GIVEN_TO]-(a:Answer {status: 'valid'})-[:CITES]->"
    "(p:Passage {current: true})-[:FROM]->(s:Source) " + _HOT_RETURN
)
HOT_CORRECTED = (
    "MATCH (c:Customer)<-[:GIVEN_TO]-(a:Answer)<-[:CORRECTS]-(k:Correction)-[:BASED_ON]->"
    "(p:Passage {current: true})-[:FROM]->(s:Source) "
    "WHERE k.status IN ['draft', 'sent'] AND a.status IN ['pending', 'corrected'] " + _HOT_RETURN
)


def hot_passages(db, limit: int = 5) -> list[dict]:
    """Load-bearing passages: the current passages most customers' beliefs rest on.

    A belief is a valid answer citing the passage, or a correction (draft or sent)
    based on it. Editing a passage listed here makes those answers stale.
    """
    merged: dict[str, dict] = {}
    for row in _rows(db, HOT_CITED) + _rows(db, HOT_CORRECTED):
        entry = merged.setdefault(row["passage_id"], {
            "passage_id": row["passage_id"], "source": row["source"],
            "heading": row["heading"], "answers": [], "customers": []})
        for key in ("answers", "customers"):
            entry[key] += [value for value in row[key] if value not in entry[key]]
    ranked = sorted(merged.values(),
                    key=lambda e: (-len(e["customers"]), -len(e["answers"]), e["passage_id"]))
    return [{**entry, "answers": len(entry["answers"])} for entry in ranked[:limit]]


def format_hot(rows: list[dict]) -> str:
    """Plain-text rendering of hot_passages(), for the command line."""
    if not rows:
        return "No sent answer rests on any passage yet."
    return "\n".join(
        f"{len(row['customers'])} customer{'s' if len(row['customers']) > 1 else ''}  "
        f"{row['source']} / {row['heading']}: {', '.join(row['customers'])}"
        for row in rows
    )
