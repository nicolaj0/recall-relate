# Recall

A support agent that knows which of its past answers became wrong.

A RAG agent forgets where its answers came from. Recall keeps every answer linked, in a
[Relate](https://relatedb.ai/) graph, to the exact passages it cited and to the customer
who received it. When a source is revised, one traversal finds the answers that are now
wrong and who must be told, and the agent drafts the corrections.

All data in this repository is fictional (Nimbus Mobile does not exist).

## Graph model

```
(Customer)-[:ASKED]->(Question)<-[:ANSWERS]-(Answer)-[:CITES]->(Passage)-[:FROM]->(Source)
(Answer)-[:GIVEN_TO]->(Customer)
(Passage v1)-[:SUPERSEDED_BY]->(Passage v2)
(Correction)-[:CORRECTS]->(Answer)      (Correction)-[:BASED_ON]->(Passage)
```

A revision only creates a new version of the passages whose text changed, so an answer
citing an untouched section of the same document is left alone.

## Retrieval

Passages are found with a hybrid search, both sides running inside Relate: a vector index
(embeddings computed locally with `BAAI/bge-small-en-v1.5` through fastembed, no API key)
and a full-text index, merged by reciprocal rank fusion. "Stopping my subscription" finds
the cancellation passages although it shares no word with them. Outdated passage versions
stay in the graph but are never returned.

`uv run recall search "Stopping my subscription"` runs the search alone and prints which
index found each passage. In the browser demo, every answer shows what the agent searched
for, which index matched each passage, and which passages it finally cited.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and an Anthropic API key in `ANTHROPIC_API_KEY`
(or in a `.env` file: add `--env-file .env` after `uv run` in the commands below).

```
uv sync
uv run python tests/test_graph.py     # graph logic, no LLM call
```

## Demo in the browser

```
uv run --env-file .env recall serve
```

Open http://127.0.0.1:8000. The page plays the whole story next to the live graph:

1. **A customer asks** - pick Alice, Bob or Chloe (or type your own) and let the agent answer.
2. **The knowledge base changes** - edit a source, for instance the notice period or the
   Travel Pass price, and publish. Answers citing a changed passage turn red.
3. **The agent corrects itself** - it reads what changed and drafts a correction per customer.

"Reset demo" empties the graph and reloads the original knowledge base.

## Demo from the command line

```
uv run recall load data/sources/cancellation.md data/sources/roaming.md data/sources/billing.md
uv run recall ask --customer "Alice Martin" "If I cancel today, when does my plan stop?"
uv run recall ask --customer "Bob Durand" "On which day of the month am I billed?"
uv run recall ask --customer "Chloe Petit" "How much does mobile data cost in Japan?"
uv run recall status

uv run recall snapshot before.json

# The knowledge base changes: notice period 30 -> 14 days, Travel Pass 4 -> 6 EUR.
uv run recall load data/revisions/cancellation.md data/revisions/roaming.md
uv run recall viz graph.html --before before.json --open
uv run recall review
uv run recall status
```

`recall viz` writes a standalone HTML page of the graph. With `--before`, a toggle
switches between the graph before and after the revision: stale answers turn red, along
with the citation that broke, and each outdated passage sits next to its new version.

Alice and Chloe get a correction; Bob's answer cites an unchanged source and stays valid.

The graph is a single file, `recall.rl`. Inspect it with the Relate CLI:

```
relate query --database ./recall.rl "MATCH (a:Answer)-[:CITES]->(p) RETURN a.status, p.id"
```
