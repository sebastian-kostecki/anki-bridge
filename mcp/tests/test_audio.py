"""Recordings: file names, record_audio, add_cards audio and the ElevenLabs client.

The real API is never called: a fake stands in for the client, and the client
itself talks to a stub on this machine.
"""

from __future__ import annotations

import dataclasses
import io
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from anki_bridge import audio
from anki_bridge.audio import (
    ElevenLabs,
    TextToSpeech,
    TextToSpeechError,
    file_name,
    from_settings,
    record,
)
from anki_bridge.config import Settings, load_settings
from anki_bridge.errors import NotFound, ValidationFailed
from anki_bridge.writes import add_cards, record_audio

VOICE = "synthetic-voice"
FAKE_KEY = "fake-elevenlabs-key"
WORDS = "Angielski::Słowa"

SENTENCE = "I have been here since Monday."
# printf '%s' 'synthetic-voice|eleven_v4|1.0|<SENTENCE>' | sha1sum
SENTENCE_FILE = "el_6f4798000817966e.mp3"

NOTHING_DONE = {"recorded": [], "skipped": [], "failed": []}


class FakeTTS:
    """Remembers the texts; fails with the given HTTP status for some of them."""

    def __init__(self, failures: dict[str, int] | None = None) -> None:
        self.texts: list[str] = []
        self._failures = failures or {}

    def synthesize(self, text: str) -> bytes:
        self.texts.append(text)
        if status := self._failures.get(text):
            raise TextToSpeechError(f"synthetic failure (HTTP {status})", status)
        return b"ID3" + text.encode()


@pytest.fixture
def settings() -> Settings:
    return dataclasses.replace(Settings(), elevenlabs_voice_id=VOICE)


def limited(settings: Settings, limit: int) -> Settings:
    return dataclasses.replace(settings, max_audio_per_call=limit)


def spoken(builder, text: str, recording: str = "", **options) -> int:
    """A basic note with this audio text and audio file field."""
    note_id = builder.add(text or "no audio text", **options)
    note = builder.col.get_note(note_id)
    note["Audio"], note["Nagranie"] = text, recording
    builder.col.update_note(note)
    return note_id


def recording(col, note_id: int) -> str:
    return col.get_note(note_id)["Nagranie"]


def media_files(col) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in Path(col.media.dir()).iterdir()}


def card(en: str, native: str) -> dict:
    return {"native": native, "en": en, "note": "a remark", "tags": ["zwrot"]}


CARDS = [
    card("It is up to you.", "To zależy od ciebie."),
    card("The train was late again.", "Pociąg znów się spóźnił."),
    card("Could you lock the door, please?", "Zamknij drzwi na klucz."),
]
CARD_TEXTS = [c["en"] for c in CARDS]


def add_spoken_cards(col, settings, tts, cards=CARDS) -> dict:
    return add_cards(col, settings, WORDS, cards, tts=tts, record_audio=True)


# File names and storing


@pytest.mark.parametrize(
    ("speed", "text", "name"),
    [
        # Each name is the start of: printf '%s' '<voice>|eleven_v4|<speed>|<text>'
        # | sha1sum
        pytest.param("1.0", SENTENCE, SENTENCE_FILE, id="sentence"),
        pytest.param(
            "1.0", 'Zażółć "once" more.', "el_8e763f109c543dd6.mp3", id="not ascii"
        ),
        # The speed counts as written: "1" is not "1.0".
        pytest.param("1", SENTENCE, "el_352728da56d4a503.mp3", id="speed as text"),
    ],
)
def test_the_file_name_of_a_known_input(speed, text, name):
    assert file_name(VOICE, "eleven_v4", speed, text) == name


def test_a_recording_is_stored_and_put_into_the_note(col, deck, settings):
    note_id = spoken(deck, SENTENCE)
    tts = FakeTTS()

    result = record(col, settings, tts, [note_id, note_id])

    assert result == {"recorded": [note_id], "skipped": [], "failed": []}
    assert tts.texts == [SENTENCE]
    assert recording(col, note_id) == f"[sound:{SENTENCE_FILE}]"
    assert media_files(col) == {SENTENCE_FILE: b"ID3" + SENTENCE.encode()}


