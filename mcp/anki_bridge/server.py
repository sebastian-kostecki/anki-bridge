"""MCP adapter: tools, /health and startup. No logic of its own."""

from __future__ import annotations

import datetime as dt
import logging
import sys
import zoneinfo
from collections.abc import Callable
from typing import Annotated, TypeVar

import anyio.to_thread
from anki.collection import Collection
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AuthProvider
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import cards, phrases, similar, stats
from .auth import build_auth
from .collection import WorkingCopy
from .config import Settings, load_settings, missing_server_settings
from .errors import BridgeError

PORT = 8000
_READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}

T = TypeVar("T")


def _reporting(action: Callable[[], T]) -> T:
    """Turn core errors into tool errors that start with their code."""
    try:
        return action()
    except BridgeError as error:
        raise ToolError(f"{error.code}: {error}") from error


def create_server(
    settings: Settings, working_copy: WorkingCopy, auth: AuthProvider
) -> FastMCP:
    # auth is required on purpose: there is no way to run this without it.
    mcp = FastMCP(
        "anki-bridge",
        auth=auth,
        # Unexpected errors must not carry internals or card content out.
        mask_error_details=True,
        instructions="Read access to the user's Anki collection.",
    )

    def read(operation: Callable[[Collection], T]) -> T:
        def run() -> T:
            with working_copy.session() as col:
                return operation(col)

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
        return read(lambda col: cards.search_notes(col, settings, query, limit))

    @mcp.tool(annotations=_READ_ONLY)
    def get_notes(ids: list[int]) -> list[dict]:
        """Full fields (raw HTML), tags and card statistics for up to 100 notes."""
        return read(lambda col: cards.get_notes(col, ids))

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
        return read(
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

        hard lists up to 10 notes with the most lapses over all time, whatever
        the range; failed_this_week up to 20 notes answered Again in the range,
        most failures first. Their items have wrong when the card shows a
        mistake.
        """
        return read(lambda col: stats.week_stats(col, settings, from_, to))

    @mcp.tool(annotations=_READ_ONLY)
    def today_status() -> dict:
        """What the collection holds for today.

        queue is what Anki would still show today, deck limits applied. done
        means no learning or review cards are left; new cards do not count. A due
        card moved to a filtered deck outside the parent deck is only in overdue.
        overdue counts review cards due before today, new_waiting all new cards.

        last_review is the newest answer (UTC) that has been synced, or null.
        When it is old, a device has probably not synced and the other numbers
        may be incomplete.
        """
        return read(lambda col: stats.today_status(col, settings))

    @mcp.tool(annotations=_READ_ONLY)
    def find_similar(
        text: str, native: str | None = None, threshold: float | None = None
    ) -> list[dict]:
        """Existing notes similar to an English phrase, with a score of 0-100.

        native is the optional meaning in the user's language; a close match in
        either language counts.
        """
        return read(
            lambda col: similar.find_similar(col, settings, text, native, threshold)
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
