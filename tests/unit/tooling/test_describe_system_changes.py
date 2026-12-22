"""The helper that says which cards of a system description a change of the code touches."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = (
    ROOT / "docs/agent-skills/flow-steward-developer/skills/flow-steward-describe-system"
) / "scripts/find_changes.py"

CARD = """---
key: {key}
title: {title}
sources:
  - place: {place}
    kind: code
    about: [meaning]
---

{title}.
"""
CARDS = {
    "entity.boat": ("Boat", "db/migrations/001_boats.sql"),
    "entity.rental": ("Rental", "db/migrations/002_rentals.sql"),
    "rule.open-rental": ("Open rental", "app/models/rental.py, RentalStatus"),
    "relation.rental-boat": ("Boat of a rental", "docs/data.md, chapter 2"),
}


class Repository:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *arguments: str) -> str:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        done = subprocess.run(
            ["git", "-C", str(self.folder), *who, *arguments],
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def commit(self, message: str, files: dict[str, str]) -> str:
        for name, text in files.items():
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def code(tmp_path: Path) -> Repository:
    repository = Repository(tmp_path / "code")
    files = {
        "db/migrations/001_boats.sql": "CREATE TABLE boats (id int, name text);\n",
        "db/migrations/002_rentals.sql": "CREATE TABLE rentals (id int, boat_id int);\n",
        "app/models/rental.py": "class RentalStatus:\n    OPEN = 1\n    CLOSED = 2\n",
        "docs/data.md": "A rental has one boat.\n",
        "README.md": "Boats for rent.\n",
    }
    repository.first = repository.commit("First version", files)
    return repository


def describe(folder: Path, revision: str) -> Path:
    (folder / "cards").mkdir(parents=True)
    manifest = {
        "standard": "system-knowledge/v1",
        "system": "system.boats",
        "environment": "production",
        "revision": revision,
        "studied_on": "2026-12-01",
    }
    lines = [f"{key}: {value}" for key, value in manifest.items()]
    (folder / "system-knowledge.yaml").write_text("\n".join(lines) + "\n")
    for key, (title, place) in CARDS.items():
        text = CARD.format(key=key, title=title, place=place)
        (folder / "cards" / f"{key}.md").write_text(text)
    return folder


def find(folder: Path, code: Repository, target: str = "main", *more: str):
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(folder), str(code.folder), target, *more],
        capture_output=True,
        text=True,
        check=False,
    )


def parts(text: str) -> dict[str, str]:
    names = ("READ AGAIN", "LOOK FOR NEW CARDS", "OTHER")
    blocks = text.split("\n\n")
    return {name: next(block for block in blocks if block.startswith(name)) for name in names}


def test_a_column_a_renamed_table_and_a_status(tmp_path: Path, code: Repository) -> None:
    column = "ALTER TABLE boats ADD COLUMN length_cm int;\n"
    code.commit("Boats have a length", {"db/migrations/003_length.sql": column})
    renamed = "ALTER TABLE rentals RENAME TO hires;\n"
    code.commit("Rename rentals to hires", {"db/migrations/004_hires.sql": renamed})
    status = "class RentalStatus:\n    OPEN = 1\n    CLOSED = 2  # or lost\n"
    code.commit("A lost boat closes the rental", {"app/models/rental.py": status})
    code.commit("Better words", {"README.md": "Boats and canoes for rent.\n"})

    done = find(describe(tmp_path / "boats", f"commit {code.first[:10]} of 1 December"), code)
    assert done.returncode == 0, done.stderr
    found = parts(done.stdout)
    assert "1 cards" in found["READ AGAIN"] and "rule.open-rental" in found["READ AGAIN"]
    assert "A lost boat closes the rental" in found["READ AGAIN"]
    assert "003_length.sql (new)" in found["LOOK FOR NEW CARDS"]
    assert "Rename rentals to hires" in found["LOOK FOR NEW CARDS"]
    assert "README.md (changed)" in found["OTHER"]


def test_a_moved_file_still_belongs_to_its_card(tmp_path: Path, code: Repository) -> None:
    (code.folder / "app/rentals").mkdir()
    code.git("mv", "app/models/rental.py", "app/rentals/state.py")
    code.commit("Move the rental", {})
    found = parts(find(describe(tmp_path / "boats", code.first), code).stdout)
    assert "app/models/rental.py -> app/rentals/state.py (renamed)" in found["READ AGAIN"]


def test_a_change_that_touches_no_data_asks_for_nothing(tmp_path: Path, code: Repository) -> None:
    code.commit("Better words", {"README.md": "Boats and canoes.\n"})
    done = find(describe(tmp_path / "boats", code.first), code)
    assert "No card needs a change" in done.stdout


def test_a_similar_name_is_another_file(tmp_path: Path, code: Repository) -> None:
    code.commit("Other data", {"docs/data.md.txt": "x", "old-docs/data.md": "y"})
    assert (
        "0 cards"
        in parts(find(describe(tmp_path / "boats", code.first), code).stdout)["READ AGAIN"]
    )


@pytest.mark.parametrize("revision", ["0123456789abcdef", "release of last winter", "--all"])
def test_an_unknown_revision_asks_for_a_full_study(tmp_path: Path, code, revision: str) -> None:
    done = find(describe(tmp_path / "boats", f'"{revision}"'), code)
    assert done.returncode == 1
    assert "study the whole system again" in done.stderr


def test_a_target_before_the_studied_revision(tmp_path: Path, code: Repository) -> None:
    later = code.commit("Later", {"docs/data.md": "Two boats.\n"})
    done = find(describe(tmp_path / "boats", later), code, code.first)
    assert done.returncode == 1 and "older" in done.stderr
    missing = find(describe(tmp_path / "again", later), code, "v9")
    assert "Fetch it first" in missing.stderr