def test_an_existing_file_is_reused_without_a_call(col, deck, settings):
    note_id = spoken(deck, SENTENCE)
    (Path(col.media.dir()) / SENTENCE_FILE).write_bytes(b"ID3 made earlier")
    tts = FakeTTS()

    result = record_audio(col, settings, tts)

    assert result["recorded"] == [note_id]
    assert tts.texts == []
    assert recording(col, note_id) == f"[sound:{SENTENCE_FILE}]"
    assert media_files(col) == {SENTENCE_FILE: b"ID3 made earlier"}


def test_the_note_gets_the_name_the_media_folder_holds(col, deck, settings):
    note_id = spoken(deck, SENTENCE)
    # An empty file is no recording, and the library stores beside it.
    (Path(col.media.dir()) / SENTENCE_FILE).write_bytes(b"")

    result = record_audio(col, settings, FakeTTS())

    assert result["recorded"] == [note_id]
    name = recording(col, note_id).removeprefix("[sound:").removesuffix("]")
    assert name != SENTENCE_FILE
    assert media_files(col) == {SENTENCE_FILE: b"", name: b"ID3" + SENTENCE.encode()}


def test_the_audio_text_is_sent_as_plain_text(col, deck, settings):
    spoken(deck, "<div><b>Look</b> into&nbsp;it.</div>")
    tts = FakeTTS()

    record_audio(col, settings, tts)

    assert tts.texts == ["Look into it."]


def test_a_note_without_audio_text_is_skipped(col, deck, settings):
    empty = spoken(deck, "")
    markup_only = spoken(deck, "<br>")
    tts = FakeTTS()

    default = record_audio(col, settings, tts)
    given = record_audio(col, settings, tts, note_ids=[empty, markup_only])

    assert default == NOTHING_DONE | {"remaining": 0}
    assert given == NOTHING_DONE | {"skipped": [empty, markup_only], "remaining": 0}
    assert tts.texts == []


# The limit per call


def test_the_limit_leaves_the_rest_for_later_calls(col, deck, settings):
    ids = [spoken(deck, f"Sentence {n}.") for n in range(5)]
    tts = FakeTTS()

    results = [record_audio(col, limited(settings, 2), tts) for _ in range(4)]

    assert [(r["recorded"], r["remaining"]) for r in results] == [
        (ids[:2], 3),
        (ids[2:4], 1),
        (ids[4:], 0),
        ([], 0),
    ]
    assert tts.texts == [f"Sentence {n}." for n in range(5)]


def test_notes_without_text_do_not_use_up_the_limit(col, deck, settings):
    empty = spoken(deck, "")
    ids = [spoken(deck, "One."), spoken(deck, "Two.")]

    result = record_audio(col, limited(settings, 2), FakeTTS())

    assert result == NOTHING_DONE | {"recorded": ids, "remaining": 0}
    assert recording(col, empty) == ""


def test_repeated_calls_finish_when_notes_without_text_exist(col, deck, settings):
    spoken(deck, "")
    ids = [spoken(deck, f"Sentence {n}.") for n in range(3)]
    spoken(deck, "<br>")
    tts = FakeTTS()

    results = [record_audio(col, limited(settings, 2), tts) for _ in range(3)]

    assert [(r["recorded"], r["skipped"], r["remaining"]) for r in results] == [
        (ids[:2], [], 1),
        (ids[2:], [], 0),
        ([], [], 0),
    ]


def test_the_limit_applies_to_given_note_ids(col, deck, settings):
    ids = [spoken(deck, f"Sentence {n}.") for n in range(3)]

    result = record_audio(col, limited(settings, 2), FakeTTS(), note_ids=ids[::-1])

    assert result["recorded"] == [ids[2], ids[1]]
    assert result["remaining"] == 1
    assert recording(col, ids[0]) == ""


