#!/bin/sh
# Smoke test of the production compose stack, locally and in CI. Starts the
# stack from its images (--build builds them first), syncs a synthetic
# collection into it, checks anki-mcp, dumps the sync server's data and opens
# the dump with the pinned anki package. Then it moves the server past the dump,
# restores the dump and checks that a new client downloads the dumped data.
# Everything runs in a throwaway project with a random sync password; the stack
# and its volumes are removed on exit.
# Usage: scripts/smoke.sh [--build]
# GHCR_OWNER and IMAGE_TAG are read from the environment, as Compose reads them.
set -eu

cd "$(dirname "$0")"
# shellcheck disable=SC1091
. ./lib.sh
cd "$(repo_root)"

build=
if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ "$1" != --build ]; }; then
    echo "usage: scripts/smoke.sh [--build]" >&2
    exit 2
fi
if [ "$#" -eq 1 ]; then
    build=1
fi

# The container names are fixed in docker-compose.yml, so a running stack
# (for example the local dev stack) would collide with this one.
if docker ps -a --format '{{.Names}}' | grep -qx -e anki-sync -e anki-mcp; then
    echo "anki-sync or anki-mcp already exists: stop that stack before the smoke test" >&2
    exit 1
fi

ensure_venv
venv_python="$(repo_root)/mcp/.venv/bin/python"
user=smoke
expected_notes=3

