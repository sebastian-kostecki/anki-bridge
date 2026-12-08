#!/bin/sh
# Deploys one commit on the server: checks out its files and pulls the images
# built from the same commit (IMAGE_TAG=<sha> in .env), then starts the stack
# and waits for its healthchecks. A rollback is the same command with the
# previous SHA. Never deploys "latest".
# Usage: scripts/deploy.sh <full commit SHA on origin/main>
# A full SHA is 64 hex characters in this repository (SHA-256 object format),
# 40 in a SHA-1 clone; the length is read from the repository.
# Needs .env in the repository root and no local changes to tracked files.
# This script rewrites itself through git checkout. Everything runs inside
# main(), which the last line calls, so bash has parsed the whole file before
# the first checkout.
set -eu

# shellcheck disable=SC1091
. "$(dirname "$0")/lib.sh"

# Prints the usage line on stderr and exits 2. Nothing has been touched yet.
usage() {
    echo "usage: scripts/deploy.sh <full commit SHA on origin/main>" >&2
    exit 2
}

# Prints the length of a full commit SHA in this repository: 64 for the
# SHA-256 object format, 40 for SHA-1. Reads the repository, changes nothing.
sha_length() {
    case "$(git -C "$(dirname "$0")" rev-parse --show-object-format)" in
        sha256) echo 64 ;;
        *) echo 40 ;;
    esac
}

# Replaces every IMAGE_TAG line in the .env file $1 with the value $2, or
# appends one when there is none. Other lines are copied unchanged. The new
# file is written next to .env and moved over it, so a reader never sees a
# partial file, and it keeps the mode of .env.
set_image_tag() {
    _env=$1
    _tmp="$_env.deploy.tmp"
    cp -p "$_env" "$_tmp"
    awk -v value="$2" '
        /^IMAGE_TAG=/ { print "IMAGE_TAG=" value; found = 1; next }
        { print }
        END { if (!found) print "IMAGE_TAG=" value }
    ' "$_env" > "$_tmp"
    mv "$_tmp" "$_env"
}

main() {
    if [ "$#" -ne 1 ]; then
        usage
    fi
    sha=$1
    # A full SHA in lowercase hex: no branch names, no short SHAs, no "latest".
    case "$sha" in
        ''|*[!0-9a-f]*) usage ;;
    esac
    if [ "${#sha}" -ne "$(sha_length)" ]; then
        usage
    fi

    root=$(repo_root)
    cd "$root"
    env_file="$root/.env"
    tmp_dir=$(mktemp -d)
    trap 'rm -rf "$tmp_dir" "$env_file.deploy.tmp"' EXIT

    if [ ! -f "$env_file" ]; then
        echo "deploy: no .env in $root: copy .env.example to .env and fill it in" >&2
        exit 1
    fi
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
        echo "deploy: tracked files have local changes; refusing to deploy" >&2
        git status --short --untracked-files=no >&2
        exit 1
    fi

    git fetch --quiet origin main
    if ! git merge-base --is-ancestor "$sha" origin/main; then
        echo "deploy: $sha is not a commit on origin/main; refusing to deploy" >&2
        exit 1
    fi

    # A branch name when HEAD is on a branch, otherwise the commit itself.
    previous_ref=$(git symbolic-ref --quiet --short HEAD || git rev-parse HEAD)
    previous_sha=$(git rev-parse HEAD)
    cp -p "$env_file" "$tmp_dir/env.before"

    git checkout --quiet --detach "$sha"
    set_image_tag "$env_file" "$sha"

    if ! docker compose pull; then
        echo "deploy: image pull failed; restoring the previous checkout and .env" >&2
        git checkout --quiet "$previous_ref"
        cp -p "$tmp_dir/env.before" "$env_file.deploy.tmp"
        mv "$env_file.deploy.tmp" "$env_file"
        exit 1
    fi

    if ! docker compose up -d --no-build --wait --wait-timeout 180; then
        echo "deploy: $sha did not become healthy" >&2
        docker compose ps >&2 || true
        echo "deploy: the previous commit was $previous_sha; to roll back, run: scripts/deploy.sh $previous_sha" >&2
        exit 1
    fi

    echo "deployed $sha"
}

main "$@"; exit $?
