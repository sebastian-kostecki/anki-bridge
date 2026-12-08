# Images, deploy and dump scripts (phase 3) Implementation Plan

## Overview

Phase 3 of `context/2026-12-04-anki-bridge-plan.md`: CI that tests, builds both images, smoke-tests them as a running stack and pushes them to GHCR; `scripts/deploy.sh <sha>`; `scripts/dump-collection.sh <target>`; `docker-compose.override.example.yml`; and the login hardening that must land before the MCP endpoint is public. Deploying to a real server is a separate step after the merge and follows the private deployment plan; nothing about it goes into this repo.

## Current State Analysis

- `docker-compose.yml` already has the production shape: no published ports, `mem_limit` 192m/384m, `anki-internal` with `internal: true`, `outbound` for `anki-mcp`, images `ghcr.io/${GHCR_OWNER:-sebastian-kostecki}/anki-bridge-{sync,mcp}:${IMAGE_TAG:-latest}` next to `build:` sections. Missing: healthchecks, `depends_on` on health, an override example.
- No `.github/` at all: no CI, no Dependabot, no secret scanning.
- `scripts/test.sh` reads `x-anki-version` from `docker-compose.yml` with `sed` and builds `mcp/.venv` with uv. CI needs the same version for the `ANKI_VERSION` build arg.
- Auth (`mcp/anki_bridge/auth.py:19`) matches the `login` claim against `ALLOWED_GITHUB_LOGINS`. FastMCP's `GitHubProvider` also sets `sub` to the numeric GitHub user id.
- Client registrations at `/register` never expire: FastMCP's `OAuthProxy` has `client_registration_ttl_seconds` (default `None`), but `GitHubProvider.__init__` does not expose it.
- The images are `python:3.13-slim-trixie` without `curl` or the `sqlite3` CLI; Python's `urllib` and `sqlite3` are there.

### Key Discoveries:

- `GitHubProvider.load_access_token` builds `claims={"sub": str(user_id), "login": ..., ...}` (`fastmcp/server/auth/providers/github.py:263`, pinned fastmcp 4.2.7).
- `OAuthProxy` stores the TTL as `self._client_registration_ttl_seconds` (`fastmcp/server/auth/oauth_proxy/proxy.py:586`) and applies it when a client registers and on every token exchange or refresh (`proxy.py:1192`, `:1419`). Expired entries are culled only from FastMCP's own file store, which is what this server uses.
- The sync server answers `GET /health` (used by `WorkingCopy.server_is_up`, `mcp/anki_bridge/collection.py:98`). `anki-mcp`'s `/health` returns 503 when the sync server does not answer (`server.py`, `health`).
- **The running sync server holds an exclusive lock on `collection.anki2` and `media.db`, also when idle** (checked on 2026-12-08 with the pinned version: a second connection gets `database is locked`, and `sqlite3.Connection.backup()` retries forever). A consistent dump therefore needs `anki-sync` stopped for a few seconds.
- **A stopped sync server leaves its WAL behind** (checked on 2026-12-08 with the pinned version): the databases use WAL with `locking_mode=exclusive` (no `-shm`), and `docker stop` ends the server by SIGTERM without closing the collections (exit 143). After two syncs, `collection.anki2-wal` and `media.db-wal` were non-empty; opened with `immutable=1`, the collection missed the last note and `media.db` had no tables. A copy of the db with its `-wal`, opened normally, was complete.
- **`docker compose run -v sync-data:/data:ro` is silently ignored** when the service already mounts `sync-data:/data` (one rw mount remains). A different target (`sync-data:/src:ro`) is read-only; the project prefix is resolved.
- Server layout per user under `SYNC_BASE`: `<user>/collection.anki2`, `<user>/media.db`, `<user>/media/` (checked with the pinned version).
- A client-side full upload to a sync server and a media sync are already written in the tests: `Desktop` in `mcp/tests/test_collection_sync.py:22` (`sync_login`, `sync_collection`, `full_upload_or_download(upload=True)`) and `col.sync_media` (`:107`).

