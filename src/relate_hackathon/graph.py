"""Provenance graph on Relate: every answer stays linked to the passages it cited.

Model
-----
(:Source {id, title, version})
(:Passage {id, key, heading, text, version, current})-[:FROM]->(:Source)
(:Passage)-[:SUPERSEDED_BY]->(:Passage)            old version -> next version
(:Customer {id, name})-[:ASKED]->(:Question {id, text, asked_at})
(:Answer {id, text, status, created_at})-[:ANSWERS]->(:Question)
(:Answer)-[:GIVEN_TO]->(:Customer)
(:Answer)-[:CITES]->(:Passage)
(:Correction {id, text, status, created_at})-[:CORRECTS]->(:Answer)
(:Correction)-[:BASED_ON]->(:Passage)

Answer.status: valid -> stale (a cited passage changed) -> corrected.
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


def connect(path: str | None = None):
    db = relate.connect(path or DEFAULT_DB)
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
        "stale_answers": [row["id"] for row in stale],
    }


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
    """Answers whose cited passages changed, with what changed and who received them."""
    return _rows(
        db,
        "MATCH (c:Customer)-[:ASKED]->(q:Question)<-[:ANSWERS]-(a:Answer {status: 'stale'}) "
        "MATCH (a)-[:CITES]->(old:Passage {current: false})-[:FROM]->(s:Source) "
        "OPTIONAL MATCH (old)-[:SUPERSEDED_BY*]->(new:Passage {current: true}) "
        "RETURN a.id AS answer_id, c.name AS customer, q.text AS question, a.text AS answer, "
        "collect({source: s.title, heading: old.heading, old_text: old.text, "
        "new_passage_id: new.id, new_text: new.text}) AS changes "
        "ORDER BY answer_id",
    )


def save_correction(db, answer_id: str, text: str, passage_ids: list[str]) -> str:
    """Attach a draft correction to a stale answer. Returns the correction id."""
    ids = _require_current(db, passage_ids)
    if not _rows(db, "MATCH (a:Answer {id: $id, status: 'stale'}) RETURN a.id AS id", {"id": answer_id}):
        raise ValueError(f"{answer_id!r} is not a stale answer")
    correction_id = "cor-" + uuid4().hex[:8]
    db.execute(
        "MATCH (a:Answer {id: $aid}) SET a.status = 'corrected' "
        "CREATE (k:Correction {id: $kid, text: $text, status: 'draft', "
        "created_at: toString(datetime())})-[:CORRECTS]->(a) "
        "WITH k MATCH (p:Passage) WHERE p.id IN $ids CREATE (k)-[:BASED_ON]->(p)",
        {"aid": answer_id, "kid": correction_id, "text": text, "ids": ids},
    )
    return correction_id


def overview(db) -> list[dict]:
    """One row per answer: who, what, status, cited passages, correction if any."""
    return _rows(
        db,
        "MATCH (c:Customer)-[:ASKED]->(q:Question)<-[:ANSWERS]-(a:Answer) "
        "OPTIONAL MATCH (a)-[:CITES]->(p:Passage) "
        "WITH c, q, a, collect(p.id) AS cites "
        "OPTIONAL MATCH (k:Correction)-[:CORRECTS]->(a) "
        "RETURN a.id AS answer_id, a.status AS status, c.name AS customer, "
        "q.text AS question, cites, k.text AS correction ORDER BY a.created_at",
    )
