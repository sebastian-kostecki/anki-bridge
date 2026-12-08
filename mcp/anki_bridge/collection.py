"""Working copy of the collection: one process-wide lock, sync before and after.

The working copy is disposable. The only full sync ever performed is a full
DOWNLOAD into a working copy that holds nothing unsynced: a first start, a
wiped volume, or a schema change made elsewhere. There is no code path that
uploads a collection. A copy with unsynced changes, or a server whose
collection is empty, needs a person: FullSyncRequired.

Media is never synced: no tool reads or writes it, and a media sync from a copy
that lost files would delete them on the server and then on every device.
"""

from __future__ import annotations

import logging
import threading
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.errors import AnkiException, NetworkError, SyncError, SyncErrorKind
from anki.sync import SyncAuth, SyncOutput

from .errors import FullSyncRequired, SyncFailed

logger = logging.getLogger(__name__)

UP_TO_DATE = "up_to_date"
DOWNLOADED = "downloaded"

# What the library asks for when a download can resolve it. FULL_UPLOAD (the
# server's collection is empty) is deliberately not here.
_DOWNLOADABLE = (SyncOutput.FULL_SYNC, SyncOutput.FULL_DOWNLOAD)

_FULL_SYNC_MESSAGE = (
    "A full sync is needed and this service cannot do it without losing data: "
    "either the anki-mcp working copy holds unsynced changes or the sync "
    "server's collection is empty. Check the collection in Anki desktop and "
    "sync it; if the working copy's changes can be discarded, delete its "
    "volume so that it is downloaded again."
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


class WorkingCopy:
    def __init__(
        self,
        directory: str | Path,
        endpoint: str,
        username: str,
        password: str,
    ) -> None:
        self._path = Path(directory) / "collection.anki2"
        self._endpoint = endpoint.rstrip("/") + "/"
        self._username = username
        self._password = password
        self._lock = threading.Lock()
        self._auth: SyncAuth | None = None

    @contextmanager
    def session(self) -> Iterator[Collection]:
        """Sync, hand out the collection, sync back. One caller at a time.

        If the body raises, nothing is synced back.
        """
        with self._lock, self._opened() as col:
            self._sync(col)
            yield col
            self._sync(col)

    def sync_now(self) -> dict:
        with self._lock, self._opened() as col:
            action = self._sync(col)
            return {
                "status": "ok",
                "action": action,
                "notes": col.note_count(),
                "cards": col.card_count(),
            }

    def server_is_up(self, timeout: float = 3.0) -> bool:
        try:
            with urllib.request.urlopen(self._endpoint + "health", timeout=timeout) as r:
                return r.status == 200
        except OSError:
            return False

    @contextmanager
    def _opened(self) -> Iterator[Collection]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        col = Collection(str(self._path))
        try:
            yield col
        finally:
            col.close()

    def _sync(self, col: Collection) -> str:
        try:
            if self._auth is None:
                self._auth = col.sync_login(
                    self._username, self._password, self._endpoint
                )
            # Performs a normal sync itself and then reports NO_CHANGES.
            # FULL_* means that nothing was synced.
            out = col.sync_collection(self._auth, sync_media=False)
            if out.required == SyncOutput.NO_CHANGES:
                return UP_TO_DATE
            if out.required in _DOWNLOADABLE and _nothing_unsynced(col):
                self._full_download(col)
                return DOWNLOADED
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
        raise FullSyncRequired(_FULL_SYNC_MESSAGE)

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
