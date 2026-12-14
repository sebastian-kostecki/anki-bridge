"""Working copy of the collection: one lock, sync before and after.

The working copy is disposable. The only full sync ever performed is a full
DOWNLOAD into a working copy that holds nothing unsynced: a first start, a
wiped volume, or a schema change made elsewhere. There is no code path that
uploads a collection. A copy with unsynced changes, or a server whose
collection is empty, needs a person: FullSyncRequired.

The lock holds across processes (a thread lock and a file lock in the data
directory), so the one-off media command never opens the collection while the
server does. Nothing is synced back when nothing changed. A session that makes
slow requests syncs once more before it writes (resync), so that it does not
save over what other devices did meanwhile.

Media is synced only by sessions that write media and by sync_now, and only
once the one-off first download has finished on this copy. A media sync from a
copy that lost files would delete them on the server and then on every device,
so none starts while the media database lists a file that is missing or empty.
"""

from __future__ import annotations

import fcntl
import logging
import sqlite3
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import IO

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.errors import AnkiException, NetworkError, SyncError, SyncErrorKind
from anki.sync import SyncAuth, SyncOutput

from .errors import Busy, FullSyncRequired, SyncFailed

logger = logging.getLogger(__name__)

UP_TO_DATE = "up_to_date"
DOWNLOADED = "downloaded"

# Media outcomes. A failure reads "failed: <reason>".
MEDIA_SYNCED = "synced"
MEDIA_NOT_INITIALISED = "skipped_not_initialised"
MEDIA_TIMEOUT = "timeout"
MEDIA_FAILED = "failed"

# Seconds. Read at call time.
LOCK_TIMEOUT = 60.0
MEDIA_SYNC_TIMEOUT = 120.0
_POLL_INTERVAL = 0.1

# Names in the data directory.
_COLLECTION = "collection.anki2"
_MEDIA_FOLDER = "collection.media"
_MEDIA_DB = "collection.media.db2"
_LOCK_FILE = ".lock"
_MEDIA_MARKER = ".media_initialised"

# What the library asks for when a download can resolve it. FULL_UPLOAD (the
# server's collection is empty) is deliberately not here.
_DOWNLOADABLE = (SyncOutput.FULL_SYNC, SyncOutput.FULL_DOWNLOAD)

_FULL_SYNC_MESSAGE = (
    "A full sync is needed and this service cannot do it without losing data: "
    "either the anki-mcp working copy holds unsynced changes or the sync "
    "server's collection is empty. Check the collection in Anki desktop and "
    "sync it; if the working copy's changes can be discarded, delete its "
    "volume so that it is downloaded again, then run the one-off media "
    "download (python -m anki_bridge.media_sync) again."
)

_MEDIA_GUARD_MESSAGE = (
    "Media cannot be synced safely: the working copy's media database lists "
    "files that are missing or empty, or it cannot be read, and syncing could "
    "delete them on every device. Delete the anki-mcp working copy volume and "
    "run the one-off media download (python -m anki_bridge.media_sync) again."
)

# Added to the reason of a failed sync: without it the caller takes the failure
# for "nothing happened" and does the same work again.
_SAVED_MESSAGE = (
    "the change is saved in the working copy but not synced yet. It will sync "
    "with the next call: do not repeat the operation."
)

_BUSY_MESSAGE = (
    "Another operation is still using the collection. Nothing was done; try "
    "again later."
)


def _nothing_unsynced(col: Collection) -> bool:
    """True when replacing the working copy with a download loses nothing."""
    # mod equals ls (last sync) until something is changed locally.
    return _is_pristine(col) or bool(col.db.scalar("select mod = ls from col"))


def _is_pristine(col: Collection) -> bool:
    """True for a working copy that has never synced and holds nothing."""
    return (
        col.db.scalar("select ls from col") == 0
        and col.note_count() == 0
        and col.card_count() == 0
    )


def media_guard_ok(directory: str | Path) -> bool:
    """True when a media sync from this copy cannot delete files by mistake.

    A media sync takes a file that the media database lists, and that the
    folder lacks or holds empty, for one the user deleted.
    """
    directory = Path(directory)
    database = directory / _MEDIA_DB
    if not database.is_file():
        return True
    folder = directory / _MEDIA_FOLDER
    try:
        uri = database.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            # csum is null for a deletion that is already known.
            rows = db.execute("select fname from media where csum is not null")
            return all(
                (folder / name).is_file() and (folder / name).stat().st_size > 0
                for (name,) in rows
            )
    except (sqlite3.Error, OSError) as error:
        logger.warning("cannot check the media database: %s", type(error).__name__)
        return False


