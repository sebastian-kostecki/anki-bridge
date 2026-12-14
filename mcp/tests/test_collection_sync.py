"""The working copy against a real sync server, including the full-sync guard."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

# anki.collection must be imported before other anki modules.
from anki.collection import Collection

from anki_bridge import collection as collection_module
from anki_bridge.collection import (
    DOWNLOADED,
    MEDIA_NOT_INITIALISED,
    MEDIA_SYNCED,
    MEDIA_TIMEOUT,
    UP_TO_DATE,
    WorkingCopy,
    media_guard_ok,
)
from anki_bridge.errors import Busy, FullSyncRequired, SyncFailed

from conftest import SYNC_PASSWORD, SYNC_USER


class Desktop:
    """Stands in for the user's Anki: the only side that may upload."""

    def __init__(self, directory: Path, url: str) -> None:
        directory.mkdir()
        self.col = Collection(str(directory / "collection.anki2"))
        self.auth = self.col.sync_login(SYNC_USER, SYNC_PASSWORD, url)

    def add(self, text: str) -> None:
        note = self.col.new_note(self.col.models.by_name("Basic"))
        note["Front"], note["Back"] = text, "back"
        self.col.add_note(note, self.col.decks.id("Angielski"))

    def sync(self) -> None:
        """A normal sync, or an upload when a full sync is needed."""
        out = self.col.sync_collection(self.auth, sync_media=True)
        if out.required != out.NO_CHANGES:
            self.col.close_for_full_sync()
            self.col.full_upload_or_download(
                auth=self.auth, server_usn=out.server_media_usn, upload=True
            )
            self.col.reopen(after_full_sync=True)
        while self.col.media_sync_status().active:
            pass

    def sync_down(self) -> None:
        """First sync of another device: download everything, media included."""
        out = self.col.sync_collection(self.auth, sync_media=False)
        self.col.close_for_full_sync()
        self.col.full_upload_or_download(
            auth=self.auth, server_usn=out.server_media_usn, upload=False
        )
        self.col.reopen(after_full_sync=True)
        while self.col.media_sync_status().active:
            time.sleep(0.05)

    def change_schema(self) -> None:
        notetype = self.col.models.by_name("Basic")
        self.col.models.add_field(notetype, self.col.models.new_field("Extra"))
        self.col.models.update_dict(notetype)


def copy_of(directory: Path, url: str, password: str = SYNC_PASSWORD) -> WorkingCopy:
    return WorkingCopy(directory, url, SYNC_USER, password)


def fronts(directory: Path) -> list[str]:
    col = Collection(str(directory / "collection.anki2"))
    try:
        return sorted(col.get_note(i).fields[0] for i in col.find_notes(""))
    finally:
        col.close()


@pytest.fixture
def desktop(tmp_path, sync_server):
    desktop = Desktop(tmp_path / "desktop", sync_server)
    desktop.add("one")
    desktop.col.media.write_data("sound.mp3", b"ID3synthetic")
    desktop.sync()
    yield desktop
    desktop.col.close()


def test_first_start_downloads_the_collection(tmp_path, sync_server, desktop):
    working = copy_of(tmp_path / "copy", sync_server)

    assert working.sync_now() == {
        "status": "ok",
        "action": DOWNLOADED,
        "notes": 1,
        "cards": 1,
        "media": MEDIA_NOT_INITIALISED,
    }
    assert working.sync_now()["action"] == UP_TO_DATE


def initialised_copy(directory: Path, url: str) -> WorkingCopy:
    """A copy on which the one-off media download has finished."""
    working = copy_of(directory, url)
    working.first_media_sync()
    return working


def media_files(directory: Path) -> dict[str, bytes]:
    folder = directory / "collection.media"
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def damage(directory: Path, how: str) -> None:
    """Lose the content of sound.mp3 in a copy's media folder."""
    folder = directory / "collection.media"
    if how == "missing":
        (folder / "sound.mp3").unlink()
    else:
        (folder / "sound.mp3").write_bytes(b"")
    # The library rescans a folder only when its time stamp changed, and that
    # stamp is too coarse for a test that is this fast.
    past = time.time() - 60
    os.utime(folder, (past, past))


@pytest.mark.parametrize("how", ["missing", "empty"])
def test_media_sync_is_refused_when_a_listed_file_is_gone(
    tmp_path, sync_server, desktop, how
):
    """A copy that lost media files must not delete them from the server."""
    directory = tmp_path / "copy"
    working = initialised_copy(directory, sync_server)
    damage(directory, how)

    with pytest.raises(SyncFailed, match="missing or empty"):
        with working.session(media=True):
            pytest.fail("the operation must not run")
    assert working.sync_now()["media"].startswith("failed: ")

    desktop.sync()
    assert media_files(tmp_path / "desktop")["sound.mp3"] == b"ID3synthetic"


