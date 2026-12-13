#!/bin/sh
# Puts every user folder of a dump made by dump-collection.sh back into the sync
# server's volume. An existing folder is moved aside as
# .<user>.before-restore-<UTC time>, never deleted; users that are not in the
# dump are left alone. anki-sync and anki-mcp are stopped for the swap, and the
# ones that were running or restarting are started again on exit. The server must have the
# dump's sync user. anki-mcp's working copy is not touched.
# Usage: scripts/restore-collection.sh <dump-dir>
set -eu

cd "$(dirname "$0")"
# shellcheck disable=SC1091
. ./lib.sh
cd "$(repo_root)"

if [ "$#" -ne 1 ] || [ ! -d "$1" ]; then
    echo "usage: scripts/restore-collection.sh <dump-dir>" >&2
    exit 2
fi
dump=$(cd "$1" && pwd)

# The whole dump is checked before any service is stopped. The glob skips
# dot-prefixed folders.
users=0
incomplete=
for folder in "$dump"/*/; do
    [ -d "$folder" ] || continue
    users=$((users + 1))
    user=$(basename "$folder")
    # A link would not resolve inside the container, where only the dump is mounted.
    if [ -L "${folder%/}" ] || [ -L "${folder}media" ]; then
        echo "symbolic link in the dump: $user or its media folder" >&2
        incomplete=1
    fi
    for file in collection.anki2 media.db; do
        if [ ! -f "$folder$file" ]; then
            echo "missing in the dump: $user/$file" >&2
            incomplete=1
        fi
        # A dump leaves no log or journal. One means a raw copy, whose latest
        # changes would be lost with the database file alone.
        for log in "$file-wal" "$file-journal"; do
            if [ -s "$folder$log" ]; then
                echo "not a dump: $user/$log is not empty" >&2
                incomplete=1
            fi
        done
    done
done
if [ "$users" -eq 0 ]; then
    echo "no user folder in $dump" >&2
    exit 1
fi
if [ -n "$incomplete" ]; then
    exit 1
fi

# Set only for services that were running or restarting before the restore.
restart_sync=
restart_mcp=
restart_on_exit() {
    set --
    if [ -n "$restart_sync" ]; then
        set -- "$@" anki-sync
    fi
    if [ -n "$restart_mcp" ]; then
        set -- "$@" anki-mcp
    fi
    if [ "$#" -eq 0 ]; then
        return
    fi
    # Without anki-sync, anki-mcp cannot become healthy, and starting its
    # dependency would start a service that was not running.
    if [ -n "$restart_sync" ]; then
        set -- --wait "$@"
    else
        set -- --no-deps "$@"
    fi
    if ! docker compose up -d --no-build "$@" >/dev/null; then
        echo "could not start the services again: run 'docker compose up -d --no-build --wait'" >&2
        exit 1
    fi
}
trap restart_on_exit EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# A crash-looping service is "restarting"; damaged data can cause that.
running_sync=$(docker compose ps --status running --status restarting --quiet anki-sync)
running_mcp=$(docker compose ps --status running --status restarting --quiet anki-mcp)
if [ -n "$running_sync" ]; then
    restart_sync=1
fi
if [ -n "$running_mcp" ]; then
    restart_mcp=1
fi
# anki-mcp too, so that no tool call syncs during the swap.
docker compose stop anki-mcp anki-sync >/dev/null

# Runs in the sync image, where the service mounts the volume read-write at
# /data. It runs as root to read the dump whoever owns it and to hand the copies
# to the image's runtime user. A user folder is replaced only after its copy in
# a staging folder is complete.
restore_code=$(cat <<'PY'
import datetime
import os
import pathlib
import pwd
import shutil
import sys

SRC = pathlib.Path("/dump")
DATA = pathlib.Path("/data")
OWNER = pwd.getpwnam("anki")
STAMP = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def own(path, mode):
    os.chown(path, OWNER.pw_uid, OWNER.pw_gid)
    os.chmod(path, mode)


def make_dir(path):
    path.mkdir()
    own(path, 0o700)


def copy(source, target):
    shutil.copy2(source, target)
    own(target, 0o600)


def stage(source, staging):
    """Copy one user's dump into staging; returns the number of media files."""
    # Only this script creates it: a stale one is left from a failed restore.
    if staging.exists():
        shutil.rmtree(staging)
    make_dir(staging)
    for name in ("collection.anki2", "media.db"):
        copy(source / name, staging / name)

    media_count = 0
    if (source / "media").is_dir():
        make_dir(staging / "media")
        for item in (source / "media").iterdir():
            copy(item, staging / "media" / item.name)
            media_count += 1
    return media_count


def restore_user(source):
    user = source.name
    live = DATA / user
    staging = DATA / f".{user}.restoring"
    aside = DATA / f".{user}.before-restore-{STAMP}"
    moved = False
    try:
        media_count = stage(source, staging)
        if live.exists():
            # rename() would silently replace an empty folder of that name.
            if aside.exists():
                raise FileExistsError(f"{aside.name} already exists")
            live.rename(aside)
            moved = True
        staging.rename(live)
    except BaseException:
        # The server must not start without the folder: it would serve an
        # empty collection.
        if moved and not live.exists():
            aside.rename(live)
        # A partial copy would keep using space.
        shutil.rmtree(staging, ignore_errors=True)
        raise

    previous = f"previous folder moved to {aside.name}" if moved else "no previous folder"
    print(f"{user}: restored with {media_count} media files, {previous}")


def main():
    failed = 0
    sources = sorted(p for p in SRC.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not sources:
        print("no user folder visible in the container", file=sys.stderr)
        sys.exit(1)
    for source in sources:
        try:
            restore_user(source)
        except Exception as error:  # reported by type and message, never content
            failed += 1
            print(f"failed: {source.name}: {type(error).__name__}: {error}", file=sys.stderr)
    if failed:
        sys.exit(1)


main()
PY
)

docker compose run --rm -T --no-deps \
    --user 0:0 \
    --entrypoint python \
    -v "$dump:/dump:ro" \
    anki-sync -c "$restore_code"

echo "restored from $dump"
if [ -z "$restart_sync" ]; then
    echo "anki-sync was not running and stays stopped: start it with 'docker compose up -d --no-build --wait'"
fi
