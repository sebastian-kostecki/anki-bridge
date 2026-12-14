"""The write tools: add cards, change notes, suspend, tag, record audio.

Nothing here deletes anything. Every input is checked before the first change,
so a refused call leaves the collection as it was. A recording that fails is
reported per note and takes nothing else back.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Mapping, MutableSet, Sequence
from collections.abc import Set as AbstractSet

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.consts import QUEUE_TYPE_SUSPENDED
from anki.errors import InvalidInput, SearchError
from anki.notes import Note
from anki.utils import ids2str

from . import audio

# Names, not the module: "cards" is what add_cards takes.
from .cards import (
    NewCard,
    build_card,
    check_tags,
    cloze_gaps,
    get_notes,
    load_notes,
    media_references,
    new_note,
    normalize_phrase,
    parent_deck_id,
    read_note,
    scope_cards,
    scope_notes,
)
from .config import Settings
from .errors import NotFound, ValidationFailed
from .similar import Pool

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


def _add_phrase(
    phrases: defaultdict[str, list[int]], settings: Settings, note: Note
) -> None:
    """File the note under the normalized "en" it reads as."""
    phrases[normalize_phrase(read_note(note, settings)["en"])].append(note.id)


def _pools(
    col: Collection, settings: Settings
) -> tuple[Pool, defaultdict[str, list[int]]]:
    """The notes under the parent deck, each read once: as a pool for the fuzzy
    comparison, and by their phrase."""
    comparison = Pool(settings)
    phrases: defaultdict[str, list[int]] = defaultdict(list)
    for note in scope_notes(col, settings):
        comparison.add(note)
        _add_phrase(phrases, settings, note)
    return comparison, phrases


def _duplicates(
    card: NewCard, comparison: Pool, phrases: Mapping[str, list[int]]
) -> list[dict]:
    """{id, score} of the notes that already teach the card, best first.

    A note with the same phrase scores 100.
    """
    scores = {
        match["id"]: match["score"]
        for match in comparison.matches(card.sentence, card.native)
    }
    if card.phrase is not None:
        for note_id in phrases.get(normalize_phrase(card.phrase), ()):
            scores[note_id] = 100.0
    return [
        {"id": note_id, "score": score}
        for note_id, score in sorted(scores.items(), key=lambda s: (-s[1], s[0]))
    ]


def add_cards(
    col: Collection,
    settings: Settings,
    deck: str,
    cards: Sequence[Mapping],
    *,
    tts: audio.TextToSpeech | None = None,
    record_audio: bool = False,
    sync: Callable[[], object] | None = None,
    rejected: MutableSet[int] | None = None,
) -> dict:
    """Add the cards that are not in the collection yet, in the given order.

    Returns {added: [note id], skipped: [{card, similar_to: [{id, score}]}]},
    where card is the input as given. A card is also compared with the ones
    added before it in the same call.

    With record_audio, the first max_audio_per_call new notes are recorded and
    the result also has audio: {recorded, failed, remaining}. Call it then in a
    session(media=True), with the working copy's resync as sync (see
    audio.record): the new notes are uploaded before their audio file field is
    set. Without a tts client nothing is added. rejected is updated as
    audio.record does.
    """
    if record_audio and tts is None:
        raise ValidationFailed(audio.NOT_CONFIGURED)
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

    comparison, phrases = _pools(col, settings)
    added, skipped = [], []
    for given, card, note in zip(cards, built, notes):
        if similar_to := _duplicates(card, comparison, phrases):
            skipped.append({"card": dict(given), "similar_to": similar_to})
            continue
        col.add_note(note, deck_id)
        added.append(note.id)
        # As Anki saved it, which is how a later call would read it.
        saved = col.get_note(note.id)
        comparison.add(saved)
        _add_phrase(phrases, settings, saved)
    result = {"added": added, "skipped": skipped}

    if record_audio:
        batch = added[: settings.max_audio_per_call]
        outcome = audio.record(col, settings, tts, batch, sync, rejected)
        result["audio"] = {
            "recorded": outcome["recorded"],
            "failed": outcome["failed"],
            "remaining": len(added) - len(batch),
        }
    return result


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


def _check_gaps(
    col: Collection, note_type: dict, field: str, before: str, after: str
) -> None:
    """Refuse a new cloze text that would leave a card with nothing to ask."""
    numbers, _ = cloze_gaps(col, note_type, field, before)
    _, filled = cloze_gaps(col, note_type, field, after)
    # A text that had no gap still needs one.
    if missing := sorted(numbers - filled) or ([] if filled else [1]):
        gaps = " and ".join(f"{{{{c{number}::...}}}}" for number in missing)
        raise ValidationFailed(f"the cloze text lacks {gaps} with something in it")


def _check_media(key: str, before: str, after: str) -> None:
    """Refuse a new value without a media file that the old one referred to."""
    kept = set(media_references(after))
    for name in media_references(before):
        if name not in kept:
            raise ValidationFailed(
                f"{key} would lose {name}: keep the reference, or remove it in Anki"
            )


def update_note(
    col: Collection, settings: Settings, note_id: int, fields: Mapping[str, str]
) -> dict:
    """Replace the raw content of front, back and/or audio text.

    For a cloze note, front is the cloze text and back the hint. The note must
    still read to an "en" and a "pl" afterwards, and a new cloze text must keep
    every gap number the old one had, with at least one gap in any case, and a
    new value must keep every media reference its field had; otherwise nothing
    is saved. The audio file field is never touched.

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
    before = dict(note.items())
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
        note_type = note.note_type()
        if "front" in changed and note_type["name"] == settings.cloze_note_type:
            field = names["front"]
            _check_gaps(col, note_type, field, before[field], note[field])
        for key in given:
            if key in changed:
                _check_media(key, before[names[key]], note[names[key]])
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