def test_media_lost_during_a_session_is_not_synced(tmp_path, sync_server, desktop):
    directory = tmp_path / "copy"
    working = initialised_copy(directory, sync_server)

    session = working.session(media=True)
    with session:
        damage(directory, "missing")

    assert session.media.startswith("failed: ")
    desktop.sync()
    assert media_files(tmp_path / "desktop")["sound.mp3"] == b"ID3synthetic"


def test_first_media_sync_downloads_everything_and_marks_the_copy(
    tmp_path, sync_server, desktop
):
    directory = tmp_path / "copy"
    working = copy_of(directory, sync_server)

    assert working.first_media_sync() == {"files_before": 0, "files": 1}

    assert media_files(directory) == {"sound.mp3": b"ID3synthetic"}
    assert (directory / ".media_initialised").is_file()
    assert working.sync_now()["media"] == MEDIA_SYNCED


def test_media_is_not_synced_before_the_first_download(tmp_path, sync_server, desktop):
    directory = tmp_path / "copy"
    working = copy_of(directory, sync_server)

    assert working.sync_now()["media"] == MEDIA_NOT_INITIALISED
    session = working.session(media=True)
    with session:
        pass

    assert session.media == MEDIA_NOT_INITIALISED
    assert media_files(directory) == {}


def test_media_marker_without_its_database_downloads_nothing(
    tmp_path, sync_server, desktop
):
    directory = tmp_path / "copy"
    working = initialised_copy(directory, sync_server)
    (directory / "collection.media.db2").unlink()
    desktop.col.media.write_data("later.mp3", b"ID3later")
    desktop.sync()

    assert working.sync_now()["media"] == MEDIA_NOT_INITIALISED
    session = working.session(media=True)
    with session as col:
        # This creates a new, empty media database.
        col.media.write_data("new.mp3", b"ID3new")

    assert session.media == MEDIA_NOT_INITIALISED
    assert working.sync_now()["media"] == MEDIA_NOT_INITIALISED
    assert "later.mp3" not in media_files(directory)


def test_media_written_in_a_session_reaches_another_client(
    tmp_path, sync_server, desktop
):
    working = initialised_copy(tmp_path / "copy", sync_server)

    session = working.session(media=True)
    with session as col:
        name = col.media.write_data("new.mp3", b"ID3new")

    assert session.media == MEDIA_SYNCED
    desktop.sync()
    assert media_files(tmp_path / "desktop")[name] == b"ID3new"


def test_a_failed_media_sync_is_reported_not_raised(
    tmp_path, stoppable_sync_server, desktop
):
    working = initialised_copy(tmp_path / "copy", stoppable_sync_server.url)

    session = working.session(media=True)
    with session as col:
        # Media only: there is no collection sync back to fail first.
        col.media.write_data("new.mp3", b"ID3new")
        stoppable_sync_server.stop()

    assert session.media.startswith("failed: ")


def test_a_media_sync_that_runs_out_of_time_is_reported_not_raised(
    tmp_path, sync_server, desktop, monkeypatch
):
    working = initialised_copy(tmp_path / "copy", sync_server)
    monkeypatch.setattr(collection_module, "MEDIA_SYNC_TIMEOUT", 0)

    session = working.session(media=True)
    with session as col:
        col.media.write_data("new.mp3", b"ID3new")
        # A sync that never finishes, however fast the server is.
        monkeypatch.setattr(
            col, "media_sync_status", lambda: SimpleNamespace(active=True)
        )

    assert session.media == MEDIA_TIMEOUT


def test_a_media_database_that_cannot_be_read_is_refused(tmp_path):
    (tmp_path / "collection.media").mkdir()
    (tmp_path / "collection.media.db2").write_bytes(b"not an SQLite database\n" * 100)

    assert media_guard_ok(tmp_path) is False


def test_a_read_session_does_not_sync_back(tmp_path, stoppable_sync_server, desktop):
    working = copy_of(tmp_path / "copy", stoppable_sync_server.url)
    working.sync_now()

    with working.session() as col:
        stoppable_sync_server.stop()
        assert col.note_count() == 1


def test_a_write_session_syncs_back(tmp_path, sync_server, desktop):
    working = copy_of(tmp_path / "copy", sync_server)

    with working.session() as col:
        col.set_config("synthetic", True)

    desktop.sync()
    assert desktop.col.get_config("synthetic") is True


def test_a_write_session_that_cannot_sync_back_fails(
    tmp_path, stoppable_sync_server, desktop
):
    working = copy_of(tmp_path / "copy", stoppable_sync_server.url)
    working.sync_now()

    with pytest.raises(SyncFailed, match="cannot reach"):
        with working.session() as col:
            col.set_config("synthetic", True)
            stoppable_sync_server.stop()


# What a failed sync says about changes that are saved but not synced.

