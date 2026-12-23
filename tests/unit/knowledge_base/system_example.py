"""The example description that the skill ships, as the files a person uploads."""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

from core.application.knowledge_base.system_import import import_system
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


def import_seen(session, who, base: str, **folder) -> dict:
    """Check the folder and save what the check showed, as the page does."""
    shown = import_system(session, who, base, **folder)
    return import_system(session, who, base, **folder, save=True, seen=shown["seen"])


def changed(files: dict[str, str], file: str, old: str, new: str) -> dict[str, str]:
    assert files[file].count(old) == 1, f"{old!r} in {file}"
    return {**files, file: files[file].replace(old, new)}


def zipped(files: dict[str, str], folder: str = "", *, year: int = 2026) -> str:
    """The files as a ZIP archive, the way a browser sends it."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(zipfile.ZipInfo(folder + name, (year, 1, 2, 3, 4, 6)), text)
    return base64.b64encode(out.getvalue()).decode()