def _unrecorded(
    col: Collection,
    settings: Settings,
    query: str | None,
    rejected: AbstractSet[int],
) -> list[int]:
    """Notes of the two note types under the parent deck that can be recorded.

    They have no recording and have audio text. Oldest first, in three groups:
    those not known to fail, then those in rejected, then those with a text over
    the cap. The last cost no request and must not keep a rejected note, which
    may have been fixed, from being tried again.
    """
    note_ids = {note_id for _, note_id in scope_cards(col, settings)}
    # Intersected here, so that no query can widen the selection.
    if query is not None:
        try:
            note_ids &= set(col.find_notes(query))
        except (SearchError, InvalidInput) as error:
            raise ValidationFailed(f"invalid search query: {error}") from error

    types = (settings.note_type, settings.cloze_note_type)
    field = settings.field_audio_file
    order = []  # (group, note id)
    for note in map(col.get_note, note_ids):
        if (
            note.note_type()["name"] in types
            and field in note.keys()
            and not note[field].strip()
            and (text := audio.audio_text(note, settings))
        ):
            too_long = len(text) > audio.MAX_AUDIO_TEXT
            group = 2 if too_long else int(note.id in rejected)
            order.append((group, note.id))
    return [note_id for _, note_id in sorted(order)]


def record_audio(
    col: Collection,
    settings: Settings,
    tts: audio.TextToSpeech | None,
    note_ids: Sequence[int] | None = None,
    query: str | None = None,
    dry_run: bool = False,
    sync: Callable[[], object] | None = None,
    rejected: MutableSet[int] | None = None,
) -> dict:
    """Record at most max_audio_per_call notes.

    Without note_ids: the notes under the parent deck that have no recording
    and have audio text, narrowed by query; those known to fail go last (see
    _unrecorded). note_ids are taken as given, also when recorded already.
    rejected holds the ids of notes whose input was rejected before; it is
    updated as audio.record does.

    Returns {recorded, skipped, failed, remaining}, remaining counting the
    selected notes beyond the limit. A dry run changes and calls nothing:
    remaining then counts every selected note, and characters is what the same
    call without dry_run would send to the API.

    Unless it is a dry run, call it in a session(media=True), with the working
    copy's resync as sync (see audio.record).
    """
    if note_ids is not None and query is not None:
        raise ValidationFailed("pass note_ids or query, not both")
    if tts is None and not dry_run:
        raise ValidationFailed(audio.NOT_CONFIGURED)

    if note_ids is None:
        selected = _unrecorded(col, settings, query, rejected or set())
    else:
        selected = _unique_ids(col, note_ids)
    batch = selected[: settings.max_audio_per_call]

    if dry_run:
        return {
            "recorded": [],
            "skipped": [],
            "failed": [],
            "remaining": len(selected),
            "characters": audio.characters(col, settings, batch),
        }
    outcome = audio.record(col, settings, tts, batch, sync, rejected)
    return {**outcome, "remaining": len(selected) - len(batch)}