SAVED = "the change is saved .* do not repeat the operation"


def test_a_failed_sync_back_says_the_change_is_saved(
    tmp_path, stoppable_sync_server, desktop
):
    working = copy_of(tmp_path / "copy", stoppable_sync_server.url)
    working.sync_now()

    with pytest.raises(SyncFailed, match=f"cannot reach .*{SAVED}") as error:
        with working.session() as col:
            col.set_config("synthetic", True)
            stoppable_sync_server.stop()

    assert error.value.code == "sync_failed"
    col = Collection(str(tmp_path / "copy" / "collection.anki2"))
    try:
        assert col.get_config("synthetic") is True
    finally:
        col.close()

    # The next call does nothing: its first sync fails, so it claims nothing.
    with pytest.raises(SyncFailed) as error:
        with working.session():
            pytest.fail("the operation must not run")
    assert str(error.value) == "cannot reach the sync server"


@pytest.mark.parametrize("changed", [True, False], ids=["changed", "unchanged"])
def test_a_failed_resync_claims_only_a_change_that_was_made(
    tmp_path, stoppable_sync_server, desktop, changed
):
    working = copy_of(tmp_path / "copy", stoppable_sync_server.url)
    working.sync_now()

    with pytest.raises(SyncFailed) as error:
        with working.session() as col:
            if changed:
                col.set_config("synthetic", True)
            stoppable_sync_server.stop()
            working.resync(col)

    message = str(error.value)
    assert message.startswith("cannot reach the sync server")
    assert ("the change is saved" in message) is changed
    assert ("do not repeat" in message) is changed


def test_the_file_lock_blocks_a_second_copy(
    tmp_path, sync_server, desktop, monkeypatch
):
    """The one-off command waits for the server, however long that takes."""
    directory = tmp_path / "copy"
    first = copy_of(directory, sync_server)
    first.sync_now()
    monkeypatch.setattr(collection_module, "LOCK_TIMEOUT", 0.2)
    second = copy_of(directory, sync_server)
    results = []
    thread = threading.Thread(
        target=lambda: results.append(second.first_media_sync()), daemon=True
    )

    with first.session():
        thread.start()
        thread.join(1.0)
        assert thread.is_alive()
        assert not (directory / ".media_initialised").exists()

    thread.join(30)
    assert results == [{"files_before": 0, "files": 1}]


@pytest.mark.parametrize("shared", [True, False], ids=["thread_lock", "file_lock"])
def test_a_call_that_cannot_get_the_lock_is_busy(
    tmp_path, sync_server, desktop, monkeypatch, shared
):
    directory = tmp_path / "copy"
    first = copy_of(directory, sync_server)
    second = first if shared else copy_of(directory, sync_server)
    monkeypatch.setattr(collection_module, "LOCK_TIMEOUT", 0.2)
    ran, raised = [], []

    def call() -> None:
        try:
            with second.session():
                ran.append(True)
        except Busy as error:
            raised.append(error.code)

    thread = threading.Thread(target=call, daemon=True)
    with first.session():
        thread.start()
        thread.join(10)
        assert raised == ["busy"]

    thread.join(10)
    assert ran == []


def test_changes_arrive_through_normal_sync(tmp_path, sync_server, desktop):
    working = copy_of(tmp_path / "copy", sync_server)
    working.sync_now()
    desktop.add("two")
    desktop.sync()

    with working.session() as col:
        assert col.note_count() == 2


def test_wiped_working_copy_is_downloaded_again(tmp_path, sync_server, desktop):
    working = copy_of(tmp_path / "copy", sync_server)
    working.sync_now()
    for path in (tmp_path / "copy").glob("collection.anki2*"):
        path.unlink()

    assert working.sync_now()["action"] == DOWNLOADED


def test_schema_change_on_desktop_is_downloaded(
    tmp_path, sync_server, desktop, caplog
):
    working = copy_of(tmp_path / "copy", sync_server)
    working.sync_now()
    desktop.change_schema()
    desktop.add("two")
    desktop.sync()

    with caplog.at_level(logging.INFO, logger="anki_bridge.collection"):
        with working.session() as col:
            assert col.note_count() == 2

    assert "downloading the collection" in caplog.text


def test_unsynced_note_survives_a_schema_change(tmp_path, sync_server, desktop):
    working = copy_of(tmp_path / "copy", sync_server)
    working.sync_now()
    col = Collection(str(tmp_path / "copy" / "collection.anki2"))
    note = col.new_note(col.models.by_name("Basic"))
    note["Front"] = "local only"
    col.add_note(note, 1)
    col.close()
    desktop.change_schema()
    desktop.add("two")
    desktop.sync()

    for _ in range(2):
        with pytest.raises(FullSyncRequired):
            with working.session():
                pytest.fail("the operation must not run")

    assert fronts(tmp_path / "copy") == ["local only", "one"]


