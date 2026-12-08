"""Reading cards: HTML to text, search_notes and get_notes."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from html.parser import HTMLParser

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.errors import InvalidInput, NotFoundError, SearchError
from anki.notes import Note
from anki.utils import ids2str

from .config import Settings
from .errors import NotFound, ValidationFailed

MAX_NOTES = 100

_BLOCK_TAGS = frozenset(
    "br div p li ul ol tr table hr h1 h2 h3 h4 h5 h6 blockquote".split()
)
_ALWAYS_SKIPPED = frozenset({"style", "script"})
_STRUCK_TAGS = frozenset({"s", "strike", "del"})
_MEDIA_REFERENCE = re.compile(r"\[(?:sound|anki):[^\]]*\]")
_BRACKETED = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
# {{c1::word}} or {{c1::word::hint}}
_CLOZE = re.compile(r"\{\{c\d+::(.*?)(?:::.*?)?\}\}", re.DOTALL)


class _TextExtractor(HTMLParser):
    def __init__(self, skip: frozenset[str]) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = skip | _ALWAYS_SKIPPED
        self._skip_depth = 0
        self._bold_depth = 0
        self._struck_depth = 0
        self._small_depth = 0
        self.parts: list[str] = []
        self.bold: list[list[str]] = []
        self.struck: list[list[str]] = []
        # Per <small>: (is bold, text) in document order.
        self.small: list[list[tuple[bool, str]]] = []

    def handle_starttag(self, tag, attrs):
        if tag in _STRUCK_TAGS:
            if not self._struck_depth:
                self.struck.append([])
            self._struck_depth += 1
        elif tag == "small":
            if not self._small_depth:
                self.small.append([])
            self._small_depth += 1
        if tag in _BLOCK_TAGS:
            self._add("\n")
        elif tag in self._skip:
            self._skip_depth += 1
        elif tag in ("b", "strong"):
            if not self._bold_depth:
                self.bold.append([])
            self._bold_depth += 1

    def handle_endtag(self, tag):
        if tag in _STRUCK_TAGS:
            self._struck_depth = max(0, self._struck_depth - 1)
        elif tag == "small":
            self._small_depth = max(0, self._small_depth - 1)
        if tag in _BLOCK_TAGS:
            self._add("\n")
        elif tag in self._skip:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in ("b", "strong"):
            self._bold_depth = max(0, self._bold_depth - 1)

    def handle_data(self, data):
        # Newlines in the source are plain whitespace in HTML.
        self._add(data.replace("\n", " "))

    def _add(self, text: str) -> None:
        if self._skip_depth:
            return
        self.parts.append(text)
        if self._bold_depth:
            self.bold[-1].append(text)
        if self._struck_depth:
            self.struck[-1].append(text)
        if self._small_depth:
            self.small[-1].append((self._bold_depth > 0, text))


def _extract(html: str, skip: frozenset[str] = frozenset()) -> _TextExtractor:
    extractor = _TextExtractor(skip)
    extractor.feed(html)
    extractor.close()
    return extractor


def _lines(text: str) -> list[str]:
    text = _MEDIA_REFERENCE.sub(" ", text)
    # split() also folds non-breaking spaces.
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return [line for line in lines if line]


def html_to_text(html: str) -> str:
    return "\n".join(_lines("".join(_extract(html).parts)))


def _one_line(text: str) -> str:
    return " ".join(_lines(text))


def _plain_line(html: str) -> str:
    return _one_line("".join(_extract(html).parts))


def _first_text(spans: list[list[str]]) -> str:
    return next((text for span in spans if (text := _one_line("".join(span)))), "")


def is_sentence(text: str) -> bool:
    """Whether text ends like a sentence. A trailing ellipsis does not count:
    "The thing is..." is a fixed phrase."""
    text = text.rstrip(" \"'”’»)]")
    return text.endswith((".", "?", "!")) and not text.endswith("..")


def english_phrase(back: str) -> str:
    """The bold phrase of a card back.

    Backs without bold text fall back to their first line, leaving out
    examples, notes and struck-through mistakes.
    """
    phrase = _first_text(_extract(back).bold)
    if not phrase:
        plain = _extract(back, _STRUCK_TAGS | {"small", "i", "em"})
        phrase = next(iter(_lines("".join(plain.parts))), "")
    return phrase.strip(" /,")


def native_meaning(front: str) -> str:
    """The meaning on a card front: first line, no prompt and no bracketed hint."""
    lines = _lines("".join(_extract(front, frozenset({"small"})).parts))
    if not lines:
        lines = _lines("".join(_extract(front).parts))
    for line in lines:
        previous = None
        while previous != line:
            previous, line = line, _BRACKETED.sub(" ", line)
        if line := " ".join(line.split()):
            return line
    return ""


def _key_phrase(back: _TextExtractor) -> tuple[str, str] | None:
    """(phrase, meaning) of a <small><b>phrase</b> = meaning</small>."""
    for segments in back.small:
        key, rest = [], []
        for bold, text in segments:
            if bold and not rest:
                key.append(text)
            elif key or text.strip():
                rest.append(text)
        phrase = _one_line("".join(key)).strip(" /,")
        after = next(iter(_lines("".join(rest))), "")
        meaning = after.removeprefix("=").strip()
        if phrase and after.startswith("=") and meaning:
            return phrase, meaning
    return None


def _configured_field(note: Note, name: str) -> str:
    if name not in note.keys():
        raise NotFound(f"field {name!r} does not exist in the cloze note type")
    return note[name]


def read_note(note: Note, settings: Settings) -> dict:
    """What a note teaches: {en, pl}, plus wrong when it shows a mistake."""
    if note.note_type()["name"] == settings.cloze_note_type:
        audio = settings.field_audio_text
        sentence = _plain_line(note[audio]) if audio in note.keys() else ""
        if not sentence:
            text = _configured_field(note, settings.cloze_field_text)
            text = _CLOZE.sub(r"\1", text)
            sentence = _plain_line(text)
        hint = _configured_field(note, settings.cloze_field_hint)
        return {"en": sentence, "pl": _plain_line(hint)}

    front, back = front_and_back(note, settings)
    parsed = _extract(back)
    if key := _key_phrase(parsed):
        en, pl = key
    else:
        en, pl = english_phrase(back), native_meaning(front)
    result = {"en": en, "pl": pl}
    if wrong := _first_text(parsed.struck):
        result["wrong"] = wrong
    return result


def normalize_phrase(text: str) -> str:
    """Comparison form: case, punctuation and a leading "to", "be" or "to be"
    do not matter."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"['’]", "", text)
    text = " ".join(re.sub(r"[\W_]+", " ", text).split())
    return text.removeprefix("to ").removeprefix("be ")


def front_and_back(note: Note, settings: Settings) -> tuple[str, str]:
    """Raw front and back HTML; other note types use their first two fields."""
    names = note.keys()
    front = note[settings.field_front] if settings.field_front in names else None
    back = note[settings.field_back] if settings.field_back in names else None
    if front is None:
        front = note.fields[0]
    if back is None:
        back = note.fields[1] if len(note.fields) > 1 else ""
    return front, back


def scope_cards(col: Collection, settings: Settings) -> list[tuple[int, int]]:
    """(card id, note id) of every card under the parent deck."""
    deck_id = parent_deck_id(col, settings)
    decks = ids2str(col.decks.deck_and_child_ids(deck_id))
    return [
        (card_id, note_id)
        for card_id, note_id in col.db.execute(
            f"select id, nid from cards where did in {decks} or odid in {decks}"
        )
    ]


def parent_deck_id(col: Collection, settings: Settings) -> int:
    deck_id = col.decks.id_for_name(settings.parent_deck)
    if deck_id is None:
        raise NotFound(f"deck {settings.parent_deck!r} does not exist")
    return deck_id


def search_notes(
    col: Collection, settings: Settings, query: str, limit: int = 20
) -> dict:
    """{total, notes}: notes matching an Anki search, newest first."""
    if not 1 <= limit <= MAX_NOTES:
        raise ValidationFailed(f"limit must be between 1 and {MAX_NOTES}")
    try:
        note_ids = col.find_notes(query)
    except (SearchError, InvalidInput) as error:
        raise ValidationFailed(f"invalid search query: {error}") from error

    results = []
    for note_id in sorted(note_ids, reverse=True)[:limit]:
        note = col.get_note(note_id)
        front, back = front_and_back(note, settings)
        cards = note.cards()
        results.append(
            {
                "id": note.id,
                "front": html_to_text(front),
                "back": html_to_text(back),
                "tags": note.tags,
                "deck": col.decks.name(cards[0].odid or cards[0].did) if cards else "",
                "interval": cards[0].ivl if cards else 0,
                "lapses": sum(card.lapses for card in cards),
            }
        )
    return {"total": len(note_ids), "notes": results}


def get_notes(col: Collection, ids: Sequence[int]) -> list[dict]:
    """Full fields (raw HTML), tags and card statistics."""
    if not 1 <= len(ids) <= MAX_NOTES:
        raise ValidationFailed(f"pass between 1 and {MAX_NOTES} note ids")
    # SQLite integers: anything else cannot be looked up at all.
    if not all(0 < note_id < 2**63 for note_id in ids):
        raise ValidationFailed("a note id is a positive 64-bit integer")

    notes, missing = [], []
    for note_id in ids:
        try:
            notes.append(col.get_note(note_id))
        except NotFoundError:
            missing.append(note_id)
    if missing:
        raise NotFound(f"no such notes: {', '.join(map(str, missing))}")

    today = col.sched.today
    states = {0: "new", 1: "learning", 2: "review", 3: "relearning"}
    return [
        {
            "id": note.id,
            "note_type": note.note_type()["name"],
            "fields": dict(note.items()),
            "tags": note.tags,
            "cards": [
                {
                    "id": card.id,
                    "ord": card.ord,
                    "deck": col.decks.name(card.odid or card.did),
                    "state": states.get(card.type, "unknown"),
                    "suspended": card.queue == -1,
                    "interval": card.ivl,
                    # Only review queues store the due date as a day number.
                    "due_in_days": (card.odue or card.due) - today
                    if card.type == 2
                    else None,
                    "reps": card.reps,
                    "lapses": card.lapses,
                    "ease_percent": card.factor // 10,
                }
                for card in note.cards()
            ],
        }
        for note in notes
    ]