def test_the_limit_of_add_cards_leaves_notes_without_audio(col, deck, settings):
    col.decks.id(WORDS)
    tts = FakeTTS()

    result = add_spoken_cards(col, limited(settings, 2), tts)

    added = result["added"]
    assert len(added) == 3
    assert result["audio"] == {"recorded": added[:2], "failed": [], "remaining": 1}
    assert tts.texts == CARD_TEXTS[:2]
    assert recording(col, added[2]) == ""


# Dry run


def test_a_dry_run_counts_and_changes_nothing(col, deck, settings):
    again = "Say it again."
    ids = [
        spoken(deck, SENTENCE),  # its file is there already
        spoken(deck, again),
        spoken(deck, again),  # one file for both
        spoken(deck, ""),
    ]
    (Path(col.media.dir()) / SENTENCE_FILE).write_bytes(b"ID3 made earlier")
    fields = [dict(col.get_note(i).items()) for i in ids]
    modified = col.db.scalar("select mod from col")
    tts = FakeTTS()

    result = record_audio(col, settings, tts, dry_run=True)

    assert result == NOTHING_DONE | {"remaining": 3, "characters": len(again)}
    assert tts.texts == []
    assert [dict(col.get_note(i).items()) for i in ids] == fields
    assert col.db.scalar("select mod from col") == modified
    assert media_files(col) == {SENTENCE_FILE: b"ID3 made earlier"}


def test_a_dry_run_counts_the_characters_of_one_limited_call(col, deck, settings):
    for text in ("A.", "Bb bb.", "Cccc cccc."):
        spoken(deck, text)
    tts = FakeTTS()

    dry = record_audio(col, limited(settings, 2), tts, dry_run=True)
    assert (dry["characters"], dry["remaining"]) == (len("A.") + len("Bb bb."), 3)

    record_audio(col, limited(settings, 2), tts)
    assert sum(map(len, tts.texts)) == dry["characters"]


def test_a_dry_run_needs_no_client(col, deck, settings):
    note_id = spoken(deck, SENTENCE, "[sound:el_0123.mp3]")

    result = record_audio(col, settings, None, note_ids=[note_id], dry_run=True)

    assert result["characters"] == len(SENTENCE)
    assert recording(col, note_id) == "[sound:el_0123.mp3]"


# Which notes are recorded


def other_note_type(col) -> int:
    """A note under the parent deck that has the fields but neither type."""
    models = col.models
    notetype = models.new("Other")
    for name in ("Front", "Audio", "Nagranie"):
        models.add_field(notetype, models.new_field(name))
    template = models.new_template("Card 1")
    template["qfmt"], template["afmt"] = "{{Front}}", "{{Audio}}"
    models.add_template(notetype, template)
    models.add_dict(notetype)
    note = col.new_note(models.by_name("Other"))
    note["Front"], note["Audio"] = "front", "Not mine."
    col.add_note(note, col.decks.id(WORDS))
    return note.id


def test_by_default_the_unrecorded_notes_under_the_parent_deck(col, deck, settings):
    basic = spoken(deck, "Basic.")
    cloze = deck.add_cloze("A {{c1::gap}}.", audio="A gap.")
    filled = spoken(deck, "Filled.", "[sound:old.mp3]")
    outside = spoken(deck, "Outside.", deck="Other")
    other = other_note_type(col)
    tts = FakeTTS()

    result = record_audio(col, settings, tts)

    assert result == NOTHING_DONE | {"recorded": [basic, cloze], "remaining": 0}
    assert tts.texts == ["Basic.", "A gap."]
    assert recording(col, filled) == "[sound:old.mp3]"
    assert recording(col, outside) == recording(col, other) == ""