def _lock_file(handle: IO, deadline: float | None) -> None:
    """Lock the open file exclusively; closing it releases the lock."""
    if deadline is None:
        fcntl.flock(handle, fcntl.LOCK_EX)
        return
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise Busy(_BUSY_MESSAGE) from None
            time.sleep(_POLL_INTERVAL)


class Session:
    """What WorkingCopy.session() returns: `with` hands out the collection.

    media is the media outcome of a media session, set when the block has ended
    without an error. It stays None otherwise.
    """

    def __init__(self, working_copy: WorkingCopy, media: bool) -> None:
        self.media: str | None = None
        self._context = working_copy._run_session(self, media)

    def __enter__(self) -> Collection:
        return self._context.__enter__()

    def __exit__(self, *exc_info) -> bool | None:
        return self._context.__exit__(*exc_info)


class WorkingCopy:
    def __init__(
        self,
        directory: str | Path,
        endpoint: str,
        username: str,
        password: str,
    ) -> None:
        self._directory = Path(directory)
        self._path = self._directory / _COLLECTION
        self._endpoint = endpoint.rstrip("/") + "/"
        self._username = username
        self._password = password
        self._lock = threading.Lock()
        self._auth: SyncAuth | None = None

    def session(self, media: bool = False) -> Session:
        """Sync, hand out the collection, sync back. One caller at a time.

        If the body raises, nothing is synced back. A sync back that fails
        raises SyncFailed, which says that the change is saved: it stays in the
        working copy and goes out with the next call. Pass media=True when the
        body writes media files: the session then refuses to start (SyncFailed)
        if a media sync would be unsafe, syncs media after the collection, and
        reports how that went in the returned object's media attribute:

            session = working_copy.session(media=True)
            with session as col:
                ...
            session.media

        Raises Busy when the lock is not free within LOCK_TIMEOUT.
        """
        return Session(self, media)

    def resync(self, col: Collection) -> None:
        """Sync in the middle of a session, with the collection it handed out.

        For a body that waited for something slow and is about to change notes.
        What is unsynced goes out, even if the body fails later, and what other
        devices did comes in: after a schema change elsewhere that is a full
        download. Read notes, note types and decks again afterwards. Media is
        left to the end of the session. Raises SyncFailed, which says so when
        a change is saved but not synced, or FullSyncRequired.
        """
        self._sync_changes(col)

    def sync_now(self) -> dict:
        """Sync the collection and, once initialised, media."""
        with self._locked(LOCK_TIMEOUT), self._opened() as col:
            action = self._sync(col)
            result = {
                "status": "ok",
                "action": action,
                "notes": col.note_count(),
                "cards": col.card_count(),
            }
            result["media"] = (
                self._guarded_media_sync(col)
                if self._media_initialised()
                else MEDIA_NOT_INITIALISED
            )
            return result

    def first_media_sync(self) -> dict:
        """Download all media, then let tool calls sync media.

        Only for the one-off command: it waits for the lock and for the sync
        without a time limit. Returns {files_before, files}, the number of
        files in the media folder. Raises SyncFailed.
        """
        with self._locked(None), self._opened() as col:
            if not media_guard_ok(self._directory):
                raise SyncFailed(_MEDIA_GUARD_MESSAGE)
            # Drops a marker left over from a lost database, so that stopping
            # this run halfway does not count as initialised.
            self._media_initialised()
            before = self._media_file_count()
            self._media_sync(col, timeout=None)
            (self._directory / _MEDIA_MARKER).touch()
            return {"files_before": before, "files": self._media_file_count()}

    def server_is_up(self, timeout: float = 3.0) -> bool:
        try:
            with urllib.request.urlopen(self._endpoint + "health", timeout=timeout) as r:
                return r.status == 200
        except OSError:
            return False

    @contextmanager
    def _run_session(self, session: Session, media: bool) -> Iterator[Collection]:
        with self._locked(LOCK_TIMEOUT), self._opened() as col:
            self._sync(col)
            initialised = False
            if media:
                if not media_guard_ok(self._directory):
                    raise SyncFailed(_MEDIA_GUARD_MESSAGE)
                # Asked now: writing a file creates a missing media database.
                initialised = self._media_initialised()
            yield col
            if col.db.scalar("select mod != ls from col"):
                self._sync_changes(col)
            if media:
                session.media = (
                    self._guarded_media_sync(col)
                    if initialised
                    else MEDIA_NOT_INITIALISED
                )

    @contextmanager
    def _locked(self, timeout: float | None) -> Iterator[None]:
        """Hold the thread lock and the file lock. None waits without a limit."""
        deadline = None if timeout is None else time.monotonic() + timeout
        if not self._lock.acquire(timeout=-1 if timeout is None else timeout):
            raise Busy(_BUSY_MESSAGE)
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            with open(self._directory / _LOCK_FILE, "a") as handle:
                _lock_file(handle, deadline)
                yield
        finally:
            self._lock.release()

    @contextmanager
    def _opened(self) -> Iterator[Collection]:
        col = Collection(str(self._path))
        try:
            yield col
        finally:
            col.close()

    def _sync(self, col: Collection) -> str:
        with self._translating_errors():
            self._log_in(col)
            # Performs a normal sync itself and then reports NO_CHANGES.
            # FULL_* means that nothing was synced.
            out = col.sync_collection(self._auth, sync_media=False)
            if out.required == SyncOutput.NO_CHANGES:
                return UP_TO_DATE
            if out.required in _DOWNLOADABLE and _nothing_unsynced(col):
                self._full_download(col)
                return DOWNLOADED
        raise FullSyncRequired(_FULL_SYNC_MESSAGE)

    def _sync_changes(self, col: Collection) -> None:
        """_sync after the session's first one: a failure says what is saved."""
        try:
            self._sync(col)
        except SyncFailed as error:
            # The first sync left nothing unsynced, so this call made the change.
            # Unburying, which reads do too, does not move mod.
            if col.db.scalar("select mod != ls from col"):
                raise SyncFailed(f"{error}; {_SAVED_MESSAGE}") from error
            raise

    def _media_initialised(self) -> bool:
        """True once the first download finished and its database is there."""
        marker = self._directory / _MEDIA_MARKER
        if not marker.is_file():
            return False
        if (self._directory / _MEDIA_DB).is_file():
            return True
        # With the marker left, the empty database that the next written file
        # creates would turn a tool call into a full media download.
        marker.unlink()
        return False

    def _media_file_count(self) -> int:
        return sum(p.is_file() for p in (self._directory / _MEDIA_FOLDER).iterdir())

    def _guarded_media_sync(self, col: Collection) -> str:
        """The media outcome of a tool call. A failed sync is not raised."""
        if not media_guard_ok(self._directory):
            logger.warning("media sync refused: files are missing or unreadable")
            return f"{MEDIA_FAILED}: {_MEDIA_GUARD_MESSAGE}"
        try:
            finished = self._media_sync(col, MEDIA_SYNC_TIMEOUT)
        except SyncFailed as error:
            return f"{MEDIA_FAILED}: {error}"
        if finished:
            return MEDIA_SYNCED
        logger.warning("media sync did not finish in time")
        return MEDIA_TIMEOUT

    def _media_sync(self, col: Collection, timeout: float | None) -> bool:
        """Run a media sync and wait for it; False when the time ran out.

        Closing the collection aborts a sync that is still running. Files not
        uploaded by then stay marked for the next one.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._translating_errors():
            self._log_in(col)
            col.sync_media(self._auth)
            # The status call raises the error of a failed sync.
            while col.media_sync_status().active:
                if deadline is not None and time.monotonic() >= deadline:
                    return False
                time.sleep(_POLL_INTERVAL)
        return True

    def _log_in(self, col: Collection) -> None:
        if self._auth is None:
            self._auth = col.sync_login(self._username, self._password, self._endpoint)

    @contextmanager
    def _translating_errors(self) -> Iterator[None]:
        """Turn the library's sync errors into SyncFailed."""
        try:
            yield
        except NetworkError as error:
            logger.warning("sync server unreachable: %s", error)
            raise SyncFailed("cannot reach the sync server") from error
        except SyncError as error:
            if error.kind == SyncErrorKind.AUTH:
                self._auth = None  # log in again next time
                raise SyncFailed("the sync server rejected the login") from error
            raise SyncFailed(str(error)) from error
        except AnkiException as error:
            logger.exception("sync failed")
            raise SyncFailed(f"sync failed ({type(error).__name__})") from error

    def _full_download(self, col: Collection) -> None:
        logger.info("nothing unsynced here: downloading the collection")
        col.close_for_full_sync()
        try:
            # Without a server_usn the library leaves media alone.
            col.full_upload_or_download(
                auth=self._auth, server_usn=None, upload=False
            )
        finally:
            col.reopen(after_full_sync=True)