def test_a_copy_with_data_is_never_uploaded(tmp_path, desktop, sync_server):
    """A server that lost its data must stay empty."""
    working = copy_of(tmp_path / "copy", sync_server)
    working.sync_now()
    # Make the server empty while the working copy still has the note.
    desktop.col.remove_notes(desktop.col.find_notes(""))
    desktop.change_schema()
    desktop.sync()

    with pytest.raises(FullSyncRequired):
        working.sync_now()

    # The server is still as the desktop left it.
    out = desktop.col.sync_collection(desktop.auth, sync_media=False)
    assert out.required == out.NO_CHANGES
    assert desktop.col.note_count() == 0
    assert fronts(tmp_path / "copy") == ["one"]


def test_a_synced_copy_without_cards_is_downloaded_again(
    tmp_path, sync_server, desktop
):
    working = copy_of(tmp_path / "copy", sync_server)
    working.sync_now()
    desktop.col.remove_notes(desktop.col.find_notes(""))
    desktop.sync()
    working.sync_now()  # the copy now holds no cards, but it has synced before
    desktop.change_schema()
    desktop.add("two")
    desktop.sync()

    assert working.sync_now()["action"] == DOWNLOADED
    assert fronts(tmp_path / "copy") == ["two"]


def test_unsynced_local_data_is_not_overwritten(tmp_path, sync_server, desktop):
    """A copy that has notes but never synced is not "empty": no download."""
    directory = tmp_path / "copy"
    directory.mkdir()
    col = Collection(str(directory / "collection.anki2"))
    note = col.new_note(col.models.by_name("Basic"))
    note["Front"] = "local only"
    col.add_note(note, 1)
    col.close()

    with pytest.raises(FullSyncRequired):
        copy_of(directory, sync_server).sync_now()

    assert fronts(directory) == ["local only"]


def test_empty_server_then_first_upload(tmp_path, sync_server):
    working = copy_of(tmp_path / "copy", sync_server)
    assert working.sync_now()["action"] == UP_TO_DATE

    desktop = Desktop(tmp_path / "desktop", sync_server)
    desktop.add("one")
    desktop.sync()
    desktop.col.close()

    assert working.sync_now()["action"] == DOWNLOADED


def test_nothing_is_synced_back_when_the_operation_fails(
    tmp_path, sync_server, desktop
):
    working = copy_of(tmp_path / "copy", sync_server)
    with pytest.raises(RuntimeError):
        with working.session() as col:
            col.set_config("synthetic", True)
            raise RuntimeError

    desktop.sync()
    assert desktop.col.get_config("synthetic") is None


def test_wrong_password(tmp_path, sync_server):
    with pytest.raises(SyncFailed, match="rejected the login") as error:
        copy_of(tmp_path / "copy", sync_server, "wrong-password").sync_now()
    assert "wrong-password" not in str(error.value)


def test_unreachable_server(tmp_path):
    working = copy_of(tmp_path / "copy", "http://127.0.0.1:1/")
    with pytest.raises(SyncFailed, match="cannot reach"):
        working.sync_now()
    assert working.server_is_up() is False


def test_health_of_a_running_server(tmp_path, sync_server):
    assert copy_of(tmp_path / "copy", sync_server).server_is_up() is True


# The one-off command, run as its own process.


def run_media_sync(directory: Path, env: dict) -> subprocess.CompletedProcess:
    """python -m anki_bridge.media_sync with these settings and no others: a
    new working directory, so no config.yaml, and nothing of this environment."""
    directory.mkdir()
    package_root = Path(collection_module.__file__).parents[1]
    return subprocess.run(
        [sys.executable, "-m", "anki_bridge.media_sync"],
        cwd=directory,
        env=env | {"PYTHONPATH": str(package_root)},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_media_sync_command_downloads_and_prints_counts(
    tmp_path, sync_server, desktop
):
    env = {
        "SYNC_URL": sync_server,
        "ANKI_SYNC_USER": SYNC_USER,
        "ANKI_SYNC_PASSWORD": SYNC_PASSWORD,
        "MCP_DATA_DIR": str(tmp_path / "copy"),
    }

    result = run_media_sync(tmp_path / "cwd", env)

    assert result.returncode == 0, result.stderr
    assert result.stdout == "media synced: 1 files in the media folder (0 before)\n"
    assert (tmp_path / "copy" / ".media_initialised").is_file()
    assert SYNC_PASSWORD not in result.stdout + result.stderr


def test_the_media_sync_command_names_a_missing_setting(tmp_path):
    env = {"ANKI_SYNC_USER": SYNC_USER, "MCP_DATA_DIR": str(tmp_path / "copy")}

    result = run_media_sync(tmp_path / "cwd", env)

    assert result.returncode != 0
    assert "ERROR: set ANKI_SYNC_PASSWORD" in result.stderr