def test_a_query_narrows_the_selection_and_cannot_widen_it(col, deck, settings):
    picked = spoken(deck, "Picked.", tags=("pick",))
    left = spoken(deck, "Not picked.")
    filled = spoken(deck, "Filled.", "[sound:old.mp3]", tags=("pick",))
    outside = spoken(deck, "Outside.", tags=("pick",), deck="Other")
    tts = FakeTTS()

    result = record_audio(col, settings, tts, query="tag:pick or deck:Other")

    assert result["recorded"] == [picked]
    assert tts.texts == ["Picked."]
    assert recording(col, filled) == "[sound:old.mp3]"
    assert recording(col, left) == recording(col, outside) == ""


def test_an_invalid_query_is_refused(col, deck, settings):
    spoken(deck, SENTENCE)

    with pytest.raises(ValidationFailed, match="query"):
        record_audio(col, settings, FakeTTS(), query='"')


def test_given_note_ids_are_recorded_again(col, deck, settings):
    note_id = spoken(deck, SENTENCE, "[sound:el_0123.mp3]")

    result = record_audio(col, settings, FakeTTS(), note_ids=[note_id])

    assert result["recorded"] == [note_id]
    assert recording(col, note_id) == f"[sound:{SENTENCE_FILE}]"


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("query", ["", "tag:zwrot"])
def test_note_ids_with_query_are_rejected(col, deck, settings, query, dry_run):
    note_id = spoken(deck, SENTENCE)
    tts = FakeTTS()

    with pytest.raises(ValidationFailed, match="not both"):
        record_audio(col, settings, tts, [note_id], query, dry_run)

    assert tts.texts == []
    assert recording(col, note_id) == ""


def test_an_unknown_note_id_records_nothing(col, deck, settings):
    note_id = spoken(deck, SENTENCE)
    tts = FakeTTS()

    with pytest.raises(NotFound, match="12345"):
        record(col, settings, tts, [note_id, 12345])

    assert tts.texts == []
    assert recording(col, note_id) == ""


# Without a client, and without audio


def test_without_a_client_nothing_is_recorded_or_added(col, deck, settings):
    note_id = spoken(deck, SENTENCE)

    with pytest.raises(ValidationFailed, match="not configured"):
        record_audio(col, settings, None)
    with pytest.raises(ValidationFailed, match="not configured"):
        add_spoken_cards(col, settings, None)

    assert col.note_count() == 1
    assert recording(col, note_id) == ""


def test_add_cards_without_record_audio_records_nothing(col, deck, settings):
    col.decks.id(WORDS)
    tts = FakeTTS()

    result = add_cards(col, settings, WORDS, CARDS, tts=tts, record_audio=False)

    assert set(result) == {"added", "skipped"}
    assert tts.texts == []
    assert [recording(col, i) for i in result["added"]] == ["", "", ""]
    assert media_files(col) == {}


# Failures


@pytest.mark.parametrize("status", [400, 422, 429, 500, 503])
def test_one_failed_recording_leaves_the_others(col, deck, settings, status):
    ids = [spoken(deck, f"Sentence {n}.") for n in range(3)]
    tts = FakeTTS({"Sentence 1.": status})

    result = record_audio(col, settings, tts)

    assert result == {
        "recorded": [ids[0], ids[2]],
        "skipped": [],
        "failed": [{"id": ids[1], "reason": f"synthetic failure (HTTP {status})"}],
        "remaining": 0,
    }
    assert recording(col, ids[1]) == ""


@pytest.mark.parametrize("status", [401, 402, 404])
def test_a_status_every_note_would_get_stops_the_batch(col, deck, settings, status):
    ids = [spoken(deck, f"Sentence {n}.") for n in range(4)]
    tts = FakeTTS({"Sentence 1.": status})

    result = record_audio(col, settings, tts)

    reason = f"synthetic failure (HTTP {status})"
    assert result["recorded"] == ids[:1]
    assert result["failed"] == [{"id": i, "reason": reason} for i in ids[1:]]
    assert tts.texts == ["Sentence 0.", "Sentence 1."]
    assert [recording(col, i) for i in ids[1:]] == ["", "", ""]


