"""MCP adapter: tools, /health and startup. No logic of its own."""

from __future__ import annotations

import datetime as dt
import logging
import sys
import zoneinfo
from collections.abc import Callable
from functools import partial
from typing import Annotated, TypeVar

import anyio.to_thread
from anki.collection import Collection
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AuthProvider
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import cards, phrases, similar, stats, writes
from .audio import TextToSpeech, from_settings
from .auth import build_auth
from .collection import WorkingCopy
from .config import Settings, load_settings, missing_server_settings
from .errors import BridgeError

PORT = 8000
_READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}
_WRITE = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "openWorldHint": False,
}
# Replaces what was in a field.
_OVERWRITE = _WRITE | {"destructiveHint": True}
# Also calls the text-to-speech API.
_ONLINE_WRITE = _WRITE | {"openWorldHint": True}
_ONLINE_OVERWRITE = _OVERWRITE | {"openWorldHint": True}
# None is a value of tts: audio is not configured.
_FROM_SETTINGS = object()

T = TypeVar("T")


def _reporting(action: Callable[[], T]) -> T:
    """Turn core errors into tool errors that start with their code."""
    try:
        return action()
    except BridgeError as error:
        raise ToolError(f"{error.code}: {error}") from error


def create_server(
    settings: Settings,
    working_copy: WorkingCopy,
    auth: AuthProvider,
    tts: TextToSpeech | None = _FROM_SETTINGS,
) -> FastMCP:
    # auth is required on purpose: there is no way to run this without it.
    if tts is _FROM_SETTINGS:
        tts = from_settings(settings)
    # Notes whose input the service rejected, for the life of the process. Used
    # only under the working copy lock.
    rejected: set[int] = set()
    mcp = FastMCP(
        "anki-bridge",
        auth=auth,
        # Unexpected errors must not carry internals or card content out.
        mask_error_details=True,
        instructions=(
            "Read and write access to the user's Anki collection: search and "
            "review statistics, adding cards, changing notes, suspending and "
            "tagging them, recording audio for them. Nothing can be deleted; "
            "to take a note out of reviews, suspend it. Recording audio is "
            "paid per character: add_cards records new cards unless "
            "record_audio is false; before record_audio, run it with dry_run "
            "to see the cost."
        ),
    )

    def in_session(operation: Callable[[Collection], T], media: bool = False) -> T:
        """With media, for an operation that writes media files and returns a
        dict: media is synced too, and the dict gains the outcome."""

        def run() -> T:
            session = working_copy.session(media=media)
            with session as col:
                result = operation(col)
            # Known only once the session has ended.
            return result | {"media": session.media} if media else result

        return _reporting(run)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request: Request) -> JSONResponse:
        """200 only when the sync server answers. No authentication."""
        if await anyio.to_thread.run_sync(working_copy.server_is_up):
            return JSONResponse({"status": "ok"})
        return JSONResponse({"status": "sync_server_unreachable"}, status_code=503)

    @mcp.tool(annotations=_READ_ONLY)
    def search_notes(query: str, limit: int = 20) -> dict:
        """Search notes with Anki search syntax, newest first, HTML stripped.

        Returns {total, notes}. total counts every match, also beyond limit,
        which is at most 100.
        """
        return in_session(lambda col: cards.search_notes(col, settings, query, limit))

    @mcp.tool(annotations=_READ_ONLY)
    def get_notes(ids: list[int]) -> list[dict]:
        """Full fields (raw HTML), tags and card statistics for up to 100 notes."""
        return in_session(lambda col: cards.get_notes(col, ids))

    @mcp.tool(annotations=_READ_ONLY)
    def daily_phrases(
        date: dt.date, n: int = 8, exclude: list[str] | None = None
    ) -> list[dict]:
        """Phrases to practise today: {id, en, pl, why}.

        why is "failed" (missed in the last 7 days and answered right since),
        "fresh" (interval of at least a few days but not yet mature, not missed
        in the last 7 days) or "passive" (well known on the card, not yet used
        actively). Fewer than n phrases come back when the groups run out.

        Pass today's date. Put phrases already used on recent days in exclude,
        as their "en" values. "en" is a word or an expression, not a whole
        sentence.
        """
        return in_session(
            lambda col: phrases.daily_phrases(col, settings, date, n, exclude or [])
        )

    @mcp.tool(annotations=_READ_ONLY)
    def week_stats(
        from_: Annotated[dt.date, Field(alias="from")], to: dt.date
    ) -> dict:
        """Review statistics for the days from..to, both included.

        prev_week is the period of the same length just before. minutes is the
        time spent answering; ratings counts the answers per button. retention
        is the share (0-1) of answers other than Again on review cards, also
        split into young and mature cards; null without such answers.
        minutes_per_day is the time spent on each day.

        mature counts the notes with a mature card at the start of from and at
        the end of to, by the interval each card had then; suspended cards do
        not count. by_deck and by_note_type give reviews and retention of the
        answers in the range per current deck and per note type, most reviews
        first.

        hard lists up to 10 notes with the most lapses over all time, whatever
        the range; failed_this_week up to 20 notes answered Again in the range,
        most failures first. Their items have wrong when the card shows a
        mistake.
        """
        return in_session(lambda col: stats.week_stats(col, settings, from_, to))

    @mcp.tool(annotations=_READ_ONLY)
    def today_status(days: int = 7) -> dict:
        """What the collection holds for today.

        queue is what Anki would still show today, deck limits applied. done
        means no learning or review cards are left; new cards do not count. A due
        card moved to a filtered deck outside the parent deck is only in overdue.
        overdue counts review cards due before today, new_waiting all new cards.

        studied is today's work: reviews (answers), new (cards answered for the
        first time ever) and minutes spent answering; suspended and buried cards
        are left out. forecast gives the cards due on each of the next days days
        after today (1 to 30, default 7), by the current schedule.

        last_review is the newest answer (UTC) that has been synced, or null.
        When it is old, a device has probably not synced and the other numbers
        may be incomplete.
        """
        return in_session(lambda col: stats.today_status(col, settings, days))

    @mcp.tool(annotations=_READ_ONLY)
    def find_similar(
        text: str, native: str | None = None, threshold: float | None = None
    ) -> list[dict]:
        """Existing notes similar to an English phrase, with a score of 0-100.

        native is the optional meaning in the user's language; a close match in
        either language counts.
        """
        return in_session(
            lambda col: similar.find_similar(col, settings, text, native, threshold)
        )

    @mcp.tool(annotations=_ONLINE_WRITE)
    def add_cards(deck: str, cards: list[dict], record_audio: bool = True) -> dict:
        """Add 1 to 50 new cards, skipping the ones the collection already has.

        deck is the full name of an existing deck: the parent deck of the
        collection or one below it (Parent::Child), not a filtered deck.

        Give plain text; the card HTML is built here. Each card is one of two
        shapes.

        Basic card: native, en and tags, plus exactly one of these:
        - example (and optionally note): a word card; en is the word or
          expression, example a sentence using it.
        - key: {en, native} (and optionally note): en is an English sentence,
          key the phrase it teaches and the meaning of that phrase.
        - wrong (and optionally rule): a mistake card; en is the correct
          sentence, wrong the mistaken one.
        - note: en with a remark.
        native is the meaning or sentence in the user's language, shown on the
        front. hint (optional) is shown under it. Bracketed text in native is
        refused except on key cards: put it in hint.

        Cloze card, for a mistake in one small word: cloze, hint and tags. cloze
        is the English sentence with that word as a gap, for example
        "She is good {{c1::at}} chess."; hint is a short meaning in the user's
        language.

        Both shapes take audio (optional): the text of the audio field, when it
        should not be the default (en; word card: en and example; cloze: the
        sentence without the gap markers). tags is a non-empty list of tags
        without spaces. Each text takes at most 500 characters, and so does the
        audio text, also when it is the default.

        record_audio (default true) records the audio text of the new notes
        with a text-to-speech service that is paid per character. When audio is
        not configured, the call is refused and nothing is added; pass false to
        add the cards without audio.

        Returns {added, skipped}: added holds the new note ids; each skipped
        item is {card, similar_to: [{id, score}]}, the card as given and the
        notes that already teach it. One invalid card refuses the whole call and
        nothing is added.

        With record_audio also audio: {recorded, failed: [{id, reason}],
        remaining} and media. remaining counts new notes beyond the per-call
        limit; record them with record_audio. The notes stay when audio fails.
        A note changed or deleted on another device during the recording may be
        in failed.
        media is "synced" when the files reached the sync server; otherwise
        ("skipped_not_initialised", "timeout" or "failed: reason") devices do
        not have them yet.
        """
        given = [
            {key: value for key, value in card.items() if value is not None}
            for card in cards
        ]
        return in_session(
            lambda col: writes.add_cards(
                col,
                settings,
                deck,
                given,
                tts=tts,
                record_audio=record_audio,
                sync=partial(working_copy.resync, col),
                rejected=rejected,
            ),
            media=record_audio,
        )

    @mcp.tool(annotations=_OVERWRITE)
    def update_note(
        note_id: Annotated[int, Field(alias="id")], fields: dict[str, str | None]
    ) -> dict:
        """Overwrite the front, back and/or audio text of one note.

        fields takes the keys front, back and audio. A value replaces the whole
        field and is raw field content (HTML), so read the note with get_notes
        first and keep the markup around what you change. For a cloze note front
        is the cloze text, which must keep every {{c1::...}}, {{c2::...}} gap it
        has, with something in each, and back is the hint.

        A value that leaves out a sound or image its field refers to is refused
        and nothing is saved.

        When you change the English, pass audio too; for cloze notes audio is
        the sentence en is read from. The note must still read to an English and
        a native text, otherwise nothing is saved.

        Returns the note as get_notes does, plus audio_outdated: true when the
        audio text changed, or when front or back changed and no audio was
        passed.
        """
        return in_session(
            lambda col: writes.update_note(col, settings, note_id, fields)
        )

    @mcp.tool(annotations=_WRITE)
    def suspend(note_ids: list[int]) -> dict:
        """Take up to 100 notes out of reviews by suspending all their cards.

        Returns {notes, cards_changed}.
        """
        return in_session(lambda col: writes.suspend(col, note_ids))

    @mcp.tool(annotations=_WRITE)
    def unsuspend(note_ids: list[int]) -> dict:
        """Bring up to 100 notes back by unsuspending all their cards.

        Returns {notes, cards_changed}.
        """
        return in_session(lambda col: writes.unsuspend(col, note_ids))

    @mcp.tool(annotations=_WRITE)
    def add_tags(note_ids: list[int], tags: list[str]) -> dict:
        """Add tags (no spaces inside a tag) to up to 100 notes.

        Returns {notes_changed}.
        """
        return in_session(lambda col: writes.add_tags(col, note_ids, tags))

    @mcp.tool(annotations=_WRITE)
    def remove_tags(note_ids: list[int], tags: list[str]) -> dict:
        """Remove tags from up to 100 notes. The notes themselves stay.

        Case is ignored, and subtags go too: removing "a" also removes "a::b".
        Returns {notes_changed}.
        """
        return in_session(lambda col: writes.remove_tags(col, note_ids, tags))

    @mcp.tool(annotations=_ONLINE_OVERWRITE)
    def record_audio(
        note_ids: list[int] | None = None,
        query: str | None = None,
        dry_run: bool = False,
    ) -> dict:
        """Record audio for notes with a text-to-speech service.

        This costs money: it is paid per character. Run it with dry_run first
        and tell the user the cost.

        By default it takes the notes under the parent deck, basic and cloze,
        that have no recording yet and have audio text; notes without audio text
        are not selected. Notes known to fail are taken last: first those whose
        input the service rejected since the server started, then those with a
        too long audio text. query (Anki search syntax) narrows that selection
        and cannot widen it. note_ids (up to 100) picks notes instead, and
        records them again even when they have a recording; pass note_ids or
        query, not both. One call records a limited number of notes.

        Only a recording made by this tool is replaced: a note whose audio file
        field holds anything else is left alone and is in failed (in skipped if
        it has no audio text either). A note whose
        audio text is over 500 characters is in failed too, without a request.

        Returns {recorded, skipped, failed: [{id, reason}], remaining, media}:
        skipped happens only with note_ids and holds the notes without audio
        text. remaining counts the selected notes beyond this call, so it
        reaches 0 when everything that can be recorded is, unless more notes
        are known to fail than one call takes. If a call records nothing, do not
        keep calling until remaining is 0: report the failures. media is "synced" when the files
        reached the sync server. A note whose audio text changed, or that was
        deleted, on another device during the recording is in failed and is left
        as that device had it.

        dry_run records and changes nothing: recorded, skipped and failed are
        empty, remaining counts every selected note, characters is what one call
        without dry_run would send to the service, and there is no media.
        """
        return in_session(
            lambda col: writes.record_audio(
                col,
                settings,
                tts,
                note_ids,
                query,
                dry_run,
                sync=partial(working_copy.resync, col),
                rejected=rejected,
            ),
            media=not dry_run,
        )

    @mcp.tool(annotations={"openWorldHint": False})
    def sync_now() -> dict:
        """Sync the working copy with the sync server. For diagnostics."""
        return _reporting(working_copy.sync_now)

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    if missing := missing_server_settings(settings):
        sys.exit(f"ERROR: set {', '.join(missing)} (see .env.example)")
    # An unknown name would silently mean UTC, and the offset is synced into the
    # collection.
    if settings.time_zone not in zoneinfo.available_timezones():
        sys.exit("ERROR: TZ is not a tz database name such as Europe/London")
    working_copy = WorkingCopy(
        settings.data_dir,
        settings.sync_url,
        settings.sync_user,
        settings.sync_password,
    )
    mcp = create_server(settings, working_copy, build_auth(settings))
    mcp.run(
        transport="http",
        host="0.0.0.0",
        port=PORT,
        path="/mcp",
        stateless_http=True,
        show_banner=False,
        # Access logs would record OAuth codes from callback query strings.
        uvicorn_config={"access_log": False},
    )


if __name__ == "__main__":
    main()
