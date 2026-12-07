"""Test de fumée : vérifie que Relate fonctionne sur cette machine.

    uv run python smoke_test.py
"""
import os
import shutil
import tempfile

import relate

print("relate", relate.__version__)

# 1. Graphe en mémoire : création + parcours
db = relate.connect(":memory:")
db.execute("CREATE (p:Person {name: $name, age: $age})", {"name": "Alice", "age": 30})
db.execute("CREATE (p:Person {name: $name, age: $age})", {"name": "Bob", "age": 28})
db.execute(
    "MATCH (a:Person {name: 'Alice'}), (b:Person {name: 'Bob'}) "
    "CREATE (a)-[:FRIENDS_WITH {since: 2020}]->(b)"
)
for row in db.execute("MATCH (p:Person)-[:FRIENDS_WITH]->(f) RETURN p.name, f.name"):
    print("parcours :", row["p.name"], "->", row["f.name"])

# 2. Persistance dans un fichier .rl
tmp = tempfile.mkdtemp(prefix="relate-smoke-")
path = os.path.join(tmp, "graph.rl")
try:
    disk = relate.connect(path)
    disk.execute("CREATE (:Note {text: 'persistant'})")
    if hasattr(disk, "close"):
        disk.close()
    again = relate.connect(path)
    for row in again.execute("MATCH (n:Note) RETURN n.text AS t"):
        print("persistance :", row["t"])
    if hasattr(again, "close"):
        again.close()
except Exception as exc:  # noqa: BLE001
    print("persistance : ECHEC ->", type(exc).__name__, exc)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# 3. Recherche vectorielle (syntaxe à confirmer dans la doc si échec)
try:
    db.execute("CREATE (:Doc {title: 'chat', emb: vector([1.0, 0.0, 0.0], 3, FLOAT32)})")
    db.execute("CREATE (:Doc {title: 'chien', emb: vector([0.9, 0.1, 0.0], 3, FLOAT32)})")
    db.execute("CREATE (:Doc {title: 'voiture', emb: vector([0.0, 0.0, 1.0], 3, FLOAT32)})")
    rows = db.execute(
        "MATCH (d:Doc) "
        "RETURN d.title AS title, "
        "vector.similarity.cosine(d.emb, vector($q, 3, FLOAT32)) AS score "
        "ORDER BY score DESC",
        {"q": [1.0, 0.0, 0.0]},
    )
    for row in rows:
        print("vecteur :", row["title"], round(row["score"], 3))
except Exception as exc:  # noqa: BLE001
    print("vecteur : ECHEC ->", type(exc).__name__, exc)