@pytest.mark.parametrize(
    ("status", "calls", "failed"),
    [
        pytest.param(402, 1, 3, id="stops the batch"),
        pytest.param(500, 3, 1, id="one card"),
    ],
)
def test_added_notes_stay_when_audio_fails(
    col, deck, settings, status, calls, failed
):
    col.decks.id(WORDS)
    tts = FakeTTS({CARD_TEXTS[0]: status})

    result = add_spoken_cards(col, settings, tts)

    added = result["added"]
    assert col.note_count() == len(added) == 3
    assert [f["id"] for f in result["audio"]["failed"]] == added[:failed]
    assert result["audio"]["recorded"] == added[failed:]
    assert len(tts.texts) == calls
    assert recording(col, added[0]) == ""


def test_audio_with_nowhere_to_go_is_not_paid_for(col, deck, settings):
    note_id = spoken(deck, SENTENCE)
    missing = dataclasses.replace(settings, field_audio_file="Missing")
    tts = FakeTTS()

    result = record(col, missing, tts, [note_id])

    (failure,) = result["failed"]
    assert failure["id"] == note_id
    assert "Missing" in failure["reason"]
    assert tts.texts == []


# What a recording may replace, how long it may be and what a failure leaves

FOREIGN = [
    pytest.param('<img src="x.png">', id="image"),
    pytest.param("[sound:other.mp3]", id="other sound"),
    pytest.param("my own words", id="text"),
    pytest.param("[sound:el_0123.mp3]<br>[sound:other.mp3]", id="beside ours"),
]


@pytest.mark.parametrize("content", FOREIGN)
def test_a_field_with_foreign_content_is_left_alone(col, deck, settings, content):
    note_id = spoken(deck, SENTENCE, content)
    tts = FakeTTS()

    dry = record_audio(col, settings, tts, note_ids=[note_id], dry_run=True)
    result = record_audio(col, settings, tts, note_ids=[note_id])

    assert dry["characters"] == 0
    assert result["recorded"] == []
    (failure,) = result["failed"]
    assert failure["id"] == note_id
    assert "clear it in Anki" in failure["reason"]
    assert tts.texts == []
    assert recording(col, note_id) == content


@pytest.mark.parametrize(
    "content",
    [
        "[sound:el_0123456789abcdef.mp3]",
        f"[sound:el_0123456789abcdef-{'a1' * 20}.mp3]",
        " [sound:el_0123.mp3]\n[sound:el_4567.mp3] ",
    ],
)
def test_an_earlier_recording_is_replaced(col, deck, settings, content):
    note_id = spoken(deck, SENTENCE, content)

    result = record_audio(col, settings, FakeTTS(), note_ids=[note_id])

    assert result["recorded"] == [note_id]
    assert recording(col, note_id) == f"[sound:{SENTENCE_FILE}]"


def test_a_field_filled_during_the_recording_is_not_overwritten(col, deck, settings):
    note_id = spoken(deck, SENTENCE)

    def fill() -> None:
        note = col.get_note(note_id)
        note["Nagranie"] = "[sound:other.mp3]"
        col.update_note(note)

    result = record(col, settings, FakeTTS(), [note_id], sync=fill)

    assert result["recorded"] == []
    (failure,) = result["failed"]
    assert failure["id"] == note_id
    assert "clear it in Anki" in failure["reason"]
    assert recording(col, note_id) == "[sound:other.mp3]"


def test_a_text_over_500_characters_is_not_sent(col, deck, settings):
    longest, too_long = "a" * 499 + ".", "b" * 500 + "."
    fits = spoken(deck, longest)
    refused = spoken(deck, too_long)
    tts = FakeTTS()

    dry = record_audio(col, settings, tts, dry_run=True)
    result = record_audio(col, settings, tts)

    assert dry["characters"] == 500
    assert result["recorded"] == [fits]
    (failure,) = result["failed"]
    assert failure["id"] == refused
    assert "500 characters" in failure["reason"]
    assert tts.texts == [longest]
    assert recording(col, refused) == ""


