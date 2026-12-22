"""The example description that the skill ships, as the files a person uploads."""

from __future__ import annotations

from pathlib import Path

from core.application.knowledge_base.system_standard import read_folder

EXAMPLE_FOLDER = (
    Path(__file__).resolve().parents[3]
    / "docs/agent-skills/flow-steward-developer/skills/flow-steward-describe-system/example"
)
ORDER = "cards/entity.order.md"
CUSTOMER = "cards/entity.customer.md"
SYSTEM = "cards/system.quillmere-shop.md"
RELATION = "cards/relation.order-customer.md"
RULE = "cards/rule.weekly-sales.md"
MANIFEST = "system-knowledge.yaml"


def example() -> dict[str, str]:
    return read_folder(EXAMPLE_FOLDER)


def changed(files: dict[str, str], file: str, old: str, new: str) -> dict[str, str]:
    assert files[file].count(old) == 1, f"{old!r} in {file}"
    return {**files, file: files[file].replace(old, new)}
