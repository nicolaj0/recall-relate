# Recall

A support agent that knows which of its past answers became wrong.

A RAG agent forgets where its answers came from. Recall keeps every answer linked, in a
[Relate](https://relatedb.ai/) graph, to the exact passages it cited and to the customer
who received it. When a source is revised, one traversal finds the answers that are now
at risk and who received them. The agent then reviews each one: it either confirms the
answer still holds, or drafts a correction that a human approves before it is sent.

All data in this repository is fictional (Nimbus Mobile does not exist).

![The demo page: questions, knowledge base, review queue, and the provenance graph](docs/demo.png)

## Graph model

```
(Customer)-[:ASKED]->(Question)<-[:ANSWERS]-(Answer)-[:CITES]->(Passage)-[:FROM]->(Source)
(Answer)-[:GIVEN_TO]->(Customer)
(Passage v1)-[:SUPERSEDED_BY]->(Passage v2)
(Correction)-[:CORRECTS]->(Answer)      (Correction)-[:BASED_ON]->(Passage)
(Correction 2)-[:SUPERSEDES]->(Correction 1)
```

An answer is `valid`, then `stale` when a passage it rests on changes. After review it is
`valid` again (with the agent's reason), or `pending` while a draft correction waits for
approval, then `corrected`. A correction is tracked like an answer: if the passage it
relies on changes again, the answer becomes stale again and the next correction is
chained to the previous one.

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

Requires [uv](https://docs.astral.sh/uv/) and an Anthropic API key. The agent uses Claude
(`claude-opus-5-5`, set in `src/relate_hackathon/agent.py`) through the Anthropic API.
Put your key in the `ANTHROPIC_API_KEY` environment variable, or in a `.env` file at the
root of the repository containing `ANTHROPIC_API_KEY=...` (then add `--env-file .env`
after `uv run` in the commands below). The graph logic, the search, the impact preview and
the test below need no key.

```
uv sync
uv run python tests/test_graph.py     # graph logic, no LLM call
```

## Demo in the browser

```
uv run --env-file .env recall serve
```

Open http://127.0.0.1:8000. The page plays the whole story next to the live graph:

1. **A customer asks** - pick Alice, Bob, Chloe, Dana or Emma (or type your own) and let
   the agent answer.
2. **The knowledge base changes** - edit a source, for instance the notice period or the
   Travel Pass price, and publish. Answers citing a changed passage turn red.
   "Preview impact" shows, before publishing, which customers would hold an outdated
   answer. It is a pure graph traversal: no LLM call, nothing written.
3. **The agent reviews what it said** - for each stale answer it compares what the customer
   was told with what changed, then confirms the answer or drafts a correction, with its
   reason. You approve or reject each draft; a rejected one goes back to the agent.

To see the agent decline to bother a customer: ask Emma's question (data in Spain), then
publish `data/revisions/roaming.md`. Her answer cites a passage that changed, but only to
add three countries, so the agent confirms it.

"Reset demo" empties the graph and reloads the original knowledge base.

## Demo from the command line

```
uv run recall load data/sources/cancellation.md data/sources/roaming.md data/sources/billing.md
uv run recall ask --customer "Alice Martin" "If I cancel today, when does my plan stop?"
uv run recall ask --customer "Bob Durand" "On which day of the month am I billed?"
uv run recall ask --customer "Chloe Petit" "How much does mobile data cost in Japan?"
uv run recall status

uv run recall snapshot before.json

# Read-only preview: who received an answer citing what this revision changes?
uv run recall impact data/revisions/cancellation.md data/revisions/roaming.md

# The knowledge base changes: notice period 30 -> 14 days, Travel Pass 4 -> 6 EUR.
uv run recall load data/revisions/cancellation.md data/revisions/roaming.md
uv run recall viz graph.html --before before.json --open
uv run recall review
uv run recall status                  # lists the draft corrections with their ids
uv run recall approve <correction-id> # or: recall reject <correction-id>
```

`recall viz` writes a standalone HTML page of the graph. With `--before`, a toggle
switches between the graph before and after the revision: stale answers turn red, along
with the citation that broke, and each outdated passage sits next to its new version.

Alice and Chloe get a draft correction; Bob's answer cites an unchanged source and stays valid.

The graph is a single file, `recall.rl`. Inspect it with the Relate CLI:

```
relate query --database ./recall.rl "MATCH (a:Answer)-[:CITES]->(p) RETURN a.status, p.id"
```

## How it uses Relate

**Mode: single file.** Relate runs embedded in the Python process (`relate.connect`), and
the whole graph is one `.rl` file: `recall.rl`, created at the root on first run. A single
file fits the project because the provenance graph is the product's memory: it has to
survive restarts, and one file is easy to copy, snapshot before a revision, and reset
between demos, with no server to run.

A saved graph is included: **`data/demo.rl`** holds the end state of the demo (three
answers, one revision, one answer confirmed by the agent, one correction approved and
sent). Explore it without an API key:

```
uv run recall --db data/demo.rl status
uv run recall --db data/demo.rl viz graph.html --open
relate query --database ./data/demo.rl "MATCH (k:Correction)-[:CORRECTS]->(a:Answer)-[:GIVEN_TO]->(c) RETURN c.name, k.status, k.text"
```

What the project uses from Relate: Cypher from Python, uniqueness constraints, a
full-text index and a vector index (hybrid retrieval), transactions (a revision is
applied atomically), variable-length paths over passage versions, and the CLI.

## What else it uses

- **Third-party**: Anthropic API and Python SDK (tool runner) for the two agent loops;
  fastembed with `BAAI/bge-small-en-v1.5` for local embeddings.
- **AI tools**: the code was written with Claude Code, under the author's direction.

Built for the Relate by Neo4j Hackathon, started on December 7, 2026. MIT license.
