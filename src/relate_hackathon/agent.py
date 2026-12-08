"""The two agent loops: answering with provenance, and reviewing stale answers.

Claude drives its own tool calls (Anthropic tool runner); the tools read and write
the local Relate graph, so the loop runs on this machine.
"""
from __future__ import annotations

import json

import anthropic
from anthropic import beta_tool

from . import graph

MODEL = "claude-opus-5-5"
# Server-side refusal fallback: if the model declines, the API reruns the request
# on a fallback model inside the same call. Remove both entries to turn it off.
RUN_OPTIONS = {
    "model": MODEL,
    "max_tokens": 16000,
    "output_config": {"effort": "medium"},
    "betas": ["server-side-fallback-2026-07-01"],
    "fallbacks": "default",
}

ANSWER_SYSTEM = """You are the support agent of Nimbus Mobile, a mobile phone operator.
Answer the customer's question using only the knowledge base, which you read with
search_passages. Every answer a customer receives is tracked so it can be corrected
if the knowledge base changes later, so before you reply you must call record_answer
with the exact text you are about to send and the ids of the passages it relies on.
Cite only passages that actually support a statement in your answer: citations decide
which customers get re-contacted when a passage changes. If the knowledge base does not
cover the question, say so plainly and do not call record_answer. Your final message is
sent to the customer as is: keep it short and friendly, with no passage ids in it."""

REVIEW_SYSTEM = """You maintain the answers Nimbus Mobile already sent to customers.
Some knowledge-base passages changed after answers relying on them were sent.
list_stale_answers returns each affected answer: the question, what the customer was last
told (`correction` if they already received one, otherwise `answer`), and the old and new
text of each changed passage.

A changed passage does not always make the answer wrong. For each answer, compare what
the customer was told with what actually changed, then do exactly one of:
- confirm_still_valid, when nothing the customer was told is contradicted by the new text
  and the change adds nothing they need for the question they asked. Do not bother a
  customer about a change that does not concern their question.
- save_correction, when something they were told is no longer true or is now incomplete
  in a way that matters for their question. Write a short message addressed to that
  customer: what changed and what it means for them. Cite the new passage ids it relies
  on. If a passage was removed with no replacement, say the earlier information no longer
  applies and cite another current passage found with search_passages.
An answer can also be listed although the passages it cites did not change: `changes` is
then empty and `related` lists passages of OTHER documents that changed and mention the
same thing (`term`), while `cited` gives the unchanged passages the answer rests on. Two
documents may now disagree. If what the customer was told is contradicted by the changed
passage, draft a correction citing that changed passage, and start your reason with
"Knowledge base inconsistency:" followed by the passage that still has to be updated.
If the changed passage does not touch what they were told, confirm the answer.
Give a one-sentence reason in both cases; a human reads it before approving. Corrections
are drafts: a human approves them before they are sent. Process every stale answer, then
reply with one line per customer: confirmed or correction drafted, and why. Plain text,
no markdown."""


def _run(client: anthropic.Anthropic, system: str, prompt: str, tools: list) -> str:
    runner = client.beta.messages.tool_runner(
        system=system,
        tools=tools,
        messages=[{"role": "user", "content": prompt}],
        **RUN_OPTIONS,
    )
    message = runner.until_done()
    if message.stop_reason == "refusal":
        raise RuntimeError("the model declined this request")
    return "".join(block.text for block in message.content if block.type == "text").strip()


def _search_tool(db, trace: dict | None = None):
    @beta_tool
    def search_passages(query: str) -> str:
        """Search the current knowledge base. Returns passages with their ids.

        Args:
            query: What you are looking for, as a natural-language phrase or keywords.
        """
        hits = graph.search_passages(db, query)
        if trace is not None:
            trace["searches"].append({"query": query, "hits": hits})
        return json.dumps(hits)

    return search_passages


def answer_question(db, customer: str, question: str, client: anthropic.Anthropic | None = None,
                    trace: dict | None = None) -> str:
    """Answer and record provenance. Pass `trace={}` to get back what the agent searched
    for, what each index returned, and which passages it finally cited."""
    if trace is not None:
        trace.update(searches=[], cited=[])

    @beta_tool
    def record_answer(answer: str, passage_ids: list[str]) -> str:
        """Record the answer about to be sent, with the passages it relies on.

        Args:
            answer: The exact answer text the customer will receive.
            passage_ids: Ids of the passages that support the answer.
        """
        try:
            answer_id = graph.record_answer(db, customer, question, answer, passage_ids)
        except ValueError as error:
            return f"error: {error}"
        if trace is not None:
            trace["cited"] = list(passage_ids)
        return "recorded as " + answer_id

    return _run(
        client or anthropic.Anthropic(),
        ANSWER_SYSTEM,
        f"Customer: {customer}\nQuestion: {question}",
        [_search_tool(db, trace), record_answer],
    )


def review_stale_answers(db, client: anthropic.Anthropic | None = None) -> str:
    @beta_tool
    def list_stale_answers() -> str:
        """List sent answers resting on passages that changed, with old and new text."""
        return json.dumps(graph.stale_answers(db))

    @beta_tool
    def confirm_still_valid(answer_id: str, reason: str) -> str:
        """Clear the stale flag: the change does not affect what this customer was told.

        Args:
            answer_id: Id of the stale answer.
            reason: One sentence saying why the change does not affect it.
        """
        try:
            return "confirmed, status " + graph.confirm_answer(db, answer_id, reason)
        except ValueError as error:
            return f"error: {error}"

    @beta_tool
    def save_correction(answer_id: str, correction: str, reason: str, passage_ids: list[str]) -> str:
        """Store a draft correction message for one stale answer, for human approval.

        Args:
            answer_id: Id of the stale answer being corrected.
            correction: The message to send to the customer.
            reason: One sentence saying what the customer was told that is no longer true.
            passage_ids: Ids of the current passages the correction relies on.
        """
        try:
            return "draft saved as " + graph.save_correction(db, answer_id, correction, passage_ids, reason)
        except ValueError as error:
            return f"error: {error}"

    return _run(
        client or anthropic.Anthropic(),
        REVIEW_SYSTEM,
        "The knowledge base was just updated. Review the answers it made stale.",
        [list_stale_answers, confirm_still_valid, save_correction, _search_tool(db)],
    )
