"""A large synthetic graph, to see Recall at the scale of a real support team. No LLM.

Hundreds of customers ask about a bigger knowledge base; several documents are revised
twice; the review confirms some answers and corrects others. Everything goes through the
same graph functions as the real agent. Texts are generated: Nimbus Mobile is fictional.
"""
from __future__ import annotations

import random
import re
from pathlib import Path

from . import graph

DATA = Path(__file__).resolve().parents[2] / "data" / "sources"

# (source id, title, [(heading, text, a question a customer would ask about it)])
EXTRA = [
    ("plans", "Plans and prices", [
        ("Nimbus Start", "The Nimbus Start plan costs 9 EUR per month and includes 20 GB of data. "
         "Calls and texts are unlimited in France.", "How much is the Nimbus Start plan?"),
        ("Nimbus Plus", "The Nimbus Plus plan costs 19 EUR per month and includes 80 GB of data, "
         "with a Travel Pass day offered every month.", "What do I get with Nimbus Plus?"),
        ("Nimbus Max", "The Nimbus Max plan costs 29 EUR per month with 200 GB of data and "
         "Night Data included at no extra cost.", "What is included in Nimbus Max?"),
        ("Changing plan", "You can change plan once per billing month from the Account Page. "
         "The new price applies from the next bill.", "Can I switch plans whenever I want?"),
        ("Student Offer", "The Student Offer gives 20 percent off any plan for 12 months on "
         "presentation of a valid student card.", "Is there a discount for students?"),
    ]),
    ("family", "Family Share", [
        ("Adding a line", "Family Share lets you add up to 4 lines to one account. Each added "
         "line costs 7 EUR per month.", "How much does an extra family line cost?"),
        ("Shared data", "Lines in a Family Share group pool their data. Unused data is shared "
         "until the end of the billing month.", "Do family lines share their data?"),
        ("Parental controls", "The account owner can cap spending at 10 EUR per month on each "
         "child line from the Account Page.", "Can I limit what my child spends?"),
        ("Leaving a group", "A line can leave a Family Share group with 14 days notice. It "
         "then moves to the Nimbus Start plan.", "What happens if a line leaves the family group?"),
    ]),
    ("device", "Device Care insurance", [
        ("What is covered", "Device Care covers accidental damage and theft for 6 EUR per "
         "month. Loss is not covered.", "Does the insurance cover theft?"),
        ("Making a claim", "Declare a Device Care claim within 5 days from the Account Page. "
         "A police report is required for theft.", "How do I make an insurance claim?"),
        ("Excess", "Each Device Care claim carries an excess of 50 EUR, charged on your next "
         "bill.", "Do I pay anything when I claim?"),
        ("Replacement", "A replacement phone is sent within 3 working days once a Device Care "
         "claim is accepted.", "How fast do I get a replacement phone?"),
    ]),
    ("night", "Night Data and options", [
        ("Night Data", "Night Data gives unlimited data between midnight and 6 in the morning "
         "for 3 EUR per month.", "What is the Night Data option?"),
        ("Extra data", "An extra 10 GB of data costs 5 EUR and is valid until the end of the "
         "billing month.", "Can I buy more data this month?"),
        ("Activating an option", "Options are activated from the Account Page and start "
         "within 1 hour.", "How long does an option take to start?"),
        ("Stopping an option", "You can stop any option at any time. It stays active until "
         "the end of the billing month.", "Can I stop an option right away?"),
    ]),
    ("fiber", "Fiber Box", [
        ("Price", "The Fiber Box costs 25 EUR per month. Customers with a mobile plan get 5 "
         "EUR off every month.", "How much is the internet box?"),
        ("Installation", "A technician installs the Fiber Box within 15 days. Installation is "
         "free.", "How long to get the box installed?"),
        ("Speed", "The Fiber Box delivers up to 1000 megabits per second download.",
         "How fast is the fiber connection?"),
        ("Moving home", "Moving your Fiber Box to a new address costs 40 EUR and takes up to "
         "10 days.", "Can I take my box when I move?"),
        ("Returning the box", "Return the Fiber Box within 21 days of cancelling. An "
         "unreturned box is billed 90 EUR.", "Do I have to send the box back?"),
    ]),
    ("loyalty", "Loyalty Points", [
        ("Earning points", "You earn 10 Loyalty Points for every euro billed.",
         "How do I earn loyalty points?"),
        ("Using points", "5000 Loyalty Points give a 5 EUR credit on your next bill.",
         "What are my points worth?"),
        ("Expiry", "Loyalty Points expire after 24 months without activity.",
         "Do loyalty points expire?"),
        ("Travel reward", "3000 Loyalty Points can be exchanged for one Travel Pass day.",
         "Can I use points for a Travel Pass?"),
    ]),
    ("sim", "SIM cards and eSIM", [
        ("Replacement SIM", "A replacement SIM card costs 10 EUR and arrives within 4 days.",
         "How much is a new SIM card?"),
        ("eSIM", "An eSIM is free and is activated in a few minutes from the Account Page.",
         "Can I get an eSIM?"),
        ("Lost phone", "If your phone is lost, block the line from the Account Page. A "
         "Device Care claim does not cover loss.", "My phone is lost, what do I do?"),
        ("Keeping your number", "Keeping your number when you join takes 3 working days.",
         "Can I keep my number?"),
    ]),
    ("support", "Getting help", [
        ("Opening hours", "Customer service answers from 8 to 20, Monday to Saturday.",
         "When can I reach support?"),
        ("Complaints", "A written complaint is answered within 10 working days.",
         "How long until my complaint is answered?"),
        ("Compensation", "A network outage longer than 48 hours gives a credit of 2 EUR per "
         "day on request.", "Am I compensated for an outage?"),
        ("Stores", "Nimbus Mobile has 120 stores. A store can change your plan but cannot "
         "process a Device Care claim.", "Can a store handle my request?"),
    ]),
]

