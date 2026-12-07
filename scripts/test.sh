#!/bin/sh
# Run the tests with the anki version pinned in docker-compose.yml. Needs uv.
# Arguments are passed to pytest.
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
version=$(sed -n 's/^x-anki-version: &anki-version "\(.*\)"$/\1/p' "$root/docker-compose.yml")
[ -n "$version" ] || { echo "no x-anki-version in docker-compose.yml" >&2; exit 1; }

cd "$root/mcp"
uv venv --quiet --allow-existing --python 3.13 .venv
uv pip install --quiet --python .venv "anki==$version" -e ".[test]"
exec .venv/bin/python -m pytest "$@"