work=$(mktemp -d)
started=
cleanup() {
    status=$?
    if [ -n "$started" ]; then
        if [ "$status" -ne 0 ]; then
            docker compose ps >&2 || true
        fi
        docker compose down -v >/dev/null 2>&1 || echo "smoke: 'docker compose down -v' failed" >&2
    fi
    rm -rf "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

password=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')
hash_line=$(printf '%s\n' "$password" | "$venv_python" scripts/hash-password.py "$user")
port=$("$venv_python" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')

cat > "$work/smoke.env" <<EOF
$hash_line
PASSWORDS_HASHED=1
SYNC_BASE=/data
SYNC_HOST=0.0.0.0
SYNC_PORT=8080
MAX_SYNC_PAYLOAD_MEGS=100
ANKI_SYNC_USER=$user
ANKI_SYNC_PASSWORD=$password
MCP_BASE_URL=http://localhost:8000
GITHUB_CLIENT_ID=smoke-placeholder
GITHUB_CLIENT_SECRET=smoke-placeholder
ALLOWED_GITHUB_IDS=1
TZ=Etc/UTC
EOF

# Publishes the sync port on localhost only, as the dev overlay does.
cat > "$work/smoke.override.yml" <<EOF
services:
  anki-sync:
    ports:
      - "127.0.0.1:$port:8080"
    networks:
      - anki-internal
      - default
EOF

export COMPOSE_PROJECT_NAME=anki-bridge-smoke
export COMPOSE_FILE="docker-compose.yml:$work/smoke.override.yml"
export COMPOSE_ENV_FILES="$work/smoke.env"

if [ -n "$build" ]; then
    docker compose build
fi

started=1
docker compose up -d --no-build --wait
url="http://127.0.0.1:$port/"
"$venv_python" scripts/smoke_client.py upload "$url" "$user" "$password"

# Runs inside the anki-mcp container, where the server listens on 8000.
mcp_check='
import urllib.error
import urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=5) as response:
    assert response.status == 200, response.status
request = urllib.request.Request(
    "http://127.0.0.1:8000/mcp",
    data=b"{}",
    method="POST",
    headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
)
try:
    urllib.request.urlopen(request, timeout=5)
    status = 200
except urllib.error.HTTPError as error:
    status = error.code
assert status == 401, f"POST /mcp without a token answered {status}"
print("anki-mcp: /health 200, POST /mcp without a token 401")
'
docker compose exec -T anki-mcp python -c "$mcp_check"

# deploy.sh refuses anything but a full commit SHA before it touches git or
# Docker: these must exit 2 and leave HEAD where it was.
head_before=$(git rev-parse HEAD)
# A full-length hex string of the other object format (40 characters in a
# SHA-256 repository, 64 in a SHA-1 one) is not a commit SHA here either.
if [ "$(git rev-parse --show-object-format)" = sha256 ]; then
    other_length=40
else
    other_length=64
fi
wrong_length_sha=$(printf "%${other_length}s" "" | tr ' ' 'a')
for deploy_args in "latest" "abc1234" "$wrong_length_sha" ""; do
    status=0
    if [ -n "$deploy_args" ]; then
        scripts/deploy.sh "$deploy_args" >/dev/null 2>&1 || status=$?
    else
        scripts/deploy.sh >/dev/null 2>&1 || status=$?
    fi
    if [ "$status" -ne 2 ]; then
        echo "deploy.sh refusal: exit $status for '${deploy_args:-no argument}', expected 2" >&2
        exit 1
    fi
    if [ "$(git rev-parse HEAD)" != "$head_before" ]; then
        echo "deploy.sh refusal changed HEAD for '${deploy_args:-no argument}'" >&2
        exit 1
    fi
done
echo "deploy.sh refuses latest, a short SHA, a SHA of the wrong length and no argument (exit 2, HEAD unchanged)"

dump="$work/dump"
mkdir "$dump"
scripts/dump-collection.sh "$dump"

# The dump stopped anki-sync and started it again: it must be healthy again.
docker compose up -d --no-build --wait
"$venv_python" scripts/smoke_client.py check-dump "$dump" "$user" "$expected_notes"

# restore-collection.sh refuses a missing argument and a dump with no user
# folder, the latter without stopping the sync server.
status=0
scripts/restore-collection.sh >/dev/null 2>&1 || status=$?
if [ "$status" -ne 2 ]; then
    echo "restore-collection.sh refusal: exit $status for no argument, expected 2" >&2
    exit 1
fi
started_at=$(docker inspect --format '{{.State.StartedAt}}' anki-sync)
empty_dump="$work/empty-dump"
mkdir "$empty_dump"
status=0
scripts/restore-collection.sh "$empty_dump" >/dev/null 2>&1 || status=$?
if [ "$status" -ne 1 ]; then
    echo "restore-collection.sh refusal: exit $status for an empty directory, expected 1" >&2
    exit 1
fi
# A raw copy (a log next to the database) and a linked user folder are refused too.
raw_copy="$work/raw-copy"
mkdir -p "$raw_copy/$user"
touch "$raw_copy/$user/collection.anki2" "$raw_copy/$user/media.db"
echo log > "$raw_copy/$user/collection.anki2-wal"
linked="$work/linked-dump"
mkdir "$linked"
ln -s "$dump/$user" "$linked/$user"
for refused in "$raw_copy" "$linked"; do
    status=0
    scripts/restore-collection.sh "$refused" >/dev/null 2>&1 || status=$?
    if [ "$status" -ne 1 ]; then
        echo "restore-collection.sh refusal: exit $status for $(basename "$refused"), expected 1" >&2
        exit 1
    fi
done
# The same start time means the server was not even restarted.
if [ "$(docker inspect --format '{{.State.StartedAt}}' anki-sync)" != "$started_at" ]; then
    echo "a refused restore stopped anki-sync" >&2
    exit 1
fi
echo "restore-collection.sh refuses no argument (exit 2) and unusable dumps (exit 1, anki-sync not restarted)"

# Move the server past the dump, so that the restore has something to undo.
"$venv_python" scripts/smoke_client.py add-note "$url" "$user" "$password"
"$venv_python" scripts/smoke_client.py download-check "$url" "$user" "$password" "$((expected_notes + 1))"

# The restore stops both services and waits until they are healthy again.
scripts/restore-collection.sh "$dump"
if [ -z "$(docker compose ps --status running --quiet anki-mcp)" ]; then
    echo "restore-collection.sh did not start anki-mcp again" >&2
    exit 1
fi
"$venv_python" scripts/smoke_client.py download-check "$url" "$user" "$password" "$expected_notes"

# The folder the restore replaced is still in the volume, moved aside.
volume_entries=$(docker compose run --rm -T --no-deps \
    --entrypoint ls \
    -v sync-data:/src:ro \
    anki-sync -A /src)
aside_count=$(printf '%s\n' "$volume_entries" | grep -c "^\.$user\.before-restore-" || true)
if [ "$aside_count" -ne 1 ] || ! printf '%s\n' "$volume_entries" | grep -qx "$user"; then
    echo "expected '$user' and one moved-aside folder in the sync volume, found:" >&2
    printf '%s\n' "$volume_entries" >&2
    exit 1
fi
echo "the sync volume holds '$user' and one moved-aside folder"

# A dump of the restored server holds the user folder only, not the moved-aside one.
second_dump="$work/dump-after-restore"
mkdir "$second_dump"
scripts/dump-collection.sh "$second_dump"
docker compose up -d --no-build --wait
dumped=$(ls -A "$second_dump")
if [ "$dumped" != "$user" ]; then
    echo "expected only '$user' in the dump taken after the restore, found:" >&2
    printf '%s\n' "$dumped" >&2
    exit 1
fi
"$venv_python" scripts/smoke_client.py check-dump "$second_dump" "$user" "$expected_notes"

echo "smoke test passed"
