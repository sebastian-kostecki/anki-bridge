"""Reading and writing cards: HTML to text and back, search_notes and get_notes.

Every HTML shape of the collection model is written here, next to the reader.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.errors import InvalidInput, NotFoundError, SearchError
from anki.notes import Note
from anki.utils import ids2str

from .config import Settings
from .errors import NotFound, ValidationFailed

MAX_NOTES = 100
# Longest text of a new card field; find_similar takes no more either.
MAX_TEXT = 500

_BLOCK_TAGS = frozenset(
    "br div p li ul ol tr table hr h1 h2 h3 h4 h5 h6 blockquote".split()
)
_ALWAYS_SKIPPED = frozenset({"style", "script"})
_STRUCK_TAGS = frozenset({"s", "strike", "del"})
_MEDIA_REFERENCE = re.compile(r"\[(?:sound|anki):[^\]]*\]")
_BRACKETED = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
# {{c1::word}} or {{c1::word::hint}}
_CLOZE = re.compile(r"\{\{c\d+::(.*?)(?:::.*?)?\}\}", re.DOTALL)
# A first deletion with something in it.
_FIRST_CLOZE = re.compile(r"\{\{c1::(?!::|\s*\}\}).+?\}\}", re.DOTALL)
# What fills a gap without reading as text.
_GAP_MEDIA = re.compile(r"<img\b|\[sound:", re.IGNORECASE)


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


# The attribute that names a media file, per tag.
_MEDIA_ATTRIBUTES = {
    "audio": "src",
    "img": "src",
    "object": "data",
    "source": "src",
    "video": "src",
}
_SOUND = re.compile(r"(?i)\[sound:([^\]]+)\]")
_REMOTE = re.compile(r"(?i)(https?|ftp)://")


class _MediaReferences(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.names: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        wanted = _MEDIA_ATTRIBUTES.get(tag)
        self.names += [value for key, value in attrs if key == wanted and value]


def media_references(value: str) -> list[str]:
    """The media files a raw field value refers to, remote addresses left out.

    Not col.media.files_in_str: it misses video, a line break before src and
    ">" in an earlier attribute, and it names the images generated for LaTeX,
    which are not in the field.
    """
    parser = _MediaReferences()
    parser.feed(value)
    parser.close()
    names = _SOUND.findall(value) + parser.names
    return [name for name in names if not _REMOTE.match(name)]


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


def cloze_gaps(
    col: Collection, note_type: dict, field: str, text: str
) -> tuple[set[int], set[int]]:
    """(numbers, filled): the cloze numbers Anki finds in text as that field,
    and those of them whose gap hides something."""
    # Anki looks for gaps in every field, so the text goes into an empty note.
    probe = col.new_note(note_type)
    probe[field] = text
    numbers = set(probe.cloze_numbers_in_fields())
    filled = set()
    for number in numbers:
        hidden = col.extract_cloze_for_typing(text, number)
        if _plain_line(hidden) or _GAP_MEDIA.search(hidden):
            filled.add(number)
    return numbers, filled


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


def scope_notes(col: Collection, settings: Settings) -> Iterator[Note]:
    """Every note under the parent deck, in note-id order."""
    for note_id in sorted({note_id for _, note_id in scope_cards(col, settings)}):
        yield col.get_note(note_id)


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


def load_notes(col: Collection, ids: Sequence[int]) -> list[Note]:
    """The notes of up to MAX_NOTES ids; NotFound names every unknown one."""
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
    return notes


def get_notes(col: Collection, ids: Sequence[int]) -> list[dict]:
    """Full fields (raw HTML), tags and card statistics."""
    notes = load_notes(col, ids)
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


_BASIC_KEYS = frozenset("native en hint key example wrong rule note audio tags".split())
_CLOZE_KEYS = frozenset("cloze hint audio tags".split())
# Which of these a basic card may have together: one entry per back variant.
_VARIANT_KEYS = ("example", "key", "wrong", "rule", "note")
_VARIANTS = tuple(
    frozenset(variant.split())
    for variant in (
        "example",
        "example note",
        "key",
        "key note",
        "wrong",
        "wrong rule",
        "note",
    )
)


@dataclass(frozen=True)
class NewCard:
    """A validated card, formatted but not yet in the collection."""

    note_type: str
    # Field name to value; the audio file field is there and empty.
    fields: Mapping[str, str]
    tags: tuple[str, ...]
    # What read_note gives for the written note.
    en: str
    pl: str
    # What find_similar takes: the English sentence (cloze: without the
    # markers) and the native text.
    sentence: str
    native: str
    # The phrase that must not exist yet: key.en, or en of a word card.
    phrase: str | None


class _Unsaved(dict):
    """The fields of a card, as much of a Note as read_note needs."""

    def __init__(self, note_type: str, fields: Mapping[str, str]) -> None:
        super().__init__(fields)
        self._note_type = note_type

    def note_type(self) -> dict:
        return {"name": self._note_type}


def check_tags(tags: object) -> list[str]:
    """The tags of a new card, or of add_tags and remove_tags."""
    if not (
        isinstance(tags, (list, tuple))
        and tags
        and all(isinstance(tag, str) and tag.split() == [tag] for tag in tags)
    ):
        raise ValidationFailed("tags must be a non-empty list of tags without spaces")
    return list(tags)


def _check_keys(card: object, allowed: frozenset[str], what: str) -> dict:
    """The keys of an input mapping that have a value."""
    if not isinstance(card, Mapping):
        raise ValidationFailed(f"{what} must be an object")
    given = {key: value for key, value in card.items() if value is not None}
    if unknown := sorted(map(str, set(given) - allowed)):
        raise ValidationFailed(f"{what} does not take: {', '.join(unknown)}")
    return given


def _check_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationFailed(f"{name} must be a non-empty text")
    if len(value) > MAX_TEXT:
        raise ValidationFailed(f"{name} takes at most {MAX_TEXT} characters")
    # Anki stores NFC. split() also removes the field separator of its database.
    return " ".join(unicodedata.normalize("NFC", value).split())


def _check_phrase(text: str, name: str) -> str:
    if not normalize_phrase(text):
        raise ValidationFailed(f"{name} has no words")
    return text


def _html(text: str) -> str:
    # Never inside an attribute, so quotes stay searchable in Anki.
    return escape(text, quote=False)


def build_card(card: Mapping, settings: Settings) -> NewCard:
    """Validate one add_cards input and format it per the collection model.

    The result reads back through read_note as it was given, or the card is
    refused.
    """
    if isinstance(card, Mapping) and card.get("cloze") is not None:
        return _cloze_card(card, settings)
    return _basic_card(card, settings)


def _basic_card(card: Mapping, settings: Settings) -> NewCard:
    given = _check_keys(card, _BASIC_KEYS, "a basic card")
    variant = frozenset(_VARIANT_KEYS) & given.keys()
    if variant not in _VARIANTS:
        raise ValidationFailed(
            "a basic card takes one of: example (+ note), key (+ note), "
            "wrong (+ rule), note"
        )
    native = _check_text(given.get("native"), "native")
    en = _check_phrase(_check_text(given.get("en"), "en"), "en")
    text = {
        name: _check_text(given[name], name)
        for name in ("hint", "example", "wrong", "rule", "note", "audio")
        if name in given
    }

    front = (
        f"{_html(native)}<br>"
        f"<small style='color:#888'>{_html(settings.front_prompt)}</small>"
    )
    if hint := text.get("hint"):
        front += f"<br><span style='color:#888;font-size:0.7em'>({_html(hint)})</span>"

    back = f"<b>{_html(en)}</b><br><br>"
    audio = en
    # The reader drops separators around a bold phrase.
    read = {"en": en.strip(" /,"), "pl": native}
    phrase = None
    if example := text.get("example"):
        back += f"<i>{_html(example)}</i>"
        phrase = en
        stem = en.rstrip(" ,;:/")
        ends = stem.rstrip("\"'”’»)]").endswith((".", "?", "!", "…"))
        audio = f"{stem}{'' if ends else '.'} {example}"
    elif "key" in given:
        key = _check_keys(given["key"], frozenset({"en", "native"}), "key")
        phrase = _check_phrase(_check_text(key.get("en"), "key.en"), "key.en")
        meaning = _check_text(key.get("native"), "key.native")
        back += f"<small><b>{_html(phrase)}</b> = {_html(meaning)}</small>"
        read = {"en": phrase.strip(" /,"), "pl": meaning}
    elif wrong := text.get("wrong"):
        back += (
            f"<span style='color:#a33'>{_html(settings.wrong_label)} "
            f"<s>{_html(wrong)}</s></span>"
        )
        if rule := text.get("rule"):
            back += f"<br><small>{_html(rule)}</small>"
        read["wrong"] = wrong
    else:
        back += f"<small>{_html(text['note'])}</small>"
    if "note" in text and variant != {"note"}:
        back += f"<br><small>{_html(text['note'])}</small>"

    audio = text.get("audio", audio)
    # A longer text would never be recorded.
    if len(audio) > MAX_TEXT:
        raise ValidationFailed(
            f"the audio text takes at most {MAX_TEXT} characters: shorten example "
            "or give a shorter audio"
        )
    fields = {
        settings.field_front: front,
        settings.field_back: back,
        settings.field_audio_text: _html(audio),
        settings.field_audio_file: "",
    }
    return _checked(
        NewCard(
            note_type=settings.note_type,
            fields=fields,
            tags=tuple(check_tags(given.get("tags"))),
            en=read["en"],
            pl=read["pl"],
            sentence=en,
            native=native,
            phrase=phrase,
        ),
        read,
        settings,
    )


def _cloze_card(card: Mapping, settings: Settings) -> NewCard:
    given = _check_keys(card, _CLOZE_KEYS, "a cloze card")
    _check_text(given["cloze"], "cloze")
    cloze = unicodedata.normalize("NFC", given["cloze"]).replace("\x1f", " ")
    cloze = cloze.replace("\r\n", "\n")  # as Anki stores it
    if not _FIRST_CLOZE.search(cloze):
        raise ValidationFailed("cloze must contain {{c1::...}}")
    sentence = _check_phrase(_one_line(_CLOZE.sub(r"\1", cloze)), "cloze")
    hint = _check_text(given.get("hint"), "hint")
    audio = _check_text(given["audio"], "audio") if "audio" in given else sentence
    fields = {
        settings.cloze_field_text: _html(cloze),
        settings.cloze_field_hint: _html(hint),
        settings.field_audio_text: _html(audio),
        settings.field_audio_file: "",
    }
    return _checked(
        NewCard(
            note_type=settings.cloze_note_type,
            fields=fields,
            tags=tuple(check_tags(given.get("tags"))),
            en=audio,
            pl=hint,
            sentence=sentence,
            native=hint,
            phrase=None,
        ),
        {"en": audio, "pl": hint},
        settings,
    )


def _checked(card: NewCard, expected: dict, settings: Settings) -> NewCard:
    """The card, if the reader gets out of it what was put in."""
    read = read_note(_Unsaved(card.note_type, card.fields), settings)
    if read != expected:
        names = ", ".join(
            name for name in ("en", "pl", "wrong") if read.get(name) != expected.get(name)
        )
        raise ValidationFailed(
            f"the card would not read back as written ({names}): bracketed text "
            "in native counts as a hint, so put it in hint; [sound:...] and "
            "[anki:...] are not text"
        )
    return card


def new_note(col: Collection, card: NewCard) -> Note:
    """An unsaved note holding the card; the collection does not change."""
    notetype = col.models.by_name(card.note_type)
    if notetype is None:
        raise NotFound(f"note type {card.note_type!r} does not exist")
    note = col.new_note(notetype)
    for name, value in card.fields.items():
        if name not in note.keys():
            raise NotFound(
                f"field {name!r} does not exist in note type {card.note_type!r}"
            )
        note[name] = value
    note.tags = list(card.tags)
    return note
