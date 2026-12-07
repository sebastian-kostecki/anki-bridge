"""The daily_phrases rules.

Candidates are phrase cards (any phrase tag) under the parent deck that are
neither new nor suspended. Cards failed in the last 7 days come first, then
cards with an interval under 21 days. At least 5 of 8 are multi-word
expressions when enough candidates exist; whole sentences do not count.

"en" never contains commas: in a sentence they are dropped, elsewhere they
separate variants and become " / ".

The rules are always relative to today. The date only seeds the order within
each group, so one date gives one list for an unchanged collection.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

# anki.collection must be imported before other anki modules.
from anki.collection import Collection, SearchNode

from . import cards
from .config import Settings
from .errors import ValidationFailed

WHY_FAILED = "pomyłka w ostatnim tygodniu"
WHY_FRESH = "świeża karta"
MAX_PHRASES = 50


@dataclass(frozen=True)
class Phrase:
    note_id: int
    en: str
    pl: str
    why: str


def without_commas(phrase: str) -> str:
    separator = " " if cards.is_sentence(phrase) else " / "
    return re.sub(r"\s*,\s*", separator, phrase).strip(" /")


def is_expression(phrase: str) -> bool:
    """A multi-word expression: not a sentence, and two or more words in its
    first variant, ignoring a leading "to" or article."""
    if cards.is_sentence(phrase):
        return False
    words = [w for w in re.split(r"[/;]", phrase)[0].split() if re.search(r"\w", w)]
    while words and words[0].casefold() in ("to", "a", "an", "the"):
        words.pop(0)
    return len(words) >= 2


def _search(col: Collection, settings: Settings, extra: str) -> set[int]:
    tags = col.group_searches(
        *(SearchNode(tag=tag) for tag in settings.phrase_tags), joiner="OR"
    )
    query = col.build_search_string(
        SearchNode(deck=settings.parent_deck), tags, "-is:suspended", "-is:new", extra
    )
    return set(col.find_notes(query))


def candidates(col: Collection, settings: Settings, seed: str) -> list[Phrase]:
    """Every eligible phrase, failed ones first, each group in seeded order."""
    cards.parent_deck_id(col, settings)  # a missing deck is an error, not "no cards"
    if not settings.phrase_tags:
        raise ValidationFailed("PHRASE_TAGS is empty")

    failed = _search(col, settings, "rated:7:1")
    fresh = _search(col, settings, "prop:ivl<21") - failed

    def seeded(note_id: int) -> bytes:
        return hashlib.sha256(f"{seed}:{note_id}".encode()).digest()

    result = []
    for group, why in ((failed, WHY_FAILED), (fresh, WHY_FRESH)):
        for note_id in sorted(group, key=seeded):
            front, back = cards.front_and_back(col.get_note(note_id), settings)
            en = without_commas(cards.english_phrase(back))
            pl = cards.native_meaning(front)
            if en and pl:
                result.append(Phrase(note_id, en, pl, why))
    return result


def select(pool: Sequence[Phrase], n: int) -> list[Phrase]:
    """Take n phrases in priority order, then enforce the share of expressions."""
    chosen = list(range(min(n, len(pool))))
    wanted = math.ceil(5 * n / 8)
    missing = wanted - sum(is_expression(pool[i].en) for i in chosen)
    if missing > 0:
        reserve = [
            i for i in range(len(chosen), len(pool)) if is_expression(pool[i].en)
        ]
        # Drop the lowest-priority sentences and single words first.
        others = [i for i in reversed(chosen) if not is_expression(pool[i].en)]
        for other, expression in list(zip(others, reserve))[:missing]:
            chosen.remove(other)
            chosen.append(expression)
    return [pool[i] for i in sorted(chosen)]


def daily_phrases(
    col: Collection,
    settings: Settings,
    date: dt.date,
    n: int = 8,
    exclude: Sequence[str] = (),
) -> list[dict]:
    if not 1 <= n <= MAX_PHRASES:
        raise ValidationFailed(f"n must be between 1 and {MAX_PHRASES}")

    seen = {cards.normalize_phrase(phrase) for phrase in exclude}
    pool = []
    for phrase in candidates(col, settings, date.isoformat()):
        key = cards.normalize_phrase(phrase.en)
        if key not in seen:
            seen.add(key)  # also drops duplicate notes
            pool.append(phrase)

    return [
        {"id": p.note_id, "en": p.en, "pl": p.pl, "why": p.why}
        for p in select(pool, n)
    ]