def test_an_over_length_note_goes_behind_the_others(col, deck, settings):
    too_long = spoken(deck, "b" * 501)
    ids = [spoken(deck, "One."), spoken(deck, "Two.")]
    tts = FakeTTS()

    first = record_audio(col, limited(settings, 2), tts)
    second = record_audio(col, limited(settings, 2), tts)

    assert (first["recorded"], first["failed"], first["remaining"]) == (ids, [], 1)
    assert [f["id"] for f in second["failed"]] == [too_long]
    assert tts.texts == ["One.", "Two."]


def test_rejected_notes_go_before_over_length_ones(col, deck, settings):
    long = [spoken(deck, "b" * 501), spoken(deck, "c" * 501)]
    bad = [spoken(deck, "Bad."), spoken(deck, "Worse.")]
    rejected = set(bad)
    tts = FakeTTS()

    result = record_audio(col, limited(settings, 3), tts, rejected=rejected)

    assert result["recorded"] == bad
    assert [f["id"] for f in result["failed"]] == long[:1]


@pytest.mark.parametrize("status", [400, 422])
def test_a_rejected_note_is_taken_after_the_others(col, deck, settings, status):
    bad = spoken(deck, "Bad.")
    good = spoken(deck, "Good.")
    one = limited(settings, 1)
    rejected: set[int] = set()

    record_audio(col, one, FakeTTS({"Bad.": status}), rejected=rejected)
    assert rejected == {bad}

    result = record_audio(col, one, FakeTTS(), rejected=rejected)
    assert (result["recorded"], result["remaining"]) == ([good], 1)
    assert rejected == {bad}

    record_audio(col, one, FakeTTS(), note_ids=[bad], rejected=rejected)
    assert rejected == set()


@pytest.mark.parametrize("status", [401, 402, 404, 429, 500])
def test_a_failure_not_about_the_input_marks_no_note(col, deck, settings, status):
    ids = [spoken(deck, f"Sentence {n}.") for n in range(3)]
    rejected = {ids[2]}
    tts = FakeTTS({"Sentence 0.": status})

    record_audio(col, settings, tts, note_ids=ids[:2], rejected=rejected)

    assert rejected == {ids[2]}


def test_add_cards_marks_a_rejected_note(col, deck, settings):
    col.decks.id(WORDS)
    rejected: set[int] = set()
    tts = FakeTTS({CARD_TEXTS[0]: 400})

    result = add_cards(
        col, settings, WORDS, CARDS, tts=tts, record_audio=True, rejected=rejected
    )

    assert rejected == {result["added"][0]}


def test_a_partly_written_file_is_removed(col, deck, settings, monkeypatch):
    note_id = spoken(deck, SENTENCE)
    tts = FakeTTS()

    def write_a_part(name: str, data: bytes) -> str:
        (Path(col.media.dir()) / name).write_bytes(data[:2])
        raise OSError("synthetic: disk full")

    with monkeypatch.context() as patch:
        patch.setattr(col.media, "write_data", write_a_part)
        failed = record_audio(col, settings, tts)

    assert failed["failed"] == [{"id": note_id, "reason": "cannot store the audio file"}]
    assert media_files(col) == {}

    assert record_audio(col, settings, tts)["recorded"] == [note_id]
    assert tts.texts == [SENTENCE, SENTENCE]
    assert media_files(col) == {SENTENCE_FILE: b"ID3" + SENTENCE.encode()}


# The ElevenLabs client, against a stub on this machine


class Stub:
    """What the stub server answers, and the requests it got."""

    def __init__(self) -> None:
        self.url = ""
        self.status = 200
        self.headers: dict[str, str] = {}
        self.body = b"ID3stub"
        self.requests: list[tuple] = []  # (method, path, headers, body)
        # "answer" or "body": go silent before the status line or inside the body.
        self.stall = ""
        self.released = threading.Event()  # ends a silence


