"""The daily_phrases rules.

Candidates are notes of the basic note type with any phrase tag under the parent
deck, neither new nor suspended. They fall into three groups, in priority order:
failed in the last 7 days, fresh (interval under MATURE_IVL days) and passive
(mature, without ACTIVE_TAG). PASSIVE_N places are kept for passive phrases. At
least 5 of 8 are multi-word expressions when enough candidates exist; whole
sentences do not count.

"en" has no commas or semicolons: in a sentence they are dropped, elsewhere they
separate variants and become " / ".

The groups are always relative to today. The date only seeds the order within
each group, so one date gives one list for an unchanged collection.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

# anki.collection must be imported before other anki modules.
from anki.collection import Collection, SearchNode

from . import cards
from .config import Settings
from .errors import NotFound, ValidationFailed

WHY_FAILED = "failed"
WHY_FRESH = "fresh"
WHY_PASSIVE = "passive"
MAX_PHRASES = 50


@dataclass(frozen=True)
class Phrase:
    note_id: int
    en: str
    pl: str
    why: str


def without_separators(phrase: str) -> str:
    """Drop commas and semicolons in a sentence; between variants use " / "."""
    separator = " " if cards.is_sentence(phrase) else " / "
    return re.sub(r"\s*[,;]\s*", separator, phrase).strip(" /")


def is_expression(phrase: str) -> bool:
    """A multi-word expression: not a sentence, and two or more words in its
    first variant, ignoring a leading "to" or article."""
    if cards.is_sentence(phrase):
        return False
    words = [w for w in re.split(r"[/;]", phrase)[0].split() if re.search(r"\w", w)]
    while words and words[0].casefold() in ("to", "a", "an", "the"):
        words.pop(0)
    return len(words) >= 2


def _tagged(col: Collection, settings: Settings, *terms) -> set[int]:
    """Studied, not suspended notes with a phrase tag under the parent deck."""
    tags = col.group_searches(
        *(SearchNode(tag=tag) for tag in settings.phrase_tags), joiner="OR"
    )
    query = col.build_search_string(
        SearchNode(deck=settings.parent_deck), tags, "-is:suspended", "-is:new", *terms
    )
    return set(col.find_notes(query))


def _search(col: Collection, settings: Settings, extra: str) -> set[int]:
    return _tagged(col, settings, SearchNode(note=settings.note_type), extra)


def skipped_by_note_type(col: Collection, settings: Settings) -> dict[str, int]:
    """How many notes only the note type keeps out, per note type name."""
    basic = SearchNode(note=settings.note_type)
    skipped = _tagged(col, settings) - _tagged(col, settings, basic)
    names = (col.get_note(note_id).note_type()["name"] for note_id in skipped)
    return dict(sorted(Counter(names).items()))


def candidates(col: Collection, settings: Settings, seed: str) -> list[Phrase]:
    """Every eligible phrase, group by group, each group in seeded order."""
    cards.parent_deck_id(col, settings)  # a missing deck is an error, not "no cards"
    if not settings.phrase_tags:
        raise ValidationFailed("PHRASE_TAGS is empty")
    if col.models.by_name(settings.note_type) is None:
        raise NotFound(f"note type {settings.note_type!r} does not exist")

    failed = _search(col, settings, "rated:7:1")
    fresh = _search(col, settings, f"prop:ivl<{settings.mature_ivl}") - failed
    passive = set()
    if settings.passive_n:
        active = col.build_search_string(SearchNode(tag=settings.active_tag))
        mature = f"prop:ivl>={settings.mature_ivl} -({active})"
        passive = _search(col, settings, mature) - failed - fresh

    def seeded(note_id: int) -> bytes:
        return hashlib.sha256(f"{seed}:{note_id}".encode()).digest()

    result = []
    groups = ((failed, WHY_FAILED), (fresh, WHY_FRESH), (passive, WHY_PASSIVE))
    for group, why in groups:
        for note_id in sorted(group, key=seeded):
            read = cards.read_note(col.get_note(note_id), settings)
            en, pl = without_separators(read["en"]), read["pl"]
            if en and pl:
                result.append(Phrase(note_id, en, pl, why))
    return result


def select(pool: Sequence[Phrase], n: int, *, passive_n: int) -> list[Phrase]:
    """Choose n phrases from a pool in priority order.

    Up to passive_n places go to passive phrases, the rest to the others; places
    the others cannot fill go to more passive ones. Then expressions are swapped
    in until they are 5 of 8, keeping the passive places.
    """
    passive = [i for i, p in enumerate(pool) if p.why == WHY_PASSIVE]
    others = [i for i, p in enumerate(pool) if p.why != WHY_PASSIVE]
    floor = min(passive_n, n, len(passive))
    chosen = set(passive[:floor] + others[: n - floor])
    chosen.update(passive[floor : floor + n - len(chosen)])

    expressions = {i for i, p in enumerate(pool) if is_expression(p.en)}
    wanted = math.ceil(5 * n / 8)
    for newcomer in sorted(expressions - chosen):
        if len(chosen & expressions) >= wanted:
            break
        spare_passive = len(chosen.intersection(passive)) > floor
        replaceable = [
            i
            for i in chosen - expressions
            if pool[i].why != WHY_PASSIVE
            or pool[newcomer].why == WHY_PASSIVE
            or spare_passive
        ]
        if replaceable:
            chosen.remove(max(replaceable))  # the lowest priority
            chosen.add(newcomer)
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
        for p in select(pool, n, passive_n=settings.passive_n)
    ]
