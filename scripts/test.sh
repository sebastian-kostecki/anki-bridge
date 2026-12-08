#!/bin/sh
# Run the tests with the anki version pinned in docker-compose.yml. Needs uv.
# Arguments are passed to pytest.
set -eu

cd "$(dirname "$0")"
# lib.sh sits next to this script; shellcheck runs without -x here.
# shellcheck disable=SC1091
. ./lib.sh

cd "$(repo_root)/mcp"
ensure_venv
exec .venv/bin/python -m pytest "$@"