@pytest.fixture
def stub(monkeypatch):
    # A proxy of the machine must not get between the client and the stub.
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    stub = Stub()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            stub.requests.append((self.command, self.path, self.headers, body))
            if stub.stall == "answer":
                stub.released.wait()
                return
            self.send_response(stub.status)
            for name, value in stub.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(stub.body)))
            self.end_headers()
            if stub.stall == "body":
                self.wfile.write(stub.body[:1])
                stub.released.wait()
                return
            self.wfile.write(stub.body)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    stub.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield stub
    stub.released.set()
    server.shutdown()
    server.server_close()


def client(url: str, key: str = FAKE_KEY, voice: str = VOICE) -> ElevenLabs:
    return ElevenLabs(key, voice, "eleven_v4", "1.2", base_url=url)


def failure_of(tts: ElevenLabs, key: str = FAKE_KEY) -> TextToSpeechError:
    """The error of one request, checked to carry no key and no other exception."""
    with pytest.raises(TextToSpeechError) as caught:
        tts.synthesize("Hello.")
    error = caught.value
    assert key not in str(error) + repr(error)
    assert error.__context__ is None and error.__cause__ is None
    return error


def test_the_request_to_the_api(stub):
    assert client(stub.url).synthesize("Zażółć.") == b"ID3stub"

    ((method, path, headers, body),) = stub.requests
    assert method == "POST"
    assert path == (
        "/v1/text-to-speech/synthetic-voice?output_format=mp3_44100_128"
    )
    assert headers["xi-api-key"] == FAKE_KEY
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body) == {
        "text": "Zażółć.",
        "model_id": "eleven_v4",
        "voice_settings": {"speed": 1.2},
    }


def test_the_voice_id_stays_one_part_of_the_path(stub):
    client(stub.url, voice="a/b ?c").synthesize("Hello.")

    ((_, path, _, _),) = stub.requests
    assert path == "/v1/text-to-speech/a%2Fb%20%3Fc?output_format=mp3_44100_128"


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (400, "ElevenLabs rejected the input"),
        (401, "ElevenLabs rejected the API key"),
        (402, "not enough ElevenLabs credits"),
        (404, "ElevenLabs does not know the voice"),
        (418, "ElevenLabs request failed"),
        (422, "ElevenLabs rejected the input"),
        (429, "ElevenLabs rate or concurrency limit reached"),
        (500, "ElevenLabs server error"),
        (503, "ElevenLabs server error"),
    ],
)
def test_a_status_maps_to_a_short_reason(stub, status, reason):
    stub.status = status
    # An answer that quotes the key must not reach the error.
    stub.body = json.dumps({"detail": f"bad key {FAKE_KEY}"}).encode()

    error = failure_of(client(stub.url))

    assert str(error) == f"{reason} (HTTP {status})"
    assert error.status == status


def test_a_redirect_is_not_followed(stub):
    stub.status = 302
    stub.headers = {"Location": f"{stub.url}/elsewhere"}

    error = failure_of(client(stub.url))

    assert error.status == 302
    assert len(stub.requests) == 1


def test_an_empty_answer_is_no_audio(stub):
    stub.body = b""

    assert str(failure_of(client(stub.url))) == "ElevenLabs returned no audio"


def test_an_unreachable_api():
    error = failure_of(client("http://127.0.0.1:1"))

    assert str(error).startswith("cannot reach ElevenLabs")
    assert error.status is None


class FirstThen:
    """The first text gets audio; every later one goes to the given client."""

    def __init__(self, later: TextToSpeech) -> None:
        self.texts: list[str] = []
        self._later = later

    def synthesize(self, text: str) -> bytes:
        self.texts.append(text)
        return b"ID3first" if len(self.texts) == 1 else self._later.synthesize(text)


