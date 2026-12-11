"""The write tools: add cards, change notes, suspend, tag.

Nothing here deletes anything. Every input is checked before the first change,
so a refused call leaves the collection as it was.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.consts import QUEUE_TYPE_SUSPENDED
from anki.notes import Note
from anki.utils import ids2str

# Names, not the module: "cards" is what add_cards takes.
from .cards import (
    NewCard,
    build_card,
    check_tags,
    get_notes,
    load_notes,
    new_note,
    normalize_phrase,
    parent_deck_id,
    read_note,
    scope_cards,
)
from .config import Settings
from .errors import NotFound, ValidationFailed
from .similar import find_similar

MAX_CARDS = 50
# What Anki removes from a field when it saves a note.
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _target_deck(col: Collection, settings: Settings, deck: str) -> int:
    """The id of an existing deck that new cards may go to."""
    parent = parent_deck_id(col, settings)
    deck_id = col.decks.id_for_name(deck)
    if deck_id is None or deck_id not in col.decks.deck_and_child_ids(parent):
        raise ValidationFailed(
            f"deck must be {settings.parent_deck!r} or an existing deck below it"
        )
    # Anki would put the card in the default deck instead.
    if col.decks.is_filtered(deck_id):
        raise ValidationFailed("cards cannot be added to a filtered deck")
    return deck_id


def _phrase_pool(col: Collection, settings: Settings) -> defaultdict[str, list[int]]:
    """Notes under the parent deck by the normalized "en" they read as."""
    pool: defaultdict[str, list[int]] = defaultdict(list)
    for note_id in {note_id for _, note_id in scope_cards(col, settings)}:
        en = read_note(col.get_note(note_id), settings)["en"]
        pool[normalize_phrase(en)].append(note_id)
    return pool


def _duplicates(
    col: Collection,
    settings: Settings,
    card: NewCard,
    pool: Mapping[str, list[int]],
) -> list[dict]:
    """{id, score} of the notes that already teach the card, best first.

    A note with the same phrase scores 100.
    """
    scores = {
        match["id"]: match["score"]
        for match in find_similar(col, settings, card.sentence, card.native)
    }
    if card.phrase is not None:
        for note_id in pool.get(normalize_phrase(card.phrase), ()):
            scores[note_id] = 100.0
    return [
        {"id": note_id, "score": score}
        for note_id, score in sorted(scores.items(), key=lambda s: (-s[1], s[0]))
    ]


def add_cards(
    col: Collection, settings: Settings, deck: str, cards: Sequence[Mapping]
) -> dict:
    """Add the cards that are not in the collection yet, in the given order.

    Returns {added: [note id], skipped: [{card, similar_to: [{id, score}]}]},
    where card is the input as given. A card is also compared with the ones
    added before it in the same call.
    """
    if not 1 <= len(cards) <= MAX_CARDS:
        raise ValidationFailed(f"pass between 1 and {MAX_CARDS} cards")
    deck_id = _target_deck(col, settings, deck)

    built = []
    for index, card in enumerate(cards):
        try:
            built.append(build_card(card, settings))
        except ValidationFailed as error:
            raise ValidationFailed(f"cards[{index}]: {error}") from error
    # All of them first: a missing note type or field must not stop halfway.
    notes = [new_note(col, card) for card in built]

    pool = _phrase_pool(col, settings)
    added, skipped = [], []
    for given, card, note in zip(cards, built, notes):
        if similar_to := _duplicates(col, settings, card, pool):
            skipped.append({"card": dict(given), "similar_to": similar_to})
            continue
        col.add_note(note, deck_id)
        added.append(note.id)
        pool[normalize_phrase(card.en)].append(note.id)
    return {"added": added, "skipped": skipped}


def _field_names(note: Note, settings: Settings) -> dict[str, str]:
    """The note field behind each key that update_note takes."""
    if note.note_type()["name"] == settings.cloze_note_type:
        front, back = settings.cloze_field_text, settings.cloze_field_hint
    else:
        front, back = settings.field_front, settings.field_back
    return {"front": front, "back": back, "audio": settings.field_audio_text}


def _as_saved(value: str) -> str:
    """The value as Anki stores it, so that what is checked is what is saved."""
    return unicodedata.normalize("NFC", _CONTROL_CHARACTERS.sub("", value))


def update_note(
    col: Collection, settings: Settings, note_id: int, fields: Mapping[str, str]
) -> dict:
    """Replace the raw content of front, back and/or audio text.

    For a cloze note, front is the cloze text and back the hint. The note must
    still read to an "en" and a "pl" afterwards, otherwise nothing is saved.
    The audio file field is never touched.

    Returns the note as get_notes does, plus audio_outdated: true when the
    audio text changed, or when front or back changed and no audio was passed.
    """
    given = {key: value for key, value in fields.items() if value is not None}
    if (
        not given
        or not set(given) <= {"front", "back", "audio"}
        or not all(isinstance(value, str) for value in given.values())
    ):
        raise ValidationFailed("fields takes front, back and audio, each a text")

    note = load_notes(col, [note_id])[0]
    names = _field_names(note, settings)
    changed = set()
    for key, value in given.items():
        name = names[key]
        if name not in note.keys():
            raise NotFound(
                f"field {name!r} does not exist in note type "
                f"{note.note_type()['name']!r}"
            )
        if value != note[name] and (saved := _as_saved(value)) != note[name]:
            note[name] = saved
            changed.add(key)

    if changed:
        read = read_note(note, settings)
        if empty := [name for name in ("en", "pl") if not read[name]]:
            raise ValidationFailed(
                f"the note would no longer read: {' and '.join(empty)} would be empty"
            )
        col.update_note(note)

    outdated = "audio" in changed or ("audio" not in given and bool(changed))
    return {**get_notes(col, [note_id])[0], "audio_outdated": outdated}


def _unique_ids(col: Collection, note_ids: Sequence[int]) -> list[int]:
    """The ids without repeats, checked as get_notes checks them."""
    return list(dict.fromkeys(note.id for note in load_notes(col, note_ids)))


def suspend(col: Collection, note_ids: Sequence[int]) -> dict:
    """Suspend every card of the notes. Returns {notes, cards_changed}."""
    ids = _unique_ids(col, note_ids)
    return {"notes": len(ids), "cards_changed": col.sched.suspend_notes(ids).count}


def unsuspend(col: Collection, note_ids: Sequence[int]) -> dict:
    """Unsuspend every card of the notes. Returns {notes, cards_changed}."""
    ids = _unique_ids(col, note_ids)
    # Suspended cards only: the call underneath would unbury buried ones too.
    suspended = col.db.list(
        f"select id from cards where nid in {ids2str(ids)} and queue = ?",
        QUEUE_TYPE_SUSPENDED,
    )
    if suspended:
        col.sched.unsuspend_cards(suspended)
    return {"notes": len(ids), "cards_changed": len(suspended)}


def add_tags(col: Collection, note_ids: Sequence[int], tags: Sequence[str]) -> dict:
    """Add the tags to the notes. Returns {notes_changed}."""
    joined = " ".join(check_tags(tags))
    ids = _unique_ids(col, note_ids)
    return {"notes_changed": col.tags.bulk_add(ids, joined).count}


def remove_tags(col: Collection, note_ids: Sequence[int], tags: Sequence[str]) -> dict:
    """Remove the tags, and their subtags (tag::sub), from the notes.

    Returns {notes_changed}.
    """
    joined = " ".join(check_tags(tags))
    ids = _unique_ids(col, note_ids)
    return {"notes_changed": col.tags.bulk_remove(ids, joined).count}
