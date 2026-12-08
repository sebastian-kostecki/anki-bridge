"""The working copy against a real sync server, including the full-sync guard."""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

import pytest

# anki.collection must be imported before other anki modules.
from anki.collection import Collection

from anki_bridge.collection import DOWNLOADED, UP_TO_DATE, WorkingCopy
from anki_bridge.errors import FullSyncRequired, SyncFailed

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
    }
    assert working.sync_now()["action"] == UP_TO_DATE


def test_media_is_left_alone(tmp_path, sync_server, desktop):
    """A copy that lost media files must not delete them from the server."""
    directory = tmp_path / "copy"
    working = copy_of(directory, sync_server)
    working.sync_now()
    media = directory / "collection.media"
    assert not (media / "sound.mp3").exists()

    # A copy whose media was synced before and whose folder is then lost.
    col = Collection(str(directory / "collection.anki2"))
    col.sync_media(col.sync_login(SYNC_USER, SYNC_PASSWORD, sync_server))
    while col.media_sync_status().active:
        time.sleep(0.05)
    col.close()
    assert (media / "sound.mp3").is_file()
    shutil.rmtree(media)

    working.sync_now()

    other = Desktop(tmp_path / "other", sync_server)
    other.sync_down()
    assert (tmp_path / "other" / "collection.media" / "sound.mp3").is_file()
    other.col.close()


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
