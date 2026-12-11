"""Synthetic collections built in code, and a real local sync server."""

from __future__ import annotations

import datetime as dt
import itertools
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

# anki.collection must be imported before other anki modules.
from anki.collection import Collection

from anki_bridge.config import Settings

SYNC_USER = "test"
SYNC_PASSWORD = "synthetic-password"
FIELDS = ("Front", "Back", "Audio", "Nagranie")
CLOZE_FIELDS = ("Tekst", "Podpowiedz", "Audio", "Nagranie")


class Deck:
    """Builds notes with a chosen scheduling state and review history."""

    def __init__(self, col: Collection) -> None:
        self.col = col
        self._revlog_ids = itertools.count()
        models = col.models
        notetype = models.new("Basic + Audio")
        for name in FIELDS:
            models.add_field(notetype, models.new_field(name))
        template = models.new_template("Card 1")
        template["qfmt"], template["afmt"] = "{{Front}}", "{{Back}}"
        models.add_template(notetype, template)
        models.add_dict(notetype)
        self._add_cloze_type()

    def _add_cloze_type(self) -> None:
        models = self.col.models
        notetype = models.new("Luka + Audio")
        notetype["type"] = 1  # cloze
        for name in CLOZE_FIELDS:
            models.add_field(notetype, models.new_field(name))
        template = models.new_template("Cloze")
        template["qfmt"] = template["afmt"] = "{{cloze:Tekst}}"
        models.add_template(notetype, template)
        models.add_dict(notetype)

    def add(
        self,
        en: str,
        pl: str = "znaczenie",
        *,
        tags: tuple[str, ...] = ("zwrot",),
        deck: str = "Angielski::Słowa",
        state: str = "review",
        ivl: int = 10,
        lapses: int = 0,
        front: str | None = None,
        back: str | None = None,
        note_type: str = "Basic + Audio",
    ) -> int:
        note = self.col.new_note(self.col.models.by_name(note_type))
        note["Front"] = front or f"{pl}<br><small style='color:#888'>Powiedz</small>"
        note["Back"] = back or f"<b>{en}</b><br><br><i>Example.</i><br><small>x</small>"
        return self._save(note, tags, deck, state, ivl, lapses)

    def add_cloze(
        self,
        text: str,
        hint: str = "znaczenie",
        *,
        audio: str = "",
        tags: tuple[str, ...] = ("zwrot",),
        deck: str = "Angielski::Słowa",
        state: str = "review",
        ivl: int = 10,
        lapses: int = 0,
    ) -> int:
        note = self.col.new_note(self.col.models.by_name("Luka + Audio"))
        note["Tekst"], note["Podpowiedz"], note["Audio"] = text, hint, audio
        return self._save(note, tags, deck, state, ivl, lapses)

    def _save(self, note, tags, deck, state, ivl, lapses) -> int:
        note.tags = list(tags)
        self.col.add_note(note, self.col.decks.id(deck))
        if state != "new":
            card = note.cards()[0]
            card.type, card.queue = 2, -1 if state == "suspended" else 2
            card.ivl, card.lapses, card.reps = ivl, lapses, 3
            card.due = self.col.sched.today + ivl
            self.col.update_card(card)
        return note.id

    def review(
        self,
        note_id: int,
        *,
        days_ago: float = 1,
        when: dt.datetime | None = None,
        ease: int = 3,
        kind: int = 1,
        seconds: float = 1,
        last_ivl: int = 1,
        ivl: int = 1,
        card: int = 0,
    ) -> None:
        stamp = when.timestamp() if when else time.time() - days_ago * 86400
        self.col.db.execute(
            "insert into revlog (id,cid,usn,ease,ivl,lastIvl,factor,time,type) "
            "values (?,?,-1,?,?,?,2500,?,?)",
            int(stamp * 1000) + next(self._revlog_ids),
            self.col.get_note(note_id).cards()[card].id,
            ease,
            ivl,
            last_ivl,
            int(seconds * 1000),
            kind,
        )


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
def col(tmp_path: Path):
    collection = Collection(str(tmp_path / "synthetic.anki2"))
    yield collection
    collection.close()


@pytest.fixture
def deck(col: Collection) -> Deck:
    return Deck(col)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class SyncServer:
    def __init__(self, url: str, process: subprocess.Popen) -> None:
        self.url = url
        self._process = process

    def stop(self) -> None:
        self._process.kill()
        self._process.wait()


@pytest.fixture
def sync_server(stoppable_sync_server: SyncServer) -> str:
    """URL of a fresh, empty `python -m anki.syncserver`."""
    return stoppable_sync_server.url


@pytest.fixture
def stoppable_sync_server(tmp_path_factory):
    """The server behind sync_server, for tests that stop it."""
    port = _free_port()
    env = os.environ | {
        "SYNC_USER1": f"{SYNC_USER}:{SYNC_PASSWORD}",
        "SYNC_BASE": str(tmp_path_factory.mktemp("sync-base")),
        "SYNC_HOST": "127.0.0.1",
        "SYNC_PORT": str(port),
    }
    env.pop("PASSWORDS_HASHED", None)
    process = subprocess.Popen(
        [sys.executable, "-m", "anki.syncserver"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}/"
    server = SyncServer(url, process)
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("the sync server did not start")
        yield server
    finally:
        server.stop()
