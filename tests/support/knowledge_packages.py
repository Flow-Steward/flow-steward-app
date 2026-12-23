"""The folder of a knowledge base that comes with an extension, as its text files."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import yaml

BASE = {
    "format": "knowledge-base/v1",
    "name": "Field guide",
    "description": "How to set up the field kit",
    "language": "en",
    "applies_to": "Field kit 2",
    "verified_on": "2026-12-01",
    "types": [
        {
            "name": "Setting",
            "fields": [
                {"key": "where", "label": "Where", "kind": "text", "required": True},
            ],
        }
    ],
}
SOURCE = [{"title": "Field kit manual", "url": "https://example.test/manual"}]


def base_file(**changes: Any) -> str:
    return yaml.safe_dump(
        {key: value for key, value in {**BASE, **changes}.items() if value is not None}
    )


def card_file(text: str = "Turn it on.", **front: Any) -> str:
    values = {"title": "First setup", "sources": SOURCE, **front}
    kept = {key: value for key, value in values.items() if value is not None}
    return f"---\n{yaml.safe_dump(kept)}---\n\n{text}\n"


def base_files(cards: Mapping[str, str] | None = None, **changes: Any) -> dict[str, str]:
    named = cards or {
        "first-setup": card_file(
            type="Setting",
            fields={"where": "Settings"},
            relations=[{"kind": "related", "card_key": "no-signal"}],
        ),
        "no-signal": card_file("Move closer to the window.", title="No signal"),
    }
    return {
        "knowledge-base.yaml": base_file(**changes),
        **{f"cards/{key}.md": text for key, text in named.items()},
    }


TEMPLATE = {
    "knowledge_template_id": "partners",
    "name": "Partners",
    "description": "Who you work with",
    "kind": "catalogue",
    "types": [{"name": "Partner", "fields": [{"key": "city", "label": "City", "kind": "text"}]}],
    "categories": ["Hotels", "Hotels / Pets"],
}


def in_package(files: Mapping[str, str], folder: str) -> dict[str, str]:
    return {f"{folder}/{path}": text for path, text in files.items()}
