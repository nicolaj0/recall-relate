# Recall

A support agent that knows which of its past answers became wrong, who received them, and
what to tell them now.

![The demo page: questions, knowledge base, review queue, and the provenance graph](docs/demo.png)

Explore a 1,576-node graph in your browser: https://nicolaj0.github.io/recall-relate/

All data in this repository is fictional (Nimbus Mobile does not exist).

## Use case

A RAG agent answers customers from a knowledge base, then forgets where each answer came
from. When the knowledge base changes, nobody knows which customers were told something
that is no longer true. Support teams find out when the customer complains.

Recall is for the people who own a knowledge base and the support team that answers from
it. It keeps every answer linked to the exact passages it cited and to the customer who
received it, so three questions become graph traversals:

- **Who must be told?** Changed passage, answers citing it, customers who received them.
- **What would this edit break?** The same traversal, run before publishing.
- **What does this customer believe today?** The answer, then the chain of corrections
  sent after it.

The relationships that matter:

```
(Customer)-[:ASKED]->(Question)<-[:ANSWERS]-(Answer)-[:CITES]->(Passage)-[:FROM]->(Source)
(Answer)-[:GIVEN_TO]->(Customer)
(Passage v1)-[:SUPERSEDED_BY]->(Passage v2)
(Correction)-[:CORRECTS]->(Answer)      (Correction)-[:BASED_ON]->(Passage)
(Correction 2)-[:SUPERSEDES]->(Correction 1)
(Passage)-[:MENTIONS]->(Term)           (Answer)-[:TO_CHECK]->(Passage)
```

## How it uses Relate

- **Mode: single file.** Relate runs embedded in the Python process (`relate.connect`);
  the whole graph is one `.rl` file.
- **Why this mode:** the provenance graph is the product's memory, so it has to survive
  restarts. One file is easy to copy, snapshot before a revision and reset between demos,
  with no server to run.
- **What the graph models:** sources, versioned passages, customers, questions, answers,
  corrections, and the names passages share across documents.

What happens in the graph:

- **Versioned passages.** A revision creates a new version only of the passages whose
  text changed, linked to the old one, so an answer citing an untouched section of the
  same document is left alone. A revision is applied in one transaction.
- **Stale answers.** An answer is `valid`, then `stale` when a passage it rests on
  changes. The review agent compares what the customer was told with what changed: it
  either confirms the answer (`valid` again, with its reason) or drafts a correction
  (`pending`), which a human approves (`corrected`) or rejects.
- **Corrections are tracked like answers.** If the passage changes again, the customer is
  flagged again and the second correction is chained to the first.
- **Across documents.** Passages are linked to the names they mention ("Travel Pass").
  When the roaming document changes the Travel Pass price, an answer that only cites the
  *billing* document, which still quotes the old price, is flagged too: a three-hop
  traversal through the shared term. The agent then reports the inconsistency between the
  two documents.
- **Hybrid retrieval inside Relate.** A vector index and a full-text index over the
  passages, merged by reciprocal rank fusion. Embeddings are computed locally
  (`BAAI/bge-small-en-v1.5` through fastembed, no API key).

Relate features used: Cypher from Python, uniqueness constraints, full-text index, vector
index, transactions, variable-length paths over passage versions, the CLI, and the MCP
and Bolt surfaces of `relate serve` to explore the store.

## Setup and run

