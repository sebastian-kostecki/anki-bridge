---
date: 2026-12-13T06:35:33+01:00
researcher: Claude (Opus 5.5)
git_commit: 6353ec5ff9a3e6c00fd5e1d6648ddc6618475b1c65c73f764aa0eaa9636d1fc2
branch: m5-operations
repository: anki-bridge
topic: "Plan phase 7: restore proof, expected statuses for monitoring, docs/operations.md"
tags: [research, operations, dump, restore, smoke, health, deploy, docs]
status: complete
last_updated: 2026-12-13
last_updated_by: Claude (Opus 5.5)
---

# Research: plan phase 7 (Operations)

**Date**: 2026-12-13T06:35:33+01:00
**Researcher**: Claude (Opus 5.5)
**Git Commit**: 6353ec5 (`main`; branch `m5-operations` created from it, nothing committed yet)
**Branch**: m5-operations
**Repository**: anki-bridge

## Research Question

What of phase 7 of `context/2026-12-04-anki-bridge-plan.md` ("Operations") already works, what is missing, how should the "Done when" proof be built (a dump made by `scripts/dump-collection.sh`, restored into a throwaway sync server, lets a new client, the `test` profile, sync from it; synthetic data only), extending `scripts/smoke.sh` or a pytest test on the `sync_server` fixture, and what must `docs/operations.md` contain (backup, restore, upgrade, expected statuses for monitoring) in general terms?

## Summary

- **Checkbox 2 (`/health`) is implemented and tested; only the documentation is missing.** `/health` answers 200 only when the sync server's own `/health` answers 200 within 3 s, otherwise 503 (`mcp/anki_bridge/server.py:92-97`, `mcp/anki_bridge/collection.py:252-257`), pinned by `mcp/tests/test_server.py:186-190`; the smoke test checks `/health` 200 and `POST /mcp` without a token 401 against the built image (`scripts/smoke.sh:98-118`).
- **New fact for the monitoring docs: the token check must use `POST`.** With the production app options (`stateless_http=True`, default `json_response`, `server.py:380-389`), `GET /mcp` and `HEAD /mcp` answer **405**, not 401; `POST /mcp` without a token answers 401 (experiment E3 below). An uptime check that sends `GET` would never see the 401.
- **Checkbox 1 (restore) has no code or test in the repo.** The smoke test makes a dump and checks that it opens (`scripts/smoke.sh:149-155`, `scripts/smoke_client.py:75-110`), but nothing restores it into a server or syncs a client from it.
- **Checkbox 3: `docs/operations.md` has only the Media section** (`docs/operations.md:1-38`). Backup, restore, upgrade and monitoring are missing.
- **Recommendation for the proof: extend `scripts/smoke.sh`, not pytest.** Only the smoke test runs the real `dump-collection.sh` (it needs Docker and the sync image, and its Python is a heredoc inside the shell script, `scripts/dump-collection.sh:43-131`), so only the smoke test can prove "a dump made by `scripts/dump-collection.sh`". A pytest test would prove a reimplementation of the dump. The recommended shape restores over the smoke stack's own volume after the server has moved on past the dump, with the same restore commands the docs give, then has a new client download and checks the note count and the media file (details under "Proof options").
- **Restoring an older dump has consequences the docs must state** (experiments E1 and E2, pinned `anki` 26.09.5): a client that had synced with the server before the restore gets `SyncError` "Please use the Check Database function, then sync again. If problems persist, please force a one-way sync in the preferences screen." on its first sync, and a full-sync prompt on the next one. The `anki-mcp` working copy fails its first call after the restore with `SyncFailed` (same message) and recovers by itself on the second call through its existing download path. A new client gets `FULL_DOWNLOAD` and the dump's data.
- **Open choices for the plan** (see Open Questions): a `scripts/restore-collection.sh` versus commands in the docs; whether the restore procedure wipes the `anki-mcp` working copy or relies on its self-recovery; whether an automated "new client" satisfies the `test` profile wording or a manual row is added.

## Detailed Findings

### Phase 7 as written

