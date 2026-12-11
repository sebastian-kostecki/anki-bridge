"""find_similar: fuzzy match of a phrase against the notes of the parent deck.

New and suspended cards count too: they can still be duplicates.
"""

from __future__ import annotations

import re

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from rapidfuzz import fuzz

from . import cards
from .cards import MAX_TEXT
from .config import Settings
from .errors import ValidationFailed

MAX_MATCHES = 20


def _variants(phrase: str, separators: str) -> list[str]:
    """The whole phrase and each alternative in it. Sentences stay whole."""
    parts = [phrase]
    if not cards.is_sentence(phrase):
        parts += re.split(f"[{separators}]", phrase)
    return [normalized for part in parts if (normalized := cards.normalize_phrase(part))]


def _english(phrase: str) -> list[str]:
    return _variants(phrase, "/,;")


def _native(meaning: str) -> list[str]:
    return _variants(meaning, "/")


def _score(wanted: list[str], found: list[str]) -> float:
    return max(
        (fuzz.token_sort_ratio(a, b) for a in wanted for b in found), default=0.0
    )


def find_similar(
    col: Collection,
    settings: Settings,
    text: str,
    native: str | None = None,
    threshold: float | None = None,
) -> list[dict]:
    """Best matches first. The score (0-100) is the higher of the two languages."""
    if threshold is None:
        threshold = settings.similarity_threshold
    if not 0 <= threshold <= 100:
        raise ValidationFailed("threshold must be between 0 and 100")
    # Every variant is compared with every note while the collection is locked.
    if len(text) > MAX_TEXT or len(native or "") > MAX_TEXT:
        raise ValidationFailed(f"text and native take at most {MAX_TEXT} characters")
    wanted = _english(text)
    if not wanted:
        raise ValidationFailed("text is empty")
    wanted_native = _native(native) if native else []

    matches = []
    for note_id in sorted({note_id for _, note_id in cards.scope_cards(col, settings)}):
        note = col.get_note(note_id)
        front, back = cards.front_and_back(note, settings)
        if note.note_type()["name"] == settings.cloze_note_type:
            read = cards.read_note(note, settings)
            sentence, meaning = read["en"], read["pl"]
        else:
            # Not read_note: it prefers a key phrase over the sentence.
            sentence = cards.english_phrase(back)
            meaning = cards.native_meaning(front)
        score = _score(wanted, _english(sentence))
        if wanted_native:
            score = max(score, _score(wanted_native, _native(meaning)))
        if score >= threshold:
            matches.append(
                {
                    "id": note_id,
                    "front": cards.html_to_text(front),
                    "back": cards.html_to_text(back),
                    "score": round(score, 1),
                }
            )
    matches.sort(key=lambda match: (-match["score"], match["id"]))
    return matches[:MAX_MATCHES]
