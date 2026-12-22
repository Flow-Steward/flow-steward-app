"""Which cards of a system description a change of the code may have made wrong.

    python3 find_changes.py <folder of the description> <repository> <target> [--from <revision>]

Reads what Git says changed between the studied revision and the target, and matches the
changed files with the sources named in the cards. It reads no code and changes nothing.
"""

from __future__ import annotations

import argparse
import re
import subprocess  # nosec B404
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_description import DescribedCard, read_description, read_folder

#: More changed files than this cannot be followed card by card with any confidence.
MANY_FILES = 400
#: Files that say how data is stored or what can be done with it.
_LIKELY = re.compile(
    r"(migrat|schema|model|entit|enum|constant|status|/api/|route|controller|serializer"
    r"|openapi|swagger|graphql|\.sql$|\.prisma$|\.proto$)",
    re.IGNORECASE,
)
_WHAT = {"A": "new", "D": "deleted", "R": "renamed", "C": "copied"}


class CannotCompare(Exception):
    """The two revisions cannot be compared; the text says what to do."""


@dataclass
class Change:
    path: str
    what: str
    old_path: str = ""
    commits: list[str] = field(default_factory=list)

    def text(self) -> str:
        name = f"{self.old_path} -> {self.path}" if self.old_path else self.path
        return f"{name} ({self.what})"


def _git(repository: Path, *arguments: str) -> str:
    # Settings of the repository must not start another program.
    command = ["git", "-C", str(repository), "-c", "core.fsmonitor=false", *arguments]
    done = subprocess.run(command, capture_output=True, text=True, check=False)  # nosec B603
    if done.returncode:
        raise CannotCompare(done.stderr.strip() or f"git {arguments[0]} failed")
    return done.stdout


def _commit(repository: Path, name: str) -> str:
    try:
        return _git(
            repository, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}"
        ).strip()
    except CannotCompare:
        return ""


def studied_commit(repository: Path, revision: str) -> str:
    """The commit a manifest names, also inside words such as "commit 1a2b3c4 of 14 December"."""
    if whole := _commit(repository, revision):
        return whole
    for word in re.findall(r"[\w./-]+", revision):
        # A plain number or a common word could be a branch by chance.
        if re.search(r"\d", word) and len(word) > 3 and (found := _commit(repository, word)):
            return found
    raise CannotCompare(
        f"The studied revision “{revision}” is not in this repository. Fetch its history, name "
        "the commit with --from, or study the whole system again."
    )


def changes_between(repository: Path, start: str, end: str) -> list[Change]:
    ancestor = _git(repository, "merge-base", start, end).strip()
    if ancestor != start:
        raise CannotCompare(
            f"The studied revision {start[:10]} does not lead to {end[:10]}: the target is "
            "older, or its history was rewritten. Choose another target, or study the whole "
            "system again."
        )
    span = f"{start}..{end}"
    found: dict[str, Change] = {}
    options = ("--no-ext-diff", "--no-textconv", "-M", "-z", "--name-status")
    parts = iter(_git(repository, "diff", *options, span, "--").split("\0"))
    for status in parts:
        if not status:
            continue
        path = next(parts)
        moved = status[0] in "RC"
        change = Change(next(parts) if moved else path, _WHAT.get(status[0], "changed"))
        change.old_path = path if moved else ""
        found[change.path] = change
    log = _git(
        repository, "log", "--no-ext-diff", "--no-textconv", "--no-renames", "-z", "-m",
        "--first-parent", "--name-only", "--format=%x01%h %s", span, "--",
    )  # fmt: skip
    places = {name: change for change in found.values() for name in (change.path, change.old_path)}
    for entry in log.split("\x01")[1:]:
        title, *files = re.split(r"[\0\n]+", entry)
        for name in filter(None, files):
            if (change := places.get(name)) and title not in change.commits:
                change.commits.append(title)
    return sorted(found.values(), key=lambda change: change.path)


def _places(card: DescribedCard) -> str:
    rows = card.values.get("sources") or []
    return "\n".join(str(row.get("place", "")) for row in rows if isinstance(row, Mapping))


def _names(places: str, path: str) -> bool:
    """Whether a source is this file: by its path, or by the end of it from a folder on."""
    if not path:
        return False
    parts = path.split("/")
    options = ["/".join(parts[at:]) for at in range(max(1, len(parts) - 1))]
    return any(
        re.search(rf"(?<![\w./-]){re.escape(option)}(?![\w/-]|\.\w)", places) for option in options
    )


def match(
    cards: list[DescribedCard], changes: list[Change]
) -> tuple[dict[str, list[Change]], list[Change]]:
    """The cards that name a changed file, and the changed files no card names."""
    touched: dict[str, list[Change]] = {}
    seen: set[str] = set()
    for card in cards:
        places = _places(card)
        for change in changes:
            if _names(places, change.path) or _names(places, change.old_path):
                touched.setdefault(card.key, []).append(change)
                seen.add(change.path)
    return touched, [change for change in changes if change.path not in seen]


def report(folder: Path, repository: Path, target: str, start: str = "") -> str:
    description = read_description(read_folder(folder))
    if not description.cards:
        raise CannotCompare("There is no description in this folder. Run check_description.py")
    revision = start or str(description.manifest.get("revision", ""))
    end = _commit(repository, target)
    if not end:
        raise CannotCompare(f"The target “{target}” is not in this repository. Fetch it first.")
    begin = studied_commit(repository, revision)
    changes = changes_between(repository, begin, end)
    lines = [f"From {begin[:10]} (studied) to {end[:10]}: {len(changes)} changed files."]
    if len(changes) > MANY_FILES:
        lines.append(f"More than {MANY_FILES}: propose to study the whole system again.")
    touched, rest = match(description.cards, changes)
    titles = {card.key: card.title for card in description.cards}

    def show(change: Change) -> list[str]:
        return [f"    {change.text()}", *(f"      {commit}" for commit in change.commits[:5])]

    lines += ["", f"READ AGAIN: {len(touched)} cards name a changed file"]
    for key, found in touched.items():
        lines.append(f"  {key} ({titles[key]})")
        lines += [line for change in found for line in show(change)]
    likely = [change for change in rest if _LIKELY.search("/" + change.path)]
    other = [change for change in rest if change not in likely]
    lines += ["", f"LOOK FOR NEW CARDS: {len(likely)} files about data that no card names"]
    lines += [line for change in likely for line in show(change)]
    lines += ["", f"OTHER: {len(other)} changed files that no card names"]
    lines += [f"    {change.text()}" for change in other[:50]]
    if len(other) > 50:
        lines.append(f"    and {len(other) - 50} more")
    if not touched and not likely:
        lines += ["", "No card needs a change, unless one of the other files is about data."]
    return "\n".join(lines)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="find_changes.py", description=(__doc__ or "").split("\n")[0]
    )
    parser.add_argument("folder", type=Path)
    parser.add_argument("repository", type=Path)
    parser.add_argument("target", help="what runs in production: a tag, a commit or a branch")
    parser.add_argument("--from", dest="start", default="", help="the studied commit")
    options = parser.parse_args(arguments)
    try:
        print(report(options.folder, options.repository, options.target, options.start))
    except CannotCompare as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
