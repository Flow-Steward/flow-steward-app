"""An invented building materials catalogue of any size beside a few company rules.

The vectors are artificial: every word has its own fixed direction, and a text points
where its words do, the title most of all. Texts about one thing are near each other, as
with a real model; how well a real model understands a question is not shown here.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Iterator, Sequence
from functools import lru_cache
from itertools import product

from core.application.settings.embedding_repository import EMBEDDING_DIMENSIONS

#: (category, product, what it is for)
GOODS = (
    ("Paints / Metal", "metal paint", "gates, railings and garden furniture"),
    ("Paints / Wood", "wood stain", "fences, decking and garden sheds"),
    ("Paints / Walls", "wall paint", "living rooms, bedrooms and halls"),
    ("Paints / Facade", "facade paint", "plastered and concrete outside walls"),
    ("Mixes / Plaster", "gypsum plaster", "smoothing walls in dry rooms"),
    ("Mixes / Adhesive", "tile adhesive", "ceramic tiles on floors and walls"),
    ("Mixes / Cement", "cement mortar", "bricklaying and small repairs"),
    ("Fixings / Screws", "wood screw", "joining timber and chipboard"),
    ("Fixings / Anchors", "wall anchor", "heavy loads in concrete and brick"),
    ("Fixings / Nails", "roofing nail", "felt and shingles on roofs"),
    ("Timber / Boards", "pine board", "shelves, cladding and floors"),
    ("Timber / Battens", "spruce batten", "frames, roofs and partition walls"),
    ("Tools / Brushes", "flat brush", "painting edges and narrow parts"),
    ("Tools / Rollers", "paint roller", "painting large even surfaces"),
    ("Insulation / Wool", "mineral wool", "attics, floors and partition walls"),
    ("Insulation / Foam", "mounting foam", "gaps around windows and doors"),
    ("Plumbing / Pipes", "copper pipe", "hot and cold water in houses"),
    ("Plumbing / Valves", "ball valve", "closing the water in one turn"),
    ("Electrical / Cables", "copper cable", "sockets and lights in dry rooms"),
    ("Electrical / Sockets", "wall socket", "kitchens, halls and offices"),
)
MAKERS = tuple(f"{a}{b}" for a, b in product(("Nor", "Bal", "Vel", "Tar", "Ost"), ("dex", "mira", "tek", "lund")))  # fmt: skip
COLOURS = ("white", "black", "grey", "green", "brown", "red", "blue", "clear", "beige", "yellow")
SIZES = ("small", "medium", "large", "trade")
TAGS = ("indoor", "outdoor", "new", "sale", "frost-proof", "fast drying")

#: What the company's own rules say; each is asked about in the words of its question.
RULES = (
    ("Returns of opened paint", "Opened paint cannot be returned. Unopened cans of paint are taken back within 14 days with the receipt.", "can a customer return opened paint"),
    ("Delivery of heavy goods", "Cement, plaster and boards over 500 kg are delivered with a crane lorry. The delivery costs 60 EUR and is booked two days ahead.", "how is heavy cement delivered"),
    ("Discount for tradespeople", "Tradespeople with a contract get 10 percent off paints and mixes. The discount is not added to sale prices.", "what discount do tradespeople get on paint"),
    ("Mixing paint colours", "A colour is mixed at the counter in ten minutes. Mixed paint cannot be exchanged, so the customer signs for the sample first.", "how do we mix paint colours at the counter"),
    ("Cutting boards to size", "Boards are cut to size for free up to five cuts. Each further cut costs 1 EUR.", "do we cut boards to size for free"),
)  # fmt: skip


def rule_cards(count: int = 50) -> list[dict]:
    """The rules asked about, and enough others to make a base of them."""
    others = [
        {
            "card_key": f"rule-{number}",
            "title": f"House rule {number}",
            "description": f"Rule {number} for the staff room, the rota and the keys of shop {number}.",
        }
        for number in range(len(RULES), count)
    ]
    asked = [
        {"card_key": f"rule-{number}", "title": title, "description": text}
        for number, (title, text, _question) in enumerate(RULES)
    ]
    return asked + others


def goods(count: int) -> Iterator[dict]:
    """Lines of a file of cards, the same ones every time."""
    for number in range(count):
        category, name, purpose = GOODS[number % len(GOODS)]
        step = number // len(GOODS)
        maker, colour = MAKERS[step % len(MAKERS)], COLOURS[(step // len(MAKERS)) % len(COLOURS)]
        size = SIZES[number % 7 % len(SIZES)]
        yield {
            "title": f"{maker} {name} {colour}, {size} pack {number}",
            "description": (
                f"{name.capitalize()} by {maker} for {purpose}. Colour: {colour}. Sold in a {size} "
                f"pack, enough for about {number % 40 + 2} square metres. Store it dry, between 5 "
                "and 30 degrees, and use it within two years after the pack was opened."
            ),
            "categories": [category],
            "tags": [TAGS[number % len(TAGS)], f"maker {maker.lower()}"],
            "fields": {"code": f"{number:07d}", "price": round(number % 900 * 0.37 + 1, 2)},
        }


FIELDS = [
    {"label": "Code", "key": "code", "kind": "text", "import_key": True, "filter": True},
    {"label": "Price", "key": "price", "kind": "number", "filter": True, "sort": True},
]


def _random(word: str) -> list[float]:
    gauss = random.Random(word).gauss
    return [gauss(0.0, 1.0) for _ in range(EMBEDDING_DIMENSIONS)]


_direction = lru_cache(maxsize=5_000)(_random)


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


_SMALL = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "at",
        "by",
        "can",
        "do",
        "for",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "the",
        "to",
        "we",
        "what",
        "with",
    ]
)


def _words(text: str) -> set[str]:
    return {_stem(word) for word in re.findall(r"[a-z]+", text.lower())} - _SMALL


def embed(texts: Sequence[str]) -> list[list[float]]:
    vectors = []
    for text in texts:
        title, _line, rest = text.partition("\n")
        # The title counts three times; a little noise keeps equal texts apart.
        parts = [_direction(word) for word in sorted(_words(title))] * 3
        parts += [_direction(word) for word in sorted(_words(rest))]
        parts.append([value / 2 for value in _random(text)])
        total = [sum(values) for values in zip(*parts, strict=True)]
        length = math.sqrt(sum(value * value for value in total))
        vectors.append([value / length for value in total])
    return vectors