@pytest.mark.parametrize(
    ("stall", "error"),
    [
        pytest.param(None, "URLError", id="connection refused"),
        pytest.param("answer", "TimeoutError", id="no answer in time"),
        pytest.param("body", "TimeoutError", id="body stops half way"),
    ],
)
def test_no_answer_from_the_api_stops_the_batch(
    col, deck, settings, stub, monkeypatch, stall, error
):
    monkeypatch.setattr(audio, "TIMEOUT", 0.2)
    stub.stall = stall
    url = "http://127.0.0.1:1" if stall is None else stub.url
    ids = [spoken(deck, f"Sentence {n}.") for n in range(4)]
    tts = FirstThen(client(url))
    rejected: set[int] = set()

    result = record_audio(col, settings, tts, rejected=rejected)

    assert rejected == set()
    reason = f"cannot reach ElevenLabs ({error})"
    assert result["recorded"] == ids[:1]
    assert result["failed"] == [{"id": i, "reason": reason} for i in ids[1:]]
    assert tts.texts == ["Sentence 0.", "Sentence 1."]
    assert recording(col, ids[0]).startswith("[sound:el_")
    assert list(media_files(col).values()) == [b"ID3first"]
    assert [recording(col, i) for i in ids[1:]] == ["", "", ""]


def test_an_empty_answer_leaves_the_others(col, deck, settings, stub):
    stub.body = b""
    ids = [spoken(deck, f"Sentence {n}.") for n in range(3)]

    rejected: set[int] = set()

    result = record_audio(col, settings, client(stub.url), rejected=rejected)

    reason = "ElevenLabs returned no audio"
    assert result["failed"] == [{"id": i, "reason": reason} for i in ids]
    assert len(stub.requests) == 3
    assert rejected == set(ids)


def test_a_key_that_cannot_be_sent_is_not_quoted(stub):
    # The HTTP library puts such a header value into its own error message.
    error = failure_of(client(stub.url, key="fake-key\nbroken"), key="fake-key")

    assert str(error) == "ElevenLabs request failed (ValueError)"
    assert stub.requests == []


def test_the_key_is_not_in_results_logs_or_reprs(col, deck, settings, stub, caplog):
    note_id = spoken(deck, SENTENCE)
    configured = load_settings(
        {"ELEVENLABS_API_KEY": FAKE_KEY, "ELEVENLABS_VOICE_ID": VOICE}
    )
    stub.status = 401
    stub.body = FAKE_KEY.encode()
    tts = client(stub.url)

    with caplog.at_level(logging.DEBUG):
        result = record_audio(col, settings, tts)

    assert result["failed"] == [
        {"id": note_id, "reason": "ElevenLabs rejected the API key (HTTP 401)"}
    ]
    assert "no audio" in caplog.text
    for text in (json.dumps(result), caplog.text, repr(configured), repr(tts)):
        assert FAKE_KEY not in text


@pytest.mark.parametrize(
    "missing", ["elevenlabs_api_key", "elevenlabs_voice_id"]
)
def test_no_client_without_key_and_voice(settings, missing):
    configured = dataclasses.replace(settings, elevenlabs_api_key=FAKE_KEY)

    assert from_settings(dataclasses.replace(configured, **{missing: ""})) is None


def test_the_configured_client_asks_the_real_api(settings, monkeypatch):
    tts = from_settings(
        dataclasses.replace(
            settings,
            elevenlabs_api_key=FAKE_KEY,
            elevenlabs_model="synthetic-model",
            elevenlabs_speed="0.9",
        )
    )
    sent = []

    def not_sent(request, timeout):
        sent.append(request)
        return io.BytesIO(b"ID3")

    monkeypatch.setattr(tts._opener, "open", not_sent)

    tts.synthesize("Hello.")

    (request,) = sent
    assert request.full_url == (
        "https://api.elevenlabs.io/v1/text-to-speech/synthetic-voice"
        "?output_format=mp3_44100_128"
    )
    assert json.loads(request.data) == {
        "text": "Hello.",
        "model_id": "synthetic-model",
        "voice_settings": {"speed": 0.9},
    }
