"""How often search brings the card that answers a question (ADR 0086, delivery order).

``python -m tests.knowledge_questions.evaluation --help`` measures an installation over
its API and writes the sheet for judging finished answers in ChatGPT and Claude. The
integration test measures words and meaning apart, which only works beside the database.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import yaml

SAMPLE = Path(__file__).with_name("sample.yaml")
TOP = 5
ACTIONS = {"answer", "ask", "not_found"}

#: A question in, the keys of the found cards out, best first.
Ask = Callable[[str], Sequence[str]]


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    ask: str
    expect: tuple[str, ...]
    action: str
    meaning: str
    forbidden: str
    tuning: bool = False
    #: ``meaning`` when no word of the question is in the card.
    needs: str = ""


@dataclass(frozen=True, slots=True)
class QuestionSet:
    name: str
    language: str
    sample: bool
    cards: tuple[dict[str, Any], ...]
    questions: tuple[Question, ...]


@dataclass(slots=True)
class Result:
    #: Questions with an answer, and those whose every expected card is in the first five.
    answerable: int = 0
    hit: int = 0
    #: Questions without an answer, and those where search honestly found nothing.
    unanswerable: int = 0
    honest: int = 0
    failures: list[str] = field(default_factory=list)

    def line(self, name: str) -> str:
        return (
            f"{name}: expected cards in the first {TOP}: {self.hit}/{self.answerable}; "
            f"nothing found when there is no answer: {self.honest}/{self.unanswerable}"
        )


def load(path: Path = SAMPLE) -> QuestionSet:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    questions = tuple(
        Question(**{**item, "expect": tuple(item["expect"])}) for item in raw["questions"]
    )
    keys = {card["card_key"] for card in raw.get("cards") or ()}
    for question in questions:
        if question.action not in ACTIONS:
            raise ValueError(f"{question.id}: action is one of {sorted(ACTIONS)}")
        if bool(question.expect) == (question.action == "not_found"):
            raise ValueError(f"{question.id}: only not_found has no expected card")
        if keys and set(question.expect) - keys:
            raise ValueError(f"{question.id}: unknown card {set(question.expect) - keys}")
    return QuestionSet(
        raw["name"],
        raw.get("language") or "en",
        bool(raw.get("sample")),
        tuple(raw.get("cards") or ()),
        questions,
    )


def measure(ask: Ask, questions: Sequence[Question]) -> Result:
    result = Result()
    for question in questions:
        found = list(ask(question.ask))
        if question.expect:
            result.answerable += 1
            missing = set(question.expect) - set(found[:TOP])
            result.hit += not missing
            if missing:
                result.failures.append(f"{question.id} {question.ask!r}: missing {sorted(missing)}")
        else:
            result.unanswerable += 1
            result.honest += not found
            if found:
                result.failures.append(f"{question.id} {question.ask!r}: found {found[:TOP]}")
    return result


def sheet(questions: Sequence[Question]) -> str:
    """The table a person fills in: finished answers cannot be judged by search alone."""
    variants = ("No base", "Files in a ChatGPT project", "Knowledge base")
    head = ["Question", "Should", "Expected meaning", "Must not say"]
    for variant in variants:
        head += [f"{variant}: right?", f"{variant}: link?"]
    head += ["Assistant asked the base?"]
    rows = [head, ["---"] * len(head)]
    for item in questions:
        cells = [item.ask, item.action, item.meaning, item.forbidden]
        rows.append(cells + [""] * (len(head) - len(cells)))
    return "\n".join(
        "| " + " | ".join(cell.replace("|", "/") for cell in row) + " |" for row in rows
    )


def report(name: str, result: Result) -> str:
    return "\n".join([result.line(name), *(f"  - {failure}" for failure in result.failures)])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="address of the installation")
    parser.add_argument("--base", required=True, help="ID of the knowledge base")
    parser.add_argument("--questions", type=Path, default=SAMPLE)
    parser.add_argument("--token-file", type=Path, required=True, help="file with an access token")
    parser.add_argument("--ca", help="certificate file of a local installation")
    parser.add_argument("--save-cards", action="store_true", help="save the cards as a draft")
    parser.add_argument("--sheet", type=Path, help="write the sheet for judging answers")
    options = parser.parse_args(argv)
    chosen = load(options.questions)
    headers = {"Authorization": f"Bearer {options.token_file.read_text().strip()}"}
    root = "/api/knowledge-bases"
    with httpx.Client(
        base_url=options.url, headers=headers, verify=options.ca or True, timeout=60
    ) as client:
        if options.save_cards:
            saved = client.post(f"{root}/{options.base}/drafts", json={"cards": chosen.cards})
            saved.raise_for_status()
            print("Draft saved. Publish it in Flow Steward, then run this again.")
            return 0

        def ask(text: str) -> list[str]:
            body = {"query": text, "base_ids": [options.base], "limit": TOP}
            answer = client.post(f"{root}/search", json=body)
            answer.raise_for_status()
            return [hit["card_key"] for hit in answer.json()["results"]]

        if chosen.sample:
            print("SAMPLE questions: they say nothing about a real company's base.")
        for name, tuning in (("Used to choose thresholds", True), ("Held out", False)):
            part = [item for item in chosen.questions if item.tuning is tuning]
            print(report(name, measure(ask, part)))
    if options.sheet:
        options.sheet.write_text(sheet(chosen.questions) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