Prerequisite: [uv](https://docs.astral.sh/uv/). Python and dependencies are installed by
`uv sync`.

```
git clone https://github.com/nicolaj0/recall-relate
cd recall-relate
uv sync
uv run python tests/test_graph.py      # prints "ok": the graph logic, no LLM call
```

### First result without an API key

```
uv run recall --db demo-run.rl demo
uv run recall --db demo-run.rl viz graph.html --open
```

`recall demo` plays the whole story on a fresh store: customers ask, two documents are
revised, answers become stale, the review confirms one and corrects the others. Answers
and review decisions are pre-written in this mode; everything else (versioning, impact,
stale detection, the correction chain) is the real graph logic.

The same pre-written texts behind the buttons of the web page, still without a key:

```
uv run recall serve --mock        # then open http://127.0.0.1:8000
```

Search, impact preview, versioning, the graph and the explorer are real in this mode; only
the wording of the answers and the review decisions is pre-written (a badge says so).

Useful read-only commands, none of which needs a key:

```
uv run recall --db demo-run.rl status                 # every answer, its state, its corrections
uv run recall --db demo-run.rl hot                    # passages the most customers depend on
uv run recall --db demo-run.rl impact --cypher data/revisions/roaming.md
uv run recall --db demo-run.rl search "Stopping my subscription"
```

`impact` lists the customers a revision would affect before it is published, and
`--cypher` prints the traversal behind it. `search` shows which index found each passage.

### A large graph to explore

![The explorer: the shared term "Travel Pass" and the 32 customers it reaches](docs/explore.png)

```
uv run recall --db big.rl scale --customers 400
uv run recall --db big.rl explore --open
```

`recall scale` fills an empty store with a synthetic support history: 11 documents, a few
hundred customers and answers, two waves of revisions, and a review that confirms some
answers and corrects others (generated texts, no LLM call, same graph functions as the
agent). `recall explore` writes one standalone HTML page with the whole graph. Click any
node to light up its lineage: what it rests on, and every customer it reaches. Click a
yellow document or a pink shared term to see its blast radius; the chips at the top isolate
stale answers, drafts awaiting approval, and answers flagged across documents.

**Try it now, nothing to install: https://nicolaj0.github.io/recall-relate/** (the same
page, pre-rendered and committed as `docs/explore.html`). The live demo page links to the
explorer for its own store ("Explore the graph").

### With the agent (Anthropic API key)

The two agent loops use Claude (`claude-opus-5-5`, set in `src/relate_hackathon/agent.py`)
through the Anthropic API. Put your key in the `ANTHROPIC_API_KEY` environment variable, or
in a `.env` file at the root containing `ANTHROPIC_API_KEY=...` and add `--env-file .env`
after `uv run`.

```
uv run --env-file .env recall serve
```

Open http://127.0.0.1:8000. The page plays the story next to the live graph:

1. **A customer asks.** Pick an example or type your own. The page shows what the agent
   searched for, which index matched each passage, and what it cited.
2. **The knowledge base changes.** Edit a source. "Preview impact" shows who would hold an
   outdated answer, and the Cypher behind it, before "Publish revision".
3. **The agent reviews what it said.** For each stale answer it confirms or drafts a
   correction, with its reason. You approve or reject each draft.

Two cases worth trying:

- **The agent leaves a customer alone.** Ask Emma's question (data in Spain), then publish
  `data/revisions/roaming.md`. Her answer cites a passage that changed, but only to add
  three countries, so the agent confirms it.
- **Two documents disagree.** Ask Farid's question (Travel Pass on the bill), then publish
  the same revision. His answer cites only the billing document, which was not edited.
  Recall flags it through the shared term, and the agent reports the inconsistency.

The same story from the command line: `recall load`, `recall ask --customer`, `recall
review`, `recall approve` / `recall reject` (see `uv run recall --help`).

## Where the data lives

- **`data/demo.rl`**: a saved graph included in the repository, the end state of the
  keyless demo (`recall demo`).
- **`recall.rl`** at the repository root: the working store, created on first run. Any
  command takes `--db <path>` to use another file.
- `docs/explore.html`: the interactive explorer, pre-rendered on a 1,576-node graph made by
  `recall scale` (open it in a browser, no install).
- `data/sources/*.md` and `data/revisions/*.md`: the fictional knowledge base and its
  revised version.

Inspect the saved graph:

```
uv run recall --db data/demo.rl status
uv run recall --db data/demo.rl viz graph.html --open
relate query --database ./data/demo.rl "MATCH (k:Correction)-[:CORRECTS]->(a:Answer)-[:GIVEN_TO]->(c) RETURN c.name, k.status, k.text"
```

Or serve it to an agent over MCP, or to a Bolt client, with the Relate CLI:

```
relate serve --database ./data/demo.rl --read-only --mcp stdio
relate serve --database ./data/demo.rl --read-only --bolt 7687
```

## What else it uses

- **Third-party**: Anthropic API and Python SDK (tool runner) for the two agent loops;
  fastembed with `BAAI/bge-small-en-v1.5` for local embeddings.
- **AI tools**: the code was written with Claude Code, under the author's direction.

Built for the Relate by Neo4j Hackathon, started on December 7, 2026. MIT license.
