"""ElevenLabs recordings: file names, the API call and storing the file.

A recording is named after everything that shapes its sound, so a file that is
already in the media folder is reused instead of paid for again, including one
made by an earlier tool that used the same names.

The API key goes into one request header and nowhere else: no error raised here
quotes or chains an exception of the HTTP library, and redirects, which would
carry the header to another address, are not followed.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, MutableSet, Sequence
from pathlib import Path
from typing import Protocol

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.errors import AnkiException, NotFoundError
from anki.notes import Note

from .cards import MAX_TEXT, html_to_text, load_notes
from .config import Settings

logger = logging.getLogger(__name__)

BASE_URL = "https://api.elevenlabs.io"
OUTPUT_FORMAT = "mp3_44100_128"
# Seconds, for each network step of one request.
TIMEOUT = 30.0
NOT_CONFIGURED = (
    "audio is not configured: set ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID"
)

# A bad key, no credits or an unknown voice: every further request would fail the
# same way.
_FATAL_STATUSES = (401, 402, 404)
# The text itself was refused: the same request would fail again.
_INPUT_STATUSES = (400, 422)
# Longest plain text of one recording: what add_cards takes for one field.
MAX_AUDIO_TEXT = MAX_TEXT
# All the audio file field may hold for a recording to replace it: nothing, or
# references made by file_name, also with the suffix that write_data adds when
# the name is taken by another file.
_REPLACEABLE = re.compile(r"(?:\s|\[sound:el_[0-9a-f]+(?:-[0-9a-f]+)?\.mp3\])*")
_FOREIGN_CONTENT = (
    "the audio file field holds something other than a recording made here; "
    "clear it in Anki first"
)
_TOO_LONG = (
    f"the audio text is longer than {MAX_AUDIO_TEXT} characters; shorten it"
)
_REASONS = {
    400: "ElevenLabs rejected the input",
    401: "ElevenLabs rejected the API key",
    402: "not enough ElevenLabs credits",
    404: "ElevenLabs does not know the voice",
    422: "ElevenLabs rejected the input",
    429: "ElevenLabs rate or concurrency limit reached",
}


class TextToSpeechError(Exception):
    """No audio for one text. The message is safe to show to the caller.

    unreachable: the connection failed or timed out, so no answer was received.
    empty: the request succeeded, but the answer held no audio.
    """

    def __init__(
        self,
        reason: str,
        status: int | None = None,
        unreachable: bool = False,
        empty: bool = False,
    ) -> None:
        super().__init__(reason)
        self.status = status
        self.unreachable = unreachable
        self.empty = empty


class TextToSpeech(Protocol):
    def synthesize(self, text: str) -> bytes:
        """The mp3 of the text. Raises TextToSpeechError."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the 3xx answer is then an HTTPError


