# ruff: noqa: RUF001 -- word lists in other alphabets
"""Which words of a question count (ADR 0086 §10).

PostgreSQL's dictionaries drop the small words of most languages. It ships no such list
for the languages below, so a question such as "ar galima su šunimi" would match every
text with "ar" and "su" in it.
"""

from __future__ import annotations

import re

MAX_QUERY = 500
MAX_WORDS = 24

_WORD = re.compile(r"[^\W_]+(?:[-./'’][^\W_]+)*")


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


#: A single letter is a small word in all of them and is not listed.
STOP_WORDS: dict[str, frozenset[str]] = {
    "lt": _words(
        """
        ar arba aš bei bet būti buvo dar dėl esu gali galima galiu gal iki ir iš jei jeigu jis
        jo jos jų kad kai kaip kas kiek kieno ko kodėl koks kokia kokie kokios kokį kokią kur
        kuri kurie kurios kuris man mano mes mums mūsų ne nei nes net nuo pas per po prie prieš
        su ta tai taip tas tie to tos tu turi už yra jūs jūsų jums
        """
    ),
    "ro": _words(
        """
        ai am ale au ca care ce cu cum da de din este eu fi face în la mai nu pe pentru poate
        pot sau se si și sunt un unde unui
        """
    ),
    "pl": _words(
        """
        ale bo czy co dla do gdzie ile jak jest kto kiedy lub ma mam mogę można na nie od po
        się są to we za ze
        """
    ),
    "lv": _words(
        "ar bet cik es ir jā kā kad kas kur kāds kāda mēs nav no pa par pie tas un uz vai var"
    ),
    "et": _words("aga ei ja kas kes kui kuidas kus ma me mis on või see ta"),
    "cs": _words("ale co do jak je jsem kde kdo kdy kolik na nebo po se to za že"),
    "uk": _words(
        """
        або але від де для до за ким коли ми можна на не ні по про та ти то хто це чи що як
        який яка які
        """
    ),
}


def query_words(query: str) -> list[str]:
    """The distinct words of a question, in order; codes such as QZ-7731 stay whole."""
    seen: dict[str, None] = {}
    for word in _WORD.findall(query[:MAX_QUERY]):
        seen.setdefault(word.casefold())
    return list(seen)[:MAX_WORDS]


def is_stop_word(language: str, word: str) -> bool:
    words = STOP_WORDS.get(language)
    return words is not None and (word in words or (len(word) == 1 and word.isalpha()))


__all__ = ["MAX_QUERY", "STOP_WORDS", "is_stop_word", "query_words"]
