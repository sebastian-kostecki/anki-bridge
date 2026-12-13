#!/bin/sh
# Writes a consistent copy of every user's collection, media database and media
# from the sync server's volume into <target-dir>. The sync server is stopped
# for the copy (it holds exclusive locks, also when idle) and started again on
# exit when it was running. The target must exist; it is never deleted or
# recreated. The layout mirrors the server's, so a restore is a copy back.
# Folders whose name starts with "." are reserved for restores and not dumped.
# Usage: scripts/dump-collection.sh <target-dir>
set -eu

cd "$(dirname "$0")"
# shellcheck disable=SC1091
. ./lib.sh
cd "$(repo_root)"

if [ "$#" -ne 1 ] || [ ! -d "$1" ]; then
    echo "usage: scripts/dump-collection.sh <existing-target-dir>" >&2
    exit 2
fi
target=$(cd "$1" && pwd)

# Set only when anki-sync was running before the dump.
restart_sync=
restart_sync_on_exit() {
    if [ -n "$restart_sync" ] && ! docker compose start anki-sync >/dev/null; then
        echo "could not start anki-sync again: run 'docker compose start anki-sync'" >&2
        exit 1
    fi
}
trap restart_sync_on_exit EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

if [ -n "$(docker compose ps --status running --quiet anki-sync)" ]; then
    restart_sync=1
fi
docker compose stop anki-sync >/dev/null

# Runs in the sync image. The volume is mounted read-only at /src; the server
# writes its files 0600, so the copy runs as root and the output is handed to
# the invoking user. The databases are copied together with their -wal (the
# server was stopped without a checkpoint), opened as copies so that SQLite
# replays the WAL, and written with backup() as single files.
dump_code=$(cat <<'PY'
import os
import pathlib
import shutil
import sqlite3
import sys
import tempfile

SRC = pathlib.Path("/src")
DST = pathlib.Path("/dump")
UID = int(os.environ["DUMP_UID"])
GID = int(os.environ["DUMP_GID"])


def own(path):
    os.chown(path, UID, GID)


def snapshot(db, scratch):
    """Copy a database with its -wal into scratch; returns the copy's path."""
    copy = scratch / db.name
    shutil.copy2(db, copy)
    wal = db.with_name(db.name + "-wal")
    if wal.exists():
        shutil.copy2(wal, scratch / wal.name)
    return copy


def backup(source_copy, target):
    """Write one database as a single self-contained file, replacing target."""
    partial = target.with_name("." + target.name + ".partial")
    partial.unlink(missing_ok=True)
    source = sqlite3.connect(source_copy)
    try:
        dest = sqlite3.connect(partial)
        try:
            source.backup(dest)
            # Leave no -wal behind: the file alone is the database.
            dest.execute("pragma journal_mode = delete")
        finally:
            dest.close()
        own(partial)
        os.replace(partial, target)
    finally:
        source.close()
        partial.unlink(missing_ok=True)


def dump_user(folder, scratch):
    target = DST / folder.name
    target.mkdir(exist_ok=True)
    own(target)
    backup(snapshot(folder / "collection.anki2", scratch), target / "collection.anki2")
    backup(snapshot(folder / "media.db", scratch), target / "media.db")

    media_count = 0
    if (folder / "media").is_dir():
        media_target = target / "media"
        media_target.mkdir(exist_ok=True)
        own(media_target)
        # Copies over same-named files and deletes nothing that is already there.
        for item in (folder / "media").iterdir():
            dest = media_target / item.name
            shutil.copy2(item, dest)
            own(dest)
            media_count += 1
    print(f"{folder.name}: collection, media.db and {media_count} media files")


def main():
    folders = sorted(p for p in SRC.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not folders:
        print("no user folder under the sync volume", file=sys.stderr)
        sys.exit(1)
    failed = 0
    for folder in folders:
        try:
            with tempfile.TemporaryDirectory() as scratch_name:
                dump_user(folder, pathlib.Path(scratch_name))
        except Exception as error:  # reported by type and message, never content
            failed += 1
            print(f"failed: {folder.name}: {type(error).__name__}: {error}", file=sys.stderr)
    if failed:
        sys.exit(1)


main()
PY
)

docker compose run --rm -T --no-deps \
    --user 0:0 \
    -e DUMP_UID="$(id -u)" \
    -e DUMP_GID="$(id -g)" \
    --entrypoint python \
    -v sync-data:/src:ro \
    -v "$target:/dump" \
    anki-sync -c "$dump_code"

echo "dump written to $target"