class ElevenLabs:
    def __init__(
        self,
        api_key: str,
        voice_id: str,
        model: str,
        speed: str,
        base_url: str = BASE_URL,
    ) -> None:
        self._api_key = api_key
        self._url = (
            f"{base_url.rstrip('/')}/v1/text-to-speech/"
            f"{urllib.parse.quote(voice_id, safe='')}?output_format={OUTPUT_FORMAT}"
        )
        self._model = model
        self._speed = float(speed)  # checked by load_settings
        self._opener = urllib.request.build_opener(_NoRedirects)

    def synthesize(self, text: str) -> bytes:
        body = {
            "text": text,
            "model_id": self._model,
            "voice_settings": {"speed": self._speed},
        }
        # Raised after the except blocks, so the library's exception, which can
        # hold the request or a header value, is not kept as its context.
        failure = None
        data = b""
        try:
            request = urllib.request.Request(
                self._url,
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            request.add_header("xi-api-key", self._api_key)
            with self._opener.open(request, timeout=TIMEOUT) as response:
                data = response.read()
        except urllib.error.HTTPError as error:
            error.close()
            failure = _http_failure(error.code)
        except (OSError, http.client.HTTPException) as error:
            failure = TextToSpeechError(
                f"cannot reach ElevenLabs ({type(error).__name__})", unreachable=True
            )
        except Exception as error:
            # For example a ValueError that quotes the API key header.
            failure = TextToSpeechError(
                f"ElevenLabs request failed ({type(error).__name__})"
            )
        if failure is not None:
            raise failure
        if not data:
            raise TextToSpeechError("ElevenLabs returned no audio", empty=True)
        return data


def _http_failure(status: int) -> TextToSpeechError:
    reason = _REASONS.get(status)
    if reason is None:
        reason = (
            "ElevenLabs server error" if status >= 500 else "ElevenLabs request failed"
        )
    return TextToSpeechError(f"{reason} (HTTP {status})", status)


def from_settings(settings: Settings) -> ElevenLabs | None:
    """The ElevenLabs client, or None when audio is not configured."""
    if not (settings.elevenlabs_api_key and settings.elevenlabs_voice_id):
        return None
    return ElevenLabs(
        settings.elevenlabs_api_key,
        settings.elevenlabs_voice_id,
        settings.elevenlabs_model,
        settings.elevenlabs_speed,
    )


def file_name(voice: str, model: str, speed: str, text: str) -> str:
    key = f"{voice}|{model}|{speed}|{text}"
    return f"el_{hashlib.sha1(key.encode()).hexdigest()[:16]}.mp3"


def audio_text(note: Note, settings: Settings) -> str:
    """The text to record: "" when the note has none."""
    name = settings.field_audio_text
    return html_to_text(note[name]) if name in note.keys() else ""


def _name_for(settings: Settings, text: str) -> str:
    return file_name(
        settings.elevenlabs_voice_id,
        settings.elevenlabs_model,
        settings.elevenlabs_speed,
        text,
    )


def _stored(col: Collection, name: str) -> bool:
    path = Path(col.media.dir()) / name
    return path.is_file() and path.stat().st_size > 0


def _write(col: Collection, name: str, data: bytes) -> str:
    """col.media.write_data, which writes in place, without leftovers.

    A part of a file left by a failed write would later pass for the recording,
    so it is removed, unless there was a file of that name before.
    """
    path = Path(col.media.dir()) / name
    existed = path.exists()
    try:
        return col.media.write_data(name, data)
    except Exception:
        if not existed:
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                logger.warning(
                    "cannot remove a partly written recording: %s",
                    type(error).__name__,
                )
        raise


def _refusal(current: str, text: str) -> str | None:
    """Why text must not be recorded into a field that holds current, or None."""
    if not _REPLACEABLE.fullmatch(current):
        return _FOREIGN_CONTENT
    if len(text) > MAX_AUDIO_TEXT:
        return _TOO_LONG
    return None


def characters(col: Collection, settings: Settings, note_ids: Sequence[int]) -> int:
    """How many characters record would send to the API for these notes.

    Changes nothing and calls nothing. A text recorded already, or repeated
    among the notes, counts once at most; one that record refuses does not count.
    """
    field = settings.field_audio_file
    texts = {}
    for note_id in note_ids:
        note = load_notes(col, [note_id])[0]
        text = audio_text(note, settings)
        if text and field in note.keys() and not _refusal(note[field], text):
            texts[_name_for(settings, text)] = text
    return sum(len(text) for name, text in texts.items() if not _stored(col, name))


def _no_field(field: str) -> str:
    return f"the note type has no field {field!r}"


def _attach(
    col: Collection, settings: Settings, note_id: int, text: str, name: str
) -> str | None:
    """Put the recording of text into the note as it is now.

    Returns why it could not, or None. Only the audio file field is set.
    """
    try:
        note = col.get_note(note_id)
    except NotFoundError:
        return "the note was deleted while it was being recorded"
    field = settings.field_audio_file
    if field not in note.keys():
        return _no_field(field)
    # Another device may have filled it during the recording.
    if not _REPLACEABLE.fullmatch(note[field]):
        return _FOREIGN_CONTENT
    if audio_text(note, settings) != text:
        return "the audio text changed while it was being recorded; record it again"
    if note[field] != (sound := f"[sound:{name}]"):
        note[field] = sound
        col.update_note(note)
    return None


def record(
    col: Collection,
    settings: Settings,
    tts: TextToSpeech,
    note_ids: Sequence[int],
    sync: Callable[[], object] | None = None,
    rejected: MutableSet[int] | None = None,
) -> dict:
    """Record the audio text of every given note into its audio file field.

    Returns {recorded: [id], skipped: [id], failed: [{id, reason}]}; skipped
    notes have no text. An earlier recording in the audio file field is replaced,
    so the caller selects the notes and limits their number. A note whose field
    holds anything else, or whose text is longer than MAX_AUDIO_TEXT, is in
    failed without a request. An unknown id raises NotFound
    before anything is recorded. A failure that every following note would hit
    too (HTTP 401, 402 or 404, or no answer from the API) fails the rest of the
    notes with the same reason, without further requests.

    The requests are slow, and saving a note read before them would undo what
    another device changed meanwhile. So all files are made and stored first,
    with no note changed. Then sync is called, to bring such changes in, and each
    note is read again: its audio file field is set only if its audio text is
    still the recorded one. A note whose text changed, or that was deleted, is in
    failed; the file stays in the media folder.

    rejected, when given, is kept up to date: a note whose own request was
    refused for its input (HTTP 400 or 422, or an empty answer) is added, and a
    recorded note is removed. Other failures leave it as it is.

    Writes media files: call it in a session(media=True), with the working
    copy's resync as sync.
    """
    # One at a time: load_notes caps the length of a list, record does not.
    notes = [load_notes(col, [note_id])[0] for note_id in dict.fromkeys(note_ids)]
    field = settings.field_audio_file

    skipped, failed = [], []
    stored: list[tuple[int, str, str]] = []  # (note id, text, file name)
    stopped = None
    for note in notes:
        if stopped is not None:
            failed.append({"id": note.id, "reason": stopped})
            continue
        text = audio_text(note, settings)
        if not text:
            skipped.append(note.id)
            continue
        # Checked first: audio with nowhere to go is not worth paying for.
        if field not in note.keys():
            failed.append({"id": note.id, "reason": _no_field(field)})
            continue
        if reason := _refusal(note[field], text):
            failed.append({"id": note.id, "reason": reason})
            continue

        name = _name_for(settings, text)
        try:
            if not _stored(col, name):
                data = tts.synthesize(text)
                name = _write(col, name, data)
        except TextToSpeechError as error:
            logger.warning("no audio: %s", error)
            failed.append({"id": note.id, "reason": str(error)})
            if rejected is not None and (
                error.empty or error.status in _INPUT_STATUSES
            ):
                rejected.add(note.id)
            if error.unreachable or error.status in _FATAL_STATUSES:
                stopped = str(error)
            continue
        except (AnkiException, OSError) as error:
            logger.warning("cannot store a recording: %s", type(error).__name__)
            failed.append({"id": note.id, "reason": "cannot store the audio file"})
            continue

        stored.append((note.id, text, name))

    # The notes read above may be out of date by now: only their ids are used.
    if stored and sync is not None:
        sync()
    recorded = []
    for note_id, text, name in stored:
        if reason := _attach(col, settings, note_id, text, name):
            failed.append({"id": note_id, "reason": reason})
        else:
            recorded.append(note_id)
            if rejected is not None:
                rejected.discard(note_id)
    return {"recorded": recorded, "skipped": skipped, "failed": failed}
