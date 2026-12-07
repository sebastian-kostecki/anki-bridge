"""The daily_phrases rules.

Candidates are notes of the basic note type with any phrase tag under the parent
deck, neither new nor suspended. They fall into three groups:

- failed: failed in the last 7 days, and the newest answer is not Again;
- fresh: interval from FRESH_MIN_IVL to under MATURE_IVL days, not failed in
  the last 7 days;
- passive: mature, without ACTIVE_TAG, not failed in the last 7 days.

A note whose "en" is a whole sentence is in no group. Each group has its own
places (PASSIVE_N, FRESH_N, FAILED_N; 0 turns it off). At least 5 of 8 are
multi-word expressions when each group has enough of them.

"en" has no commas or semicolons: they separate variants and become " / ".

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
from anki.utils import ids2str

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
    """Replace the commas and semicolons between variants with " / "."""
    return re.sub(r"\s*[,;]\s*", " / ", phrase).strip(" /")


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


def _last_answer_again(col: Collection, note_ids: set[int]) -> set[int]:
    """The notes whose newest answer, on any of their cards, was Again."""
    rows = col.db.execute(
        "select c.nid, r.ease from revlog r join cards c on c.id = r.cid "
        f"where c.nid in {ids2str(note_ids)} and r.ease between 1 and 4 "
        "order by r.id"
    )
    newest = dict(rows)  # later rows win
    return {note_id for note_id, ease in newest.items() if ease == 1}


def _groups(col: Collection, settings: Settings) -> tuple[dict, set[int]]:
    """({why: note ids}, recently failed notes whose newest answer is Again).

    A group with no places is empty. Sentences are still in.
    """
    cards.parent_deck_id(col, settings)  # a missing deck is an error, not "no cards"
    if not settings.phrase_tags:
        raise ValidationFailed("PHRASE_TAGS is empty")
    if col.models.by_name(settings.note_type) is None:
        raise NotFound(f"note type {settings.note_type!r} does not exist")

    recent = _search(col, settings, "rated:7:1")
    again = _last_answer_again(col, recent)
    young = f"prop:ivl>={settings.fresh_min_ivl} prop:ivl<{settings.mature_ivl}"
    fresh = _search(col, settings, young) - recent
    active = col.build_search_string(SearchNode(tag=settings.active_tag))
    mature = f"prop:ivl>={settings.mature_ivl} -({active})"
    passive = _search(col, settings, mature) - recent - fresh

    groups = {
        WHY_FAILED: recent - again if settings.failed_n else set(),
        WHY_FRESH: fresh if settings.fresh_n else set(),
        WHY_PASSIVE: passive if settings.passive_n else set(),
    }
    return groups, again


def _phrase(col: Collection, settings: Settings, note_id: int, why: str) -> Phrase:
    read = cards.read_note(col.get_note(note_id), settings)
    return Phrase(note_id, without_separators(read["en"]), read["pl"], why)


def candidates(col: Collection, settings: Settings, seed: str) -> list[Phrase]:
    """Every eligible phrase, group by group, each group in seeded order."""

    def seeded(note_id: int) -> bytes:
        return hashlib.sha256(f"{seed}:{note_id}".encode()).digest()

    result = []
    groups, _ = _groups(col, settings)
    for why, group in groups.items():
        for note_id in sorted(group, key=seeded):
            phrase = _phrase(col, settings, note_id, why)
            if phrase.en and phrase.pl and not cards.is_sentence(phrase.en):
                result.append(phrase)
    return result


def left_out(col: Collection, settings: Settings) -> dict[str, int]:
    """How many notes are out as sentences, and how many because they were
    failed in the last 7 days and the newest answer is still Again."""
    groups, again = _groups(col, settings)
    sentences = sum(
        cards.is_sentence(_phrase(col, settings, note_id, why).en)
        for why, group in groups.items()
        for note_id in group
    )
    return {"sentence": sentences, "failed_again": len(again)}


def select(
    pool: Sequence[Phrase], n: int, *, passive_n: int, fresh_n: int, failed_n: int
) -> list[Phrase]:
    """Choose up to n phrases from a pool in seeded order.

    Places are filled passive, fresh, failed, up to each group's count; spare
    places then go to more passive, then more fresh. Within a group, words give
    way to expressions until those are 5 of 8. The result is ordered failed,
    fresh, passive.
    """
    places = {WHY_PASSIVE: passive_n, WHY_FRESH: fresh_n, WHY_FAILED: failed_n}
    groups = {why: [i for i, p in enumerate(pool) if p.why == why] for why in places}

    counts, free = {}, n
    for why, size in places.items():
        counts[why] = min(size, len(groups[why]), free)
        free -= counts[why]
    for why in (WHY_PASSIVE, WHY_FRESH):
        if places[why]:
            more = min(free, len(groups[why]) - counts[why])
            counts[why] += more
            free -= more
    chosen = {why: set(group[: counts[why]]) for why, group in groups.items()}

    expressions = {i for i, p in enumerate(pool) if is_expression(p.en)}
    present = sum(len(group & expressions) for group in chosen.values())
    missing = math.ceil(5 * n / 8) - present
    order = (WHY_FAILED, WHY_FRESH, WHY_PASSIVE)
    for why in order:  # the group filled last gives way first
        words = sorted(chosen[why] - expressions, reverse=True)
        spare = [i for i in groups[why][counts[why] :] if i in expressions]
        for word, newcomer in zip(words, spare):
            if missing <= 0:
                break
            chosen[why].remove(word)
            chosen[why].add(newcomer)
            missing -= 1
    return [pool[i] for why in order for i in sorted(chosen[why])]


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
        for p in select(
            pool,
            n,
            passive_n=settings.passive_n,
            fresh_n=settings.fresh_n,
            failed_n=settings.failed_n,
        )
    ]