FIRST = ("Alice Bruno Chloe Dana Emma Farid Gina Hugo Ines Jules Karim Lea Marc Nora Omar "
         "Paula Quentin Rosa Sami Tess Ugo Vera Walid Xena Yann Zoe Adam Bella Cyril Dora "
         "Elio Fanny Gael Hana Ivan Jade Kevin Lina Malo Nina").split()
LAST = ("Martin Durand Petit Roy Leroy Benali Moreau Garcia Fontaine Lambert Mercier Blanc "
        "Rousseau Faure Girard Bonnet Dupuis Lemoine Marchand Colin Renard Picard Gauthier "
        "Barbier Perrin").split()


def _source_markdown(title: str, sections: list[tuple[str, str]]) -> str:
    return f"# {title}\n" + "".join(f"\n## {heading}\n\n{text}\n" for heading, text in sections)


def _bump(text: str, rng: random.Random) -> str:
    """Change the first number of a passage: a new price, delay or allowance."""
    def replace(match: re.Match) -> str:
        value = int(match.group())
        return str(value + rng.choice([1, 2, 3, 5]) if value < 100 else value + 500)
    return re.sub(r"\d+", replace, text, count=1)


def build(db, customers: int = 300, seed: int = 7, out=print) -> dict:
    """Fill an EMPTY store with a large scenario. Returns counts."""
    if graph._rows(db, "MATCH (n) RETURN count(n) AS n")[0]["n"]:
        raise ValueError("the store is not empty: use another file with --db, or add --reset")
    rng = random.Random(seed)

    # 1. Knowledge base: the three demo documents plus the generated ones.
    questions: dict[str, str] = {}  # passage key -> a question about it
    documents: dict[str, str] = {}
    for file in sorted(DATA.glob("*.md")):
        documents[file.stem] = file.read_text(encoding="utf-8")
    for source_id, title, sections in EXTRA:
        documents[source_id] = _source_markdown(title, [(h, t) for h, t, _q in sections])
        for heading, _text, question in sections:
            questions[f"{source_id}#{graph.slug(heading)}"] = question
    for source_id, markdown in documents.items():
        graph.upsert_source(db, source_id, markdown)
    passages = graph._rows(
        db, "MATCH (p:Passage {current: true}) RETURN p.key AS key, p.id AS id, "
            "p.heading AS heading, p.text AS text ORDER BY key")
    out(f"knowledge base: {len(documents)} documents, {len(passages)} passages")

    # 2. Customers ask. Popular passages get more questions (a long tail, like real support).
    weights = [1 / (rank + 1.5) for rank in range(len(passages))]
    rng.shuffle(weights)
    names = [f"{first} {last}" for first in FIRST for last in LAST]
    rng.shuffle(names)
    asked = 0
    for name in names[:customers]:
        for passage in rng.choices(passages, weights, k=rng.choice([1, 1, 1, 2])):
            question = questions.get(passage["key"], f"Can you explain: {passage['heading'].lower()}?")
            cited = [passage["id"]]
            if rng.random() < 0.15:  # some answers rest on two passages
                other = rng.choice(passages)["id"]
                if other != passage["id"]:
                    cited.append(other)
            graph.record_answer(db, name, question, passage["text"].split(". ")[0] + ".", cited)
            asked += 1
    out(f"{customers} customers, {asked} answers recorded with their citations")

    # 3. Two waves of revisions, each followed by a review (pre-written decisions).
    reviewed = {"confirmed": 0, "sent": 0, "draft": 0, "rejected": 0, "left stale": 0}
    revised = rng.sample(sorted(documents), 5)
    for wave, source_ids in enumerate([revised, revised[:2]], start=1):
        stale_total = 0
        for source_id in source_ids:
            current = graph.sources(db)
            markdown = next(s["markdown"] for s in current if s["id"] == source_id)
            title, sections = graph.parse_markdown(markdown)
            picks = set(rng.sample(range(len(sections)), k=min(2, len(sections))))
            sections = [(h, _bump(t, rng) if i in picks else t) for i, (h, t) in enumerate(sections)]
            result = graph.upsert_source(db, source_id, _source_markdown(title, sections))
            stale_total += len(result["stale_answers"])
        out(f"wave {wave}: {len(source_ids)} documents revised, {stale_total} answers became stale")

        for row in graph.stale_answers(db):
            targets = [c["new_passage_id"] for c in row["changes"] + row["related"] if c["new_passage_id"]]
            roll = rng.random()
            if roll < 0.10 or not targets:
                reviewed["left stale"] += 1
            elif roll < 0.35:
                graph.confirm_answer(db, row["answer_id"], "The change does not affect what was said.")
                reviewed["confirmed"] += 1
            else:
                draft = graph.save_correction(
                    db, row["answer_id"], "An update to what we told you: " +
                    (row["changes"] + row["related"])[0]["new_text"].split(". ")[0] + ".",
                    targets, "What the customer was told changed.")
                verdict = rng.random()
                if verdict < 0.75:
                    graph.approve_correction(db, draft)
                    reviewed["sent"] += 1
                elif verdict < 0.85:
                    graph.reject_correction(db, draft)
                    reviewed["rejected"] += 1
                else:
                    reviewed["draft"] += 1
    out("review: " + ", ".join(f"{count} {name}" for name, count in reviewed.items()))

    counts = {row["label"]: row["n"] for row in graph._rows(
        db, "MATCH (n) RETURN labels(n)[0] AS label, count(n) AS n ORDER BY label")}
    counts["relationships"] = graph._rows(db, "MATCH ()-[r]->() RETURN count(r) AS n")[0]["n"]
    out("graph: " + ", ".join(f"{n} {label}" for label, n in counts.items()))
    return counts
