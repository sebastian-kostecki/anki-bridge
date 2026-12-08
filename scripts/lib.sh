# shellcheck shell=sh
# Shared helpers for the scripts in this directory. Sourced, never executed:
#   . "$(dirname "$0")/lib.sh"     (from scripts/)
#   . scripts/lib.sh && anki_version   (from the repo root, e.g. in CI)
# POSIX sh. Callers run from inside the repository.

# Prints the top-level directory of the repository.
repo_root() {
    git rev-parse --show-toplevel
}

# Prints the anki version pinned as x-anki-version in docker-compose.yml.
# This is the only place the version is pinned; fails if it is absent.
anki_version() {
    _version=$(sed -n 's/^x-anki-version: &anki-version "\(.*\)"$/\1/p' "$(repo_root)/docker-compose.yml")
    if [ -z "$_version" ]; then
        echo "no x-anki-version in docker-compose.yml" >&2
        return 1
    fi
    printf '%s\n' "$_version"
}

# Creates or updates mcp/.venv with the pinned anki and the test extras.
# Prints nothing; the working directory is unchanged.
ensure_venv() {
    _version=$(anki_version) || return 1
    (
        cd "$(repo_root)/mcp" &&
        uv venv --quiet --allow-existing --python 3.13 .venv &&
        uv pip install --quiet --python .venv "anki==$_version" -e ".[test]"
    )
}