- Three checkboxes and the "Done when" (`context/2026-12-04-anki-bridge-plan.md:312-320`): restore of a dump into a throwaway sync server; `/health` 200 only when the sync server answers plus documented expected statuses (`/health` 200, `/mcp` without token 401); `docs/operations.md` with backup, restore and upgrade "in general terms". Backups, monitoring and scheduled tasks themselves are out of this repo (`plan:314`).
- The `test` profile is defined in phase 1 as a separate desktop Anki profile pointed at a local server (`plan:250-252`). In this repo's automation a "new client" is a fresh `Collection` from the pinned `anki` package that logs in and full-downloads: `Desktop.sync_down` in `mcp/tests/test_collection_sync.py:54-63`, and the upload half of the smoke client (`scripts/smoke_client.py:47-72`).
- Status line to update at the end: `plan:3`.

### `/health` and the expected statuses (checkbox 2)

- Handler: no authentication; `{"status": "ok"}` with 200 when `working_copy.server_is_up()` is true, else `{"status": "sync_server_unreachable"}` with 503 (`server.py:92-97`).
- `server_is_up` opens the sync server's `/health` with a 3 s timeout and is true only for status 200; any `OSError` (refused, timeout, HTTP error) is false (`collection.py:252-257`). A monitor's timeout must therefore be longer than 3 s.
- Test: 200 against a running fixture server, 503 against `http://127.0.0.1:1/` (`test_server.py:186-190`). Token test: `POST /mcp` with no, a bogus Bearer or a Basic header answers 401 and the `WWW-Authenticate` header carries `resource_metadata` (`test_server.py:101-110`).
- Smoke: `/health` 200 and `POST /mcp` without a token 401 inside the running `anki-mcp` container (`smoke.sh:98-118`).
- Container healthchecks: `anki-sync` probes its own `/health` (`docker-compose.yml:38-48`); `anki-mcp` probes `/health` (`docker-compose.yml:112-122`), so an `anki-mcp` container turns unhealthy while the sync server is down; `deploy.sh` waits on these (`scripts/deploy.sh:100`).
- **E3** (this research; the test helpers' server built with the production options `stateless_http=True`, default `json_response`): `GET /mcp` 405, `HEAD /mcp` 405, `POST /mcp` without a token 401, `HEAD /health` 503 and `GET /health` 503 with `{"status":"sync_server_unreachable"}` while no sync server runs. Not checked: the same through a real reverse proxy (this repo ships only an example override).
- Verdict: the behaviour required by checkbox 2 exists and is tested; the expected statuses are documented nowhere in the repo (`docs/operations.md:1-38` covers media only).

### The dump (backup half, phase 3)

- Contract: `scripts/dump-collection.sh <existing-target-dir>`; exit 2 with usage when the argument is missing or not a directory (`dump-collection.sh:15-18`). Stops `anki-sync` for the copy and starts it again on exit only when it was running (`dump-collection.sh:21-36`); while it is stopped `anki-mcp` `/health` answers 503 and tool calls cannot sync.
- Layout: one folder per sync user under the target, `<target>/<user>/collection.anki2`, `media.db`, `media/` (`dump-collection.sh:91-109`), mirroring the server's `SYNC_BASE/<user>/`, so "a restore is a copy back" (`dump-collection.sh:6`).
- The databases are written with `sqlite3` `backup()` as single files with `journal_mode = delete`, from copies taken with their `-wal` (`dump-collection.sh:61-88`). Media files are copied over same-named files; nothing already in the target is deleted (`dump-collection.sh:103-108`), so a reused target keeps media deleted since.
- Runs in the sync image as root and hands every written file to the invoking user (`dump-collection.sh:133-140`, `own()` at `:57-58`). Prints counts and paths only; exits 1 when there is no user folder or any copy failed (`dump-collection.sh:112-126`).
- Not in a dump: `.env` (the sync user's hash, OAuth and ElevenLabs secrets), the `mcp-auth` volume (sign-ins), the `mcp-data` working copy (`docker-compose.yml:105-107, 130-133`). The working copy can always be downloaded again (`docs/operations.md:28-36`); lost sign-ins mean the connector signs in again (inference from the volume split, not tested).

### Restore (checkbox 1): what the server and the clients do

- The sync image runs as uid/gid 1000 (`anki`) with `SYNC_BASE=/data` (`sync/Dockerfile:8-11, 16-20`), so restored files in the volume must belong to 1000:1000; the dump's files belong to whoever ran the dump.
- A server stopped with `docker compose stop` leaves `-wal` files in the volume (`dump-collection.sh:38-42` copies them for that reason). A restore that copies only the main database files over them would let SQLite replay the old WAL over the restored file, so the restore must remove `collection.anki2-wal` and `media.db-wal` (and any `-shm`) of the user folder first.
- **E1** (this research; pinned `anki` 26.09.5 from `mcp/.venv`, a local `python -m anki.syncserver`; the dump made with `sqlite3` `backup()` the way `dump-collection.sh` does it, not by the script itself): a client uploads 2 notes; the server is stopped and dumped; the client adds a third note and syncs; the server is stopped, its `-wal` files removed, the dump's databases copied back, the server started.
  - The same client's next sync: `SyncError` "Please use the Check Database function, then sync again. If problems persist, please force a one-way sync in the preferences screen." Its sync after that: `required = FULL_SYNC`.
  - A `WorkingCopy` that had synced 3 notes before the restore: first session raises `SyncFailed` with the same message; the second session succeeds and holds 2 notes, i.e. it took the download path for `FULL_SYNC` with nothing unsynced (`collection.py:64-66, 97-99, 304-312`).
  - A new, empty client: `required = FULL_DOWNLOAD`; after the download it holds 2 notes (the dump's).
  - The original client, forced into a one-way sync (`mod_schema`), gets `FULL_SYNC`; uploading puts its 3 notes back on the server, which a second new client then downloads.
- **E2** (same setup, with media; the server's media folder replaced by the dump's): after the restore the server holds only the dump's media file. The client's forced full upload is followed by a media sync whose first run fails with `SyncError` "Please sync again..."; the retry succeeds and the server then holds both files; a new client downloads 2 notes and both media files.
- Consequences for the docs: after a restore, every device that synced before it must sync twice to reach the full-sync prompt (or force a one-way sync in its preferences), and the operator must decide per device: Upload only from the device whose copy should win (which undoes the restore for everything that device holds), Download everywhere else. The `anki-mcp` working copy either recovers on its own (one failed call, E1) or is wiped and downloaded again with the existing Media procedure (`docs/operations.md:28-36`); the media self-recovery of the working copy was not tested.

### Upgrade (deploy and rollback)

- `scripts/deploy.sh <full commit SHA on origin/main>`: lowercase hex of the repository's object-format length (64 here, SHA-256), anything else exits 2 before touching git or Docker (`deploy.sh:6-8, 49-60`); needs `.env` and no local changes to tracked files (`deploy.sh:68-76`); refuses a commit not on `origin/main` (`deploy.sh:78-82`).
- It checks out the commit detached, sets `IMAGE_TAG=<sha>` in `.env`, pulls; a failed pull restores the previous checkout and `.env` and exits 1 (`deploy.sh:84-98`). Then `docker compose up -d --no-build --wait --wait-timeout 180`; when the stack is not healthy it prints `docker compose ps` and the command to roll back to the previous SHA, and exits 1 without rolling back itself (`deploy.sh:100-105`).
- Images exist for a SHA only when CI pushed them: only from `main` and `v*` tags, and only after the smoke test passed on them (`.github/workflows/ci.yml:91-120`).
- The `anki` version is pinned once and must match the desktop client; server and clients are updated together (`docker-compose.yml:8-10`). Not verified: whether an older server opens a collection written by a newer `anki`; the safe documented path is a dump before an `anki` upgrade and a restore of it if a rollback crosses the version change (inference).
- The smoke test already pins the refusals of `deploy.sh` (`smoke.sh:120-147`).

### Proof options

Both options use synthetic data only.

| | A. Extend `scripts/smoke.sh` | B. pytest on a sync-server fixture |
|---|---|---|
| Uses the real `dump-collection.sh` | yes: it already runs it on the smoke stack (`smoke.sh:149-151`) | no: the script needs Docker, `docker compose` and the sync image, and its Python is a heredoc (`dump-collection.sh:43-140`); a test would copy files of a stopped server itself |
| Uses the real sync image and volume ownership (uid 1000) | yes | no: the fixture runs `python -m anki.syncserver` from the venv on a temp dir (`mcp/tests/conftest.py:167-197`) |
| Fixture support | the stack, a published sync port and the smoke client exist (`smoke.sh:74-95`, `smoke_client.py`) | `sync_server` always starts on a fresh, empty `SYNC_BASE` (`conftest.py:170-176`); a seeded variant is needed |
| Where it runs in CI | `images` job, after the image builds (`ci.yml:91-95`) | `test` job (`ci.yml:28-33`) |
| Added CI time | estimated 10-20 s (one stop/start of `anki-sync` with a 2 s start interval, `docker-compose.yml:47-48`, plus a 3-note download); not measured | a few seconds; not measured |
| Proves "Done when" | yes | only that `anki` serves copied files, which is a property of `anki`, not of this repo's dump |

Recommended shape of A (one evening):

1. After `check-dump` (`smoke.sh:155`), move the server past the dump: a new `smoke_client.py` command adds a fourth note through a normal sync (a fresh client downloads, adds, syncs). Without this, restoring over the same volume would be indistinguishable from doing nothing.
2. Restore the dump into the stack's `sync-data` volume with exactly the commands of the restore procedure (or `scripts/restore-collection.sh`, Open Question 1): stop `anki-mcp` and `anki-sync`, remove the user folder's `-wal`/`-shm`, copy the dump's files in, `chown` to 1000:1000, start again and wait for healthy.
3. A new client (another `smoke_client.py` command, the `test` profile's stand-in) logs in, gets `FULL_DOWNLOAD`, downloads collection and media, and must hold `expected_notes` (3, not 4) and `smoke.mp3` in its media folder.
4. Optional, cheap: `anki-mcp` `/health` 200 again after the restore.

This proves the dump script, the restore commands the docs give, the image's ownership rule, the WAL removal on a volume that really has a leftover WAL (the server was stopped by the dump without a checkpoint), and that a client syncs from the restored server. The smoke stack is the throwaway server: it runs in its own Compose project with a random password and is removed with its volumes on exit (`smoke.sh:37-52, 85-87`).

A cheaper variant A2 (start `python -m anki.syncserver` from the venv on a copy of the dump, no second Docker step) proves the dump's content and layout but not the restore commands or ownership; it saves about ten lines of shell.

### What `docs/operations.md` must contain

General terms only: "the server", "the reverse proxy", `docker compose` from the repository root; no hosts, deployment paths, schedules or backup tools of a real deployment (`CLAUDE.md` hard rules; `plan:9`).

1. **Backup**: `scripts/dump-collection.sh <existing dir>`; it stops the sync server for a few seconds (during which `anki-mcp` `/health` answers 503, relevant for monitoring), the layout per user, file ownership, that the target is never wiped and media accumulate, exit status. What else to keep: `.env` (secrets, kept separately); the working copy needs no backup; sign-ins are not in the dump. Copying the dump off the server is the deployment's job.
2. **Restore**: from a dump directory, into the running deployment or into a throwaway server to check a backup: stop both services; per user folder remove `-wal`/`-shm`, copy `collection.anki2`, `media.db` and `media/`, owner 1000:1000; start and wait for healthy. Afterwards: devices that synced before get the "Check Database" error once and then the full-sync prompt (Upload only from the copy that should win, Download elsewhere); the working copy fails one call and recovers, or is wiped and downloaded (Media section). Checking a backup: a new client downloads from the throwaway server and the counts match.
3. **Upgrade and rollback**: `scripts/deploy.sh <full SHA on main>` with its preconditions; images exist only for commits CI pushed; on "did not become healthy" run the printed command with the previous SHA; dump before an `anki` version change, which must match the desktop client.
4. **Monitoring**: `GET /health` 200 `{"status":"ok"}` / 503 `{"status":"sync_server_unreachable"}`, no token, timeout above 3 s; `POST /mcp` without a token 401 with `WWW-Authenticate` (a `GET` answers 405); 503 is expected for a few seconds during a dump.

## Code References

- `context/2026-12-04-anki-bridge-plan.md:3` - status line to update
- `context/2026-12-04-anki-bridge-plan.md:312-320` - phase 7 checkboxes and "Done when"
- `context/2026-12-04-anki-bridge-plan.md:250-252` - the `test` profile (phase 1)
- `mcp/anki_bridge/server.py:92-97` - `/health`
- `mcp/anki_bridge/server.py:380-389` - production HTTP options (`stateless_http=True`)
- `mcp/anki_bridge/collection.py:252-257` - `server_is_up`, 3 s timeout
- `mcp/anki_bridge/collection.py:64-66, 97-99, 304-312` - download path for `FULL_SYNC`/`FULL_DOWNLOAD` with nothing unsynced
- `mcp/tests/test_server.py:186-190` - `/health` 200/503 test
- `mcp/tests/test_server.py:101-110` - `POST /mcp` without a valid token 401
- `mcp/tests/conftest.py:161-197` - `sync_server` fixture (fresh, empty `SYNC_BASE`)
- `mcp/tests/test_collection_sync.py:30-63` - `Desktop` with `sync` and `sync_down`
- `scripts/smoke.sh:98-118` - `/health` and `/mcp` checks
- `scripts/smoke.sh:149-155` - dump and dump check
- `scripts/smoke_client.py:47-110` - `upload` and `check-dump`
- `scripts/dump-collection.sh:1-142` - the dump
- `scripts/deploy.sh:1-110` - deploy and rollback hint
- `docker-compose.yml:8-10, 38-48, 112-122, 130-133` - anki pin, healthchecks, volumes
- `sync/Dockerfile:16-20` - uid/gid 1000
- `.github/workflows/ci.yml:28-33, 91-120` - test job, smoke and image push
- `docs/operations.md:1-38` - Media section, wipe procedure at 28-36

## Architecture Insights

- Ops scripts follow one pattern: a POSIX shell wrapper that runs Python in the sync image through `docker compose run --rm --no-deps`, prints counts and paths only, and never deletes what it did not create (`dump-collection.sh`). A restore script would fit that pattern; restoring is the first operation that replaces server data, so it would need an explicit safeguard (for example moving the old user folder aside instead of deleting it).
- The smoke test is the repo's only end-to-end check of the production images and scripts and gates the image push (`ci.yml:91-120`), so a restore proof there also gates every release.
- The full-sync guard already covers the working copy after a restore: no new code is needed for `anki-mcp` to recover (E1).

## Historical Context (from prior changes)

- `context/archive/2026-12-08-m3-images-deploy/plan.md:41` and `plan-brief.md:34` - restore and `docs/operations.md` deferred to phase 7. Supported.
- `context/archive/2026-12-08-m3-images-deploy/plan.md:178` - dump contract: "run as the invoking user, no chown". Contradicted by the current script, which runs as root and hands the files over (`dump-collection.sh:38-42, 133-140`); the layout claim ("a restore is a copy back") still holds.
- `context/changes/m5-write-tools-audio/plan.md:47, 103` - phase 6 wrote only the Media section and left the rest of `docs/operations.md` to phase 7. Supported.

## Related Research

- `context/changes/m5-write-tools-audio/research.md` - working copy, media sync and the media guard that the restore procedure relies on.

## Open Questions

1. **Restore as a script or as commands in the docs?** Recommended: `scripts/restore-collection.sh <dump-dir>` in the pattern of `dump-collection.sh`, called by the smoke test, so the docs point at tested code; it moves the old user folder aside rather than deleting it. Alternative: commands in `docs/operations.md`, repeated in `smoke.sh` (cheaper, can drift).
2. **`anki-mcp` after a restore:** recommended in the docs: wipe the working copy and run the media download again (deterministic, already documented); mention that without it the first tool call fails once and the next one recovers. Alternative: rely on the self-recovery only.
3. **The `test` profile:** recommended: the automated new client in the smoke test satisfies "Done when" (as `smoke_client.py` already stands in for the desktop elsewhere); optionally a manual row pointing the desktop `test` profile at a local server restored from a dump.
4. **Media on restore into a running deployment:** replace the user's media folder with the dump's (as in E2) or copy over it. Replacing matches the restored `media.db`; copying over leaves files the restored `media.db` does not list. Not tested what the server does with such files; recommended: replace (old folder moved aside).
