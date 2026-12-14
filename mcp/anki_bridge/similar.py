"""find_similar: fuzzy match of a phrase against the notes of the parent deck.

New and suspended cards count too: they can still be duplicates.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.notes import Note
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


def _query(
    settings: Settings, text: str, native: str | None, threshold: float | None
) -> tuple[float, list[str], list[str]]:
    """The checked input of a comparison: threshold, English and native variants."""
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
    return threshold, wanted, _native(native) if native else []


@dataclass(frozen=True)
class _Entry:
    """What one comparison needs of a note."""

    note_id: int
    front: str
    back: str
    english: list[str]
    native: list[str]


class Pool:
    """Notes to compare with, each read and normalized once, when it is added."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._entries: list[_Entry] = []

    def add(self, note: Note) -> None:
        front, back = cards.front_and_back(note, self._settings)
        if note.note_type()["name"] == self._settings.cloze_note_type:
            read = cards.read_note(note, self._settings)
            sentence, meaning = read["en"], read["pl"]
        else:
            # Not read_note: it prefers a key phrase over the sentence.
            sentence = cards.english_phrase(back)
            meaning = cards.native_meaning(front)
        self._entries.append(
            _Entry(
                note_id=note.id,
                front=cards.html_to_text(front),
                back=cards.html_to_text(back),
                english=_english(sentence),
                native=_native(meaning),
            )
        )

    def matches(
        self, text: str, native: str | None = None, threshold: float | None = None
    ) -> list[dict]:
        """Best matches first. The score (0-100) is the higher of the two languages."""
        threshold, wanted, wanted_native = _query(
            self._settings, text, native, threshold
        )
        matches = []
        for entry in self._entries:
            score = _score(wanted, entry.english)
            if wanted_native:
                score = max(score, _score(wanted_native, entry.native))
            if score >= threshold:
                matches.append(
                    {
                        "id": entry.note_id,
                        "front": entry.front,
                        "back": entry.back,
                        "score": round(score, 1),
                    }
                )
        matches.sort(key=lambda match: (-match["score"], match["id"]))
        return matches[:MAX_MATCHES]


def scope_notes(col: Collection, settings: Settings) -> Iterator[Note]:
    """Every note under the parent deck, in note-id order."""
    for note_id in sorted({note_id for _, note_id in cards.scope_cards(col, settings)}):
        yield col.get_note(note_id)


def build_pool(col: Collection, settings: Settings) -> Pool:
    """A pool of every note under the parent deck."""
    pool = Pool(settings)
    for note in scope_notes(col, settings):
        pool.add(note)
    return pool


def find_similar(
    col: Collection,
    settings: Settings,
    text: str,
    native: str | None = None,
    threshold: float | None = None,
) -> list[dict]:
    """Best matches first. The score (0-100) is the higher of the two languages."""
    # Before the notes are read: a refused input costs nothing.
    _query(settings, text, native, threshold)
    return build_pool(col, settings).matches(text, native, threshold)
