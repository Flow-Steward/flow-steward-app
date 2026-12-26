"""The text returned with a hit: the passage and its neighbours, within a budget."""

from __future__ import annotations

from collections.abc import Sequence

from core.application.knowledge_base.models import DEFAULT_CONTEXT_CHARS
from core.application.knowledge_base.storage import Row

#: Enough to answer from, small enough for eight results in one reply.
CONTEXT_BUDGET = DEFAULT_CONTEXT_CHARS


def passage_with_neighbours(
    passages: Sequence[Row], ordinal: int, *, budget: int = CONTEXT_BUDGET
) -> dict[str, object]:
    """Grow from the hit in both directions while whole passages fit.

    All passages are of one published revision of one card, so the access check of the
    card covers every one of them.
    """
    if not passages:
        return {"heading": "", "text": "", "complete": True}
    # The card may have been published again, shorter, since the hit was found.
    index = ordinal if ordinal < len(passages) else 0
    first = last = index
    size = len(passages[index]["body"])
    growing = True
    while growing:
        growing = False
        for step in (last + 1, first - 1):
            if 0 <= step < len(passages) and not first <= step <= last:
                extra = len(passages[step]["body"]) + 2
                # Include the heading inserted between sections in the returned text.
                right = max(first, step)
                if (
                    passages[right]["heading"]
                    and passages[right]["heading"] != passages[right - 1]["heading"]
                ):
                    extra += len(passages[right]["heading"]) + 2
                if size + extra <= budget:
                    size += extra
                    first, last = min(first, step), max(last, step)
                    growing = True
    parts = []
    heading = None
    for row in passages[first : last + 1]:
        if row["heading"] and row["heading"] != heading and row is not passages[first]:
            parts.append(row["heading"])
        heading = row["heading"]
        parts.append(row["body"])
    return {
        "heading": passages[first]["heading"],
        "text": "\n\n".join(parts),
        "complete": first == 0 and last == len(passages) - 1,
    }


__all__ = ["CONTEXT_BUDGET", "passage_with_neighbours"]
