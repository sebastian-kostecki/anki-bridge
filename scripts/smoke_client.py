#!/usr/bin/env python3
"""The Anki side of scripts/smoke.sh, built on the pinned anki package.

  smoke_client.py upload <url> <user> <password>
      Full-uploads a synthetic collection (three Basic notes, one referencing
      a small mp3) and syncs its media, the way the desktop client does in
      mcp/tests/test_collection_sync.py.

  smoke_client.py check-dump <dir> <user> <expected-notes>
      Checks a dump written by scripts/dump-collection.sh: the collection
      opens with the expected note count and passes an integrity check, the
      mp3 is under <dir>/<user>/media/, and media.db has a row for it. A dump
      that skipped the WAL fails the note count or the media.db check.

Synthetic data only. The password is never printed.
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

# anki.collection must be imported before other anki modules.
from anki.collection import Collection

MEDIA_NAME = "smoke.mp3"
# Synthetic: an ID3v2 tag and one silent MPEG-1 Layer III frame. Sync never
# decodes media, so only the name and the bytes matter.
MEDIA_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + bytes(413)
DECK = "Smoke"
NOTES = (
    ("alpha", "first"),
    ("bravo", "second"),
    ("charlie", f"[sound:{MEDIA_NAME}]"),
)


def fail(message: str) -> None:
    sys.exit(f"smoke check failed: {message}")


def upload(url: str, user: str, password: str) -> None:
    with tempfile.TemporaryDirectory() as directory:
        col = Collection(str(Path(directory) / "collection.anki2"))
        try:
            notetype = col.models.by_name("Basic")
            deck_id = col.decks.id(DECK)
            for front, back in NOTES:
                note = col.new_note(notetype)
                note["Front"], note["Back"] = front, back
                col.add_note(note, deck_id)
            col.media.write_data(MEDIA_NAME, MEDIA_BYTES)

            auth = col.sync_login(user, password, url)
            out = col.sync_collection(auth, sync_media=True)
            if out.required != out.NO_CHANGES:
                col.close_for_full_sync()
                col.full_upload_or_download(
                    auth=auth, server_usn=out.server_media_usn, upload=True
                )
                col.reopen(after_full_sync=True)
            col.sync_media(auth)
            while col.media_sync_status().active:
                time.sleep(0.05)
        finally:
            col.close()
    print(f"uploaded {len(NOTES)} notes and {len(MEDIA_BYTES)} bytes of media")


def check_dump(directory: str, user: str, expected: int) -> None:
    user_dir = Path(directory) / user
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)

        # Copies, so that opening them never writes into the dump.
        collection = scratch / "collection.anki2"
        shutil.copy2(user_dir / "collection.anki2", collection)
        col = Collection(str(collection))
        try:
            notes = col.note_count()
            if notes != expected:
                fail(f"expected {expected} notes in the dump, found {notes}")
            if col.db.scalar("pragma integrity_check") != "ok":
                fail("integrity check of the dumped collection failed")
        finally:
            col.close()

        if not (user_dir / "media" / MEDIA_NAME).is_file():
            fail("the media file is missing from the dump")

        media_db = scratch / "media.db"
        shutil.copy2(user_dir / "media.db", media_db)
        con = sqlite3.connect(media_db)
        try:
            (rows,) = con.execute(
                "select count(*) from media where fname = ?", (MEDIA_NAME,)
            ).fetchone()
        except sqlite3.DatabaseError:
            fail("media.db in the dump cannot be read (is its WAL missing?)")
        finally:
            con.close()
        if rows != 1:
            fail("media.db has no row for the media file")

    print(f"dump ok: {notes} notes, media file and media.db row present")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    up = commands.add_parser("upload")
    up.add_argument("url")
    up.add_argument("user")
    up.add_argument("password")

    check = commands.add_parser("check-dump")
    check.add_argument("directory")
    check.add_argument("user")
    check.add_argument("expected_notes", type=int)

    args = parser.parse_args()
    if args.command == "upload":
        upload(args.url, args.user, args.password)
    else:
        check_dump(args.directory, args.user, args.expected_notes)


if __name__ == "__main__":
    main()