## Desired End State

- A push to `main` runs tests, gitleaks, shellcheck, builds both images, starts them as a stack, syncs a synthetic collection into it, checks `/health` and the 401, dumps the collection and opens the dump with `anki`. Only then are the images pushed to GHCR as `<full commit sha>` and `latest`; a `v*` tag pushes `<sha>` and the tag name. Pull requests run everything except the push.
- Both packages are public on GHCR and linked to the repo.
- `scripts/deploy.sh <sha>` puts the repo checkout and the images on the same commit and returns only when both containers are healthy.
- `scripts/dump-collection.sh <target>` writes a consistent copy of every user's collection, media database and media into `<target>`, restarting the sync server even on failure.
- Only numeric GitHub user ids in `ALLOWED_GITHUB_IDS` get in; client registrations unused for 30 days expire; `docker-compose.override.example.yml` shows Traefik labels and a rate limit on `/register`.

Verify with: CI green on `main`, `docker pull ghcr.io/sebastian-kostecki/anki-bridge-mcp:<sha>` without login, `scripts/smoke.sh` locally.

## What We're NOT Doing

- Deployment to a real server, DNS, proxy networks, scheduled dumps (private deployment plan; the bridge plan's "Deployment to a real server" checkbox stays open).
- Ruff or other lint/format in CI; multi-arch (arm64) images.
- Restore of a dump into a throwaway server and `docs/operations.md` (bridge phase 7).
- README for strangers, badges (bridge phase 8).
- Automatic rollback in `deploy.sh` after a failed health wait: rolling back is deploying the previous SHA.
- Accepting logins in the allowlist (ids only), a configurable registration TTL.
- Media sync in the MCP working copy (phase 6).

## Implementation Approach

Code changes first (auth, compose), then the scripts in the order they can be tested: the smoke test proves the healthchecks and the dump script; `deploy.sh` is checked for its refusals locally and end to end once CI has pushed images; CI comes last and wires everything together. Shell scripts are POSIX-ish bash with `set -euo pipefail`, run from any directory (they `cd` to the repo root), and pass shellcheck. Scripts that call `docker compose` rely on Compose's own environment (`COMPOSE_PROJECT_NAME`, `COMPOSE_FILE`, `COMPOSE_ENV_FILES`), so the smoke test can point them at its own throwaway stack without extra flags.

## Critical Implementation Details

- **Dump needs the sync server stopped, and the WAL replayed.** Stop `anki-sync`, copy from its volume in a throwaway container, start it again from an `EXIT` trap (only if it was running before). The stop does not checkpoint the WAL (see Key Discoveries), so never read the databases in place with `immutable=1`: copy each database together with its `-wal` (if present) into a writable temp dir inside the container, open the copy normally (SQLite replays the WAL), then `backup()` it into the target. This also holds after a crash or an OOM kill. `anki-mcp` operations in that window fail with `sync_failed`, which is acceptable for a nightly job.
- **`deploy.sh` replaces itself.** `git checkout` rewrites the running script; bash reads scripts incrementally. Wrap everything in `main() { ...; }` and end with `main "$@"; exit $?` so the whole file is parsed before the checkout.
- **Private attribute for the registration TTL.** `GitHubProvider` does not pass `client_registration_ttl_seconds` through, so `AllowlistGitHubProvider` sets `_client_registration_ttl_seconds` after `super().__init__`, and raises at construction if the attribute does not exist (a FastMCP upgrade then fails loudly instead of silently dropping the TTL).
- **Fixed names.** `container_name: anki-sync`/`anki-mcp` and `name: anki-internal` are global, so the smoke stack cannot run next to a local dev stack; `smoke.sh` refuses to start when containers with those names exist.

## Phase 1: Login hardening

### Overview

The allowlist matches numeric GitHub user ids instead of logins, and client registrations expire after 30 days without use. Test-first.

### Changes Required:

#### 1. Config

**File**: `mcp/anki_bridge/config.py`

**Intent**: Replace the login allowlist with an id allowlist so a renamed-and-reregistered login cannot get in.

**Contract**: `Settings.allowed_github_logins` → `allowed_github_ids: tuple[str, ...]`, env `ALLOWED_GITHUB_IDS` (comma-separated), from the environment only like every other server setting (`config.yaml` keeps accepting only model keys). Every entry must be digits only; otherwise loading fails with an error that names `ALLOWED_GITHUB_IDS`. `missing_server_settings` reports `ALLOWED_GITHUB_IDS`. When `ALLOWED_GITHUB_LOGINS` is still set in the environment, startup fails with a message that it was replaced by `ALLOWED_GITHUB_IDS` (no silent ignore).

#### 2. Auth

**File**: `mcp/anki_bridge/auth.py`

**Intent**: Compare the token's `sub` claim with the id allowlist; give registrations a lifetime.

**Contract**: `AllowlistGitHubProvider(*, allowed_ids: tuple[str, ...], **kwargs)`; empty list still raises. `load_access_token` accepts a token only when `claims["sub"]` is a string in the allowlist; the rejection log message carries no id or login. Module constant `CLIENT_REGISTRATION_TTL_SECONDS = 30 * 24 * 3600`, set on the instance as described in Critical Implementation Details, with a guard that raises when FastMCP no longer has the attribute. Update the module docstring. The existing comment in `mcp/pyproject.toml` (re-run the auth tests on every fastmcp upgrade) now also covers this attribute.

#### 3. Tests

**File**: `mcp/tests/test_server.py`, `mcp/tests/test_config.py`

**Intent**: Pin the new rules.

**Contract**: `github_says` fixture sets `sub` (and a `login` that is irrelevant). Cases: allowed id → 200; other id → 401; claims with an allowed login but no or another `sub` → 401; `sub` missing or empty → 401. Config: ids parsed from env; `allowed_github_ids` in `config.yaml` refused as an unknown key; a non-numeric entry refused; `ALLOWED_GITHUB_LOGINS` set → error naming the replacement; `missing_server_settings` names `ALLOWED_GITHUB_IDS`. Auth: `build_auth(settings)` carries the 30-day TTL.

#### 4. Compose, env and rules

**File**: `docker-compose.yml`, `.env.example`, `CLAUDE.md`, `context/2026-12-04-anki-bridge-plan.md`

**Intent**: Pass the new variable; tell the user how to find their id; keep the rules accurate.

**Contract**: `ALLOWED_GITHUB_IDS: ${ALLOWED_GITHUB_IDS:-}` replaces the logins line. `.env.example`: `ALLOWED_GITHUB_IDS=REPLACE_WITH_NUMERIC_ID` with a comment: the numeric id is `"id"` in `https://api.github.com/users/<login>`, it survives renames. The "Config, not hardcoding" rule in `CLAUDE.md` and in the bridge plan's global constraints says "allowed GitHub ids" instead of "logins"; the ticked phase 2 line naming `ALLOWED_GITHUB_LOGINS` stays as history. Because Compose no longer passes the old variable, a Docker deployment that still has it in `.env` gets "missing `ALLOWED_GITHUB_IDS`"; the replacement error covers runs outside Docker.

### Success Criteria:

#### Automated Verification:

- Full test suite passes: `scripts/test.sh`
- No reference to `ALLOWED_GITHUB_LOGINS` is left outside the replacement error and its test: `git grep -n ALLOWED_GITHUB_LOGINS -- ':!context'`

#### Manual Verification:

- Local dev stack with `ALLOWED_GITHUB_IDS` set to the user's id: MCP Inspector logs in with GitHub and lists the tools
- With another id in `ALLOWED_GITHUB_IDS`, the same login gets 401

**Implementation Note**: After automated verification passes, pause for manual confirmation before Phase 2.

---

## Phase 2: Compose healthchecks, override example, shared script helpers

### Overview

Docker knows whether each service is healthy, `anki-mcp` starts after a healthy sync server, a deployment has an example override to copy, and the scripts share one way to read the pinned version and prepare the venv.

### Changes Required:

#### 1. Healthchecks

**File**: `docker-compose.yml`

**Intent**: Give `docker compose up --wait` and `docker ps` a real health signal without adding tools to the images.

**Contract**: `healthcheck` on both services running `python -c` with `urllib.request.urlopen(..., timeout=3)` against `http://127.0.0.1:${SYNC_PORT}/health` (inside `anki-sync`, read `SYNC_PORT` from the container env) and `http://127.0.0.1:8000/health` (`anki-mcp`). `interval: 30s`, `timeout: 5s`, `retries: 3`, `start_period: 20s`, `start_interval: 2s`. `anki-mcp.depends_on.anki-sync.condition: service_healthy`. The dev overlay inherits both unchanged.

#### 2. Override example

**File**: `docker-compose.override.example.yml` (new)

**Intent**: Show a deployment how to attach both services to a reverse proxy, with placeholders only.

**Contract**: Header comment: copy to `docker-compose.override.yml` (git-ignored), replace placeholders. External network `proxy` (placeholder name) added to both services; Traefik labels: `traefik.enable`, routers with `Host(\`anki.example.com\`)` / `Host(\`anki-mcp.example.com\`)`, entrypoint `websecure`, a cert resolver placeholder, service ports 8080 / 8000, `traefik.docker.network`. A second, higher-priority router on the MCP host for `PathPrefix(\`/register\`)` with a `ratelimit` middleware (low average, small burst) explaining why: registration needs no authentication. Comments point out that `anki-sync` needs no internet and that the proxy must not join `anki-internal`.

#### 3. Script helpers

**File**: `scripts/lib.sh` (new), `scripts/test.sh`

**Intent**: One implementation of "read the pinned version" and "prepare the test venv" for `test.sh`, `smoke.sh` and CI.

**Contract**: `scripts/lib.sh` is sourced, defines `repo_root`, `anki_version` (prints the `x-anki-version` value, fails if absent) and `ensure_venv` (the current uv lines from `test.sh`; prints nothing). `test.sh` keeps its interface and behaviour and uses them. CI reads the version with `. scripts/lib.sh && anki_version`.

### Success Criteria:

#### Automated Verification:

- Tests still pass through the refactored runner: `scripts/test.sh`
- Base plus override example is valid Compose: `SYNC_USER1=u:x docker compose -f docker-compose.yml -f docker-compose.override.example.yml config -q`
- Base plus dev overlay is valid Compose: `SYNC_USER1=u:x docker compose -f docker-compose.yml -f docker-compose.dev.yml config -q`
- Scripts pass shellcheck: `shellcheck scripts/*.sh`

#### Manual Verification:

- Local dev stack `up -d --build --wait` returns with both containers `healthy` in `docker ps`
- `docker compose stop anki-sync`: `anki-mcp` turns `unhealthy` within about 90 seconds and back to `healthy` after `start`

**Implementation Note**: After automated verification passes, pause for manual confirmation before Phase 3.

---

## Phase 3: Dump script and stack smoke test

### Overview

`scripts/dump-collection.sh` makes the nightly dump possible before real data is on a server; `scripts/smoke.sh` proves the images, healthchecks and dump work together, locally and in CI.

### Changes Required:

#### 1. Dump

**File**: `scripts/dump-collection.sh` (new)

**Intent**: A consistent copy of everything the sync server holds, into a directory that a backup tool can keep mounted.

**Contract**: `dump-collection.sh <target-dir>`; the target must exist and is never deleted or recreated. Steps: remember whether `anki-sync` runs; `docker compose stop anki-sync`; run a throwaway container from the `anki-sync` image (`docker compose run --rm --no-deps --user "$(id -u):$(id -g)"`, entrypoint `python`, the sync volume mounted read-only at `/src` with `-v sync-data:/src:ro` (not at `/data`, where the extra mount would be ignored; the service's own `/data` mount stays but is not read), the target mounted read-write) that, for every user folder under `/src`, copies `collection.anki2` and `media.db` with their `-wal` files to a temp dir in the container, opens each copy normally and writes it with `sqlite3` `backup()` to a temporary name in `<target>/<user>/`, renames it into place, and copies `media/` into `<target>/<user>/media/` without deleting files already there. Running as the invoking user means the written files are already theirs (no chown; root works too); the volume is readable because the server writes with umask 022. Start `anki-sync` again from an `EXIT` trap when it was running. Prints only counts and paths, never file contents. Exit non-zero when no user folder exists or any copy fails. Layout mirrors the server's so a restore is a copy back.

#### 2. Smoke client

**File**: `scripts/smoke_client.py` (new)

**Intent**: The Anki side of the smoke test, built on the pinned `anki` package.

**Contract**: Two subcommands. `upload <url> <user> <password>`: build a synthetic collection (a few basic notes, one with a small generated mp3 referenced as `[sound:...]`), full-upload it and sync media, the way `Desktop` does in `mcp/tests/test_collection_sync.py`. `check-dump <dir> <user> <expected-notes>`: copy `<dir>/<user>/collection.anki2` to a temporary place, open it with `Collection`, assert the note count and an integrity check, assert the mp3 exists under `<dir>/<user>/media/`, and open `<dir>/<user>/media.db` with `sqlite3` and assert the mp3 has a row there (catches a dump that skipped the WAL). Synthetic data only.

#### 3. Smoke test

**File**: `scripts/smoke.sh` (new)

**Intent**: Start the production compose from already built images and check what CI must guarantee before pushing.

**Contract**: Uses images named by Compose (`GHCR_OWNER`, `IMAGE_TAG` from the environment); `--build` builds them first with `docker compose build`. Refuses to run when containers named `anki-sync` or `anki-mcp` exist. Creates a temporary dir with an env file (a random sync password: `SYNC_USER1` from piping it into `scripts/hash-password.py`, which reads one line from stdin when it is not a tty, plus `ANKI_SYNC_USER` and `ANKI_SYNC_PASSWORD` in plain text for `anki-mcp`; placeholder GitHub client id/secret, `ALLOWED_GITHUB_IDS=1`, `TZ=Etc/UTC`, `MCP_BASE_URL=http://localhost:8000`) and an override that publishes the sync port on `127.0.0.1` (plus the default network, as in the dev overlay); exports `COMPOSE_PROJECT_NAME=anki-bridge-smoke`, `COMPOSE_FILE`, `COMPOSE_ENV_FILES`. Then: `up -d --no-build --wait`; `smoke_client.py upload`; from inside `anki-mcp` (`docker compose exec -T anki-mcp python -c ...`) `/health` is 200 and `POST /mcp` without a token is 401; `deploy.sh` argument refusals (Phase 4, added there); `dump-collection.sh` into a temp dir; `up --wait` again proves `anki-sync` came back healthy; `smoke_client.py check-dump`. Tears down with `down -v` and removes the temp dir in an `EXIT` trap. Runs the client with the venv from `ensure_venv`.

#### 4. Docs

**File**: `CLAUDE.md`

**Intent**: List the new commands.

**Contract**: `## Commands` gains `scripts/smoke.sh [--build]` and `scripts/dump-collection.sh <dir>` with one-line descriptions.

### Success Criteria:

#### Automated Verification:

- Smoke test passes from a clean state: `scripts/smoke.sh --build`
- Scripts pass shellcheck: `shellcheck scripts/*.sh`
- Test suite still passes: `scripts/test.sh`

#### Manual Verification:

- A dump from the local dev stack (`test` profile synced into it) opens in desktop Anki: copy `collection.anki2` and `media/` into a throwaway profile, the cards and the mp3 are there
- Running the dump twice into the same target keeps the target directory (same inode) and leaves no temporary files

**Implementation Note**: After automated verification passes, pause for manual confirmation before Phase 4.

---

## Phase 4: Deploy script

### Overview

`scripts/deploy.sh <sha>` deploys one commit: repo files and images from the same SHA, never `latest`.

### Changes Required:

#### 1. Deploy

**File**: `scripts/deploy.sh` (new)

**Intent**: The one command a server runs to deploy or roll back.

**Contract**: `deploy.sh <sha>` where `<sha>` is exactly 40 lowercase hex characters; anything else (including `latest` or a short SHA) exits 2 with usage before touching git or Docker. Whole body in `main()` (see Critical Implementation Details). Requires `.env` in the repo root and a clean tracked working tree (ignored files such as `.env` and `docker-compose.override.yml` are fine). Steps: `git fetch --quiet origin main`; refuse unless `git merge-base --is-ancestor <sha> origin/main`; remember the current `HEAD` and the current `IMAGE_TAG` line; `git checkout --quiet --detach <sha>`; set `IMAGE_TAG=<sha>` in `.env` (replace the line or append it, write atomically, leave all other lines byte-for-byte); `docker compose pull`; on pull failure restore the previous checkout and `IMAGE_TAG` and exit 1; `docker compose up -d --no-build --wait --wait-timeout 180`; on failure print the previous SHA and `docker compose ps`, tell the operator to deploy the previous SHA, exit 1; on success print the deployed SHA.

#### 2. Smoke and env

**File**: `scripts/smoke.sh`, `.env.example`, `CLAUDE.md`

**Intent**: Keep the refusals tested; document the variables.

**Contract**: `smoke.sh` asserts that `deploy.sh latest`, `deploy.sh abc1234` and `deploy.sh` without arguments exit 2 and leave `HEAD` unchanged. `.env.example` documents `IMAGE_TAG` (set by `deploy.sh`, a full commit SHA, never `latest` in production) and `GHCR_OWNER` (default owner, for forks). `CLAUDE.md` lists `scripts/deploy.sh <sha>`.

### Success Criteria:

#### Automated Verification:

- Scripts pass shellcheck: `shellcheck scripts/*.sh`
- Smoke test, now with the deploy refusals, passes: `scripts/smoke.sh --build`

#### Manual Verification:

- In a throwaway clone with a `.env`: a dirty tracked file makes `deploy.sh <sha>` refuse without changes
- In the same clone: a SHA that is not on `origin/main` is refused without changes
- In the same clone: `deploy.sh <current main sha>` before CI has pushed images fails at the pull and leaves `HEAD` and `.env` exactly as before

**Implementation Note**: After automated verification passes, pause for manual confirmation before Phase 5.

---

## Phase 5: CI, GHCR and public-repo hygiene

### Overview

GitHub Actions run everything above on every push and pull request and publish the images from `main` and `v*` tags; Dependabot and secret scanning cover the public-repo rules.

### Changes Required:

#### 1. Workflow

**File**: `.github/workflows/ci.yml` (new)

**Intent**: Images reach GHCR only after tests and the smoke test pass on exactly those images.

**Contract**: Triggers: push to `main`, push of tags `v*`, `pull_request`. Default `permissions: contents: read`; `packages: write` only on the images job. `concurrency` per ref, cancel in progress for pull requests. Jobs:
- `test`: checkout, set up uv, `scripts/test.sh`.
- `secrets`: checkout with full history, gitleaks over the history; fails on a finding.
- `images` (needs `test` and `secrets`): set up uv (the smoke client runs from `ensure_venv`); shellcheck; read the version with `scripts/lib.sh`; buildx; build both images with `ANKI_VERSION` and `load: true`, tagged `ghcr.io/<lowercase owner>/anki-bridge-{sync,mcp}:${{ github.sha }}`, with OCI labels `org.opencontainers.image.source` (repo URL, links the package to the repo), `revision`, `licenses=MIT`; `IMAGE_TAG=${{ github.sha }} GHCR_OWNER=<owner> scripts/smoke.sh`; then, only on push events, log in to GHCR with `GITHUB_TOKEN`, `docker tag` the loaded images and `docker push` them: `main` → `<sha>`, `latest`; tag `vX` → `<sha>`, `vX`. No second build: what is pushed is exactly what was smoke-tested.
Actions pinned to major versions (Dependabot keeps them current).

#### 2. Dependabot

**File**: `.github/dependabot.yml` (new)

**Intent**: Updates for pip, Actions and the Docker base images, without touching versions pinned on purpose.

**Contract**: Weekly; `pip` in `/mcp` with `anki` ignored (pinned in `docker-compose.yml`, must match the desktop client); `github-actions` in `/`; `docker` in `/sync` and `/mcp` with minor and major updates of `python` ignored (a Python upgrade is a deliberate change, the `anki` wheels must support it).

#### 3. Plan and docs

**File**: `context/2026-12-04-anki-bridge-plan.md`, `CLAUDE.md`

**Intent**: Record that phase 3 is done in the repo, and how.

**Contract**: Phase 3 checkboxes ticked except "Deployment to a real server follows the private deployment plan"; the login-hardening item names the chosen fix (numeric ids, 30-day registration lifetime, rate limit at the proxy); `Status` line mentions phase 3. `CLAUDE.md` gains one line on CI (what it runs, that images are pushed only from `main` and tags).

#### 4. Repository settings (manual, outside git)

**Intent**: Settings that cannot live in files.

**Contract**: After the first push to `main`: both packages `anki-bridge-sync` and `anki-bridge-mcp` set to public in their package settings and linked to the repo; Settings → Code security: secret scanning and push protection on.

### Success Criteria:

#### Automated Verification:

- Workflow file is valid: `actionlint .github/workflows/ci.yml` (or `docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:latest`)
- Pull request run is green and pushes nothing: `gh run list --branch m3-images-deploy --limit 1`
- Run after the merge to `main` is green: `gh run list --branch main --limit 1`
- Images pull anonymously: `docker logout ghcr.io; docker pull ghcr.io/sebastian-kostecki/anki-bridge-mcp:<main sha>` (and `-sync`)

#### Manual Verification:

- Both packages are public and show the repo as their source on GitHub
- Secret scanning and push protection are on in the repo settings
- Dependabot shows the three ecosystems with no error
- In a throwaway clone: `deploy.sh <main sha>` brings the stack up `healthy` from the GHCR images, and `docker inspect` shows the `<sha>` tag on both containers
- A pushed test secret on a throwaway branch is blocked by push protection or flagged by the gitleaks job

**Implementation Note**: The automated rows that need `main` are checked after the merge; the change is archived only after they pass.

---

## Testing Strategy

### Unit Tests:

- Allowlist by `sub`: allowed, other id, allowed login with a foreign id, missing/empty `sub`.
- Config: id parsing from env (refused in yaml), non-numeric refused, old variable refused with a pointer to the new one, missing-variable report.
- Registration TTL present on the provider; the guard raises if FastMCP drops the attribute.

### Integration Tests:

- `scripts/smoke.sh`: real images, healthchecks via `up --wait`, a synthetic collection with media synced in, `/health` 200 and `/mcp` 401 from inside the stack, the dump opened with the pinned `anki` and its `media.db` holding the mp3, the sync server back to healthy after the dump, `deploy.sh` refusals.

### Manual Testing Steps:

1. MCP Inspector login against the local stack with the user's numeric id, then with a foreign id.
2. Dump of the local `test` profile opened in desktop Anki.
3. `deploy.sh` refusals and the failed-pull restore in a throwaway clone; after the first CI push, a full deploy from GHCR in a throwaway clone.

## Performance Considerations

The dump stops the sync server for the time of copying the databases and media (seconds for a personal collection); a client syncing at that moment gets an error and retries. CI adds about 3 minutes for building and smoke-testing the images.

## Migration Notes

Nothing is deployed yet. Local `.env` files must replace `ALLOWED_GITHUB_LOGINS` with `ALLOWED_GITHUB_IDS`; in Docker the server reports `ALLOWED_GITHUB_IDS` as missing, outside Docker it names the replacement. Existing client registrations in the `mcp-auth` volume keep working and get the TTL on their next token refresh. The private deployment plan should pick up the `/register` rate limit from the override example.

## References

- Source plan: `context/2026-12-04-anki-bridge-plan.md` (Phase 3, Public repo rules, Global constraints)
- Previous change: `context/archive/2026-12-07-m2-mcp-readonly/`
- Upload and media sync pattern: `mcp/tests/test_collection_sync.py:22`, `:107`
- Allowlist today: `mcp/anki_bridge/auth.py:19`
- Health of the sync server: `mcp/anki_bridge/collection.py:98`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles.

### Phase 1: Login hardening

#### Automated

- [x] 1.1 Full test suite passes: `scripts/test.sh` — b67d871
- [x] 1.2 No reference to `ALLOWED_GITHUB_LOGINS` is left outside the replacement error and its test — b67d871

#### Manual

- [ ] 1.3 MCP Inspector logs in with the user's id in `ALLOWED_GITHUB_IDS` and lists the tools
- [ ] 1.4 With another id in `ALLOWED_GITHUB_IDS`, the same login gets 401

### Phase 2: Compose healthchecks, override example, shared script helpers

#### Automated

- [x] 2.1 Tests still pass through the refactored runner: `scripts/test.sh` — b418035
- [x] 2.2 Base plus override example is valid Compose — b418035
- [x] 2.3 Base plus dev overlay is valid Compose — b418035
- [x] 2.4 Scripts pass shellcheck: `shellcheck scripts/*.sh` — b418035

#### Manual

- [ ] 2.5 Local dev stack `up -d --build --wait` returns with both containers healthy
- [ ] 2.6 Stopping `anki-sync` turns `anki-mcp` unhealthy, starting it turns it healthy again

### Phase 3: Dump script and stack smoke test

#### Automated

- [ ] 3.1 Smoke test passes from a clean state: `scripts/smoke.sh --build`
- [x] 3.1 Smoke test passes from a clean state: `scripts/smoke.sh --build` — 47fb675
- [x] 3.2 Scripts pass shellcheck: `shellcheck scripts/*.sh` — 47fb675
- [x] 3.3 Test suite still passes: `scripts/test.sh` — 47fb675

#### Manual

- [ ] 3.4 A dump of the local `test` profile opens in desktop Anki with cards and mp3
- [ ] 3.5 Dumping twice into the same target keeps the directory and leaves no temporary files

### Phase 4: Deploy script

#### Automated

- [x] 4.1 Scripts pass shellcheck: `shellcheck scripts/*.sh` — 14eefc9
- [x] 4.2 Smoke test with the deploy refusals passes: `scripts/smoke.sh --build` — 14eefc9

#### Manual

- [ ] 4.3 A dirty tracked file makes `deploy.sh` refuse without changes
- [ ] 4.4 A SHA not on `origin/main` is refused without changes
- [ ] 4.5 A failed pull leaves `HEAD` and `.env` exactly as before

### Phase 5: CI, GHCR and public-repo hygiene

#### Automated

- [x] 5.1 Workflow file is valid: `actionlint` — 35d2566
- [x] 5.2 Pull request run is green and pushes nothing — c08f1c5
- [x] 5.3 Run after the merge to `main` is green — dc939b2
- [x] 5.4 Images pull anonymously from GHCR by the `main` SHA — dc939b2

#### Manual

- [ ] 5.5 Both packages are public and linked to the repo
- [ ] 5.6 Secret scanning and push protection are on
- [ ] 5.7 Dependabot shows the three ecosystems with no error
- [ ] 5.8 `deploy.sh <main sha>` in a throwaway clone brings the stack up healthy from GHCR
- [ ] 5.9 A test secret is blocked by push protection or flagged by gitleaks
