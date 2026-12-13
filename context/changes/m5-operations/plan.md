# Operations (plan phase 7) Implementation Plan

## Overview

Finish phase 7 of `context/2026-12-04-anki-bridge-plan.md`. Add a tested restore of a dump (`scripts/restore-collection.sh`). Prove in the smoke test that a dump made by `scripts/dump-collection.sh`, restored into the throwaway smoke stack, lets a new client full-download it. Write the backup, restore, upgrade and monitoring sections of `docs/operations.md` in general terms. Then tick the phase 7 checkboxes. Docs and tests only: nothing is deployed.

## Current State Analysis

- `/health` already answers 200 only when the sync server's `/health` answers 200 within 3 s, otherwise 503 (`mcp/anki_bridge/server.py:92-97`, `mcp/anki_bridge/collection.py:252-257`). This is pinned by `mcp/tests/test_server.py:186-190`. The smoke test checks `/health` 200 and `POST /mcp` without a token 401 (`scripts/smoke.sh:98-118`). Nothing documents the expected statuses.
- With the production options, `GET /mcp` and `HEAD /mcp` answer 405 and only `POST /mcp` without a token answers 401 (research E3). An uptime check must use `POST`.
- The smoke test makes a dump with the real script and opens it (`scripts/smoke.sh:149-155`, `scripts/smoke_client.py:75-110`). Nothing restores a dump or syncs a client from one.
- `dump-collection.sh` dumps every directory under the sync volume (`scripts/dump-collection.sh:113`) and writes `<target>/<user>/{collection.anki2,media.db,media/}` as single-file databases (`journal_mode = delete`).
- The sync image runs as `anki`, uid/gid 1000, with `SYNC_BASE=/data` (`sync/Dockerfile:16-20`). Its files in the volume must belong to that user.
- Restoring an older dump (research E1, E2): a device that synced before the restore gets `SyncError` "Please use the Check Database function, then sync again. ..." on its next sync, then a full-sync prompt. The `anki-mcp` working copy fails one call with `SyncFailed` and recovers on the next. A new client gets `FULL_DOWNLOAD` and the dump's data.
- `docs/operations.md` has only the Media section (`docs/operations.md:1-38`), including the wipe-and-download procedure for the working copy (`:28-36`).
- CI runs `shellcheck scripts/*.sh` and the smoke test in the `images` job, which gates the image push (`.github/workflows/ci.yml:45-120`). Shellcheck is not installed locally.

## Desired End State

- `scripts/restore-collection.sh <dump-dir>` puts every user folder of a dump into the sync volume. It moves each existing folder aside instead of deleting it, and restarts what was running.
- The smoke test, on every push, does the following: dumps, moves the server past the dump (4 notes), restores, and checks that a new client downloads the dump's 3 notes and the mp3. It also checks that the old folder was moved aside and that a dump taken after the restore contains only the user folder.
- `docs/operations.md` covers Backup, Restore, Upgrade and rollback, Monitoring and the existing Media section, with no deployment-specific details.
- The phase 7 checkboxes are ticked and the plan's status line says phase 7 is done in the repo.

Verify with `scripts/smoke.sh --build` locally, CI green on the branch, and the manual desktop `test` profile check in phase 2.

### Key Discoveries:

- Moving the whole user folder aside also takes its leftover `collection.anki2-wal` / `media.db-wal` with it (the dump stops the server without a checkpoint). The restored folder therefore never sits next to an old WAL, and no separate WAL removal is needed (research, "Restore").
- Replacing the whole folder also settles media, but only for a dump written into a new, empty directory: the restored folder then holds exactly the dump's `media/`, which matches the restored `media.db` (research open question 4). `dump-collection.sh` never wipes its target, so a reused target also holds media files deleted since, which the restored `media.db` does not list; what the server does with them is untested. The docs therefore say to dump into a new, empty directory when the dump may be restored.
- A dump folder's name is the sync user name. A server configured with a different user would not serve it, so the server you restore into must have the same sync user.
- The dev stack uses `docker-compose.dev.yml` (its own image names). The scripts call plain `docker compose`, so against the dev stack they need `COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml`.
- Ops scripts follow one pattern: a POSIX sh wrapper, Python as a heredoc run in the sync image via `docker compose run --rm -T --no-deps --user 0:0 --entrypoint python`, counts and paths only in the output, never deleting what they did not create (`scripts/dump-collection.sh:43-140`).

## What We're NOT Doing

- No pytest restore test: only the smoke test runs the real dump script, image and volume ownership (research, "Proof options").
- No wiping of the `mcp-data` working copy by the restore script. The docs order the existing Media wipe procedure around the restore: remove `anki-mcp` and its volume first, so the restore restarts only `anki-sync`, then download again.
- No restore of `.env`, sign-ins (`mcp-auth`) or the working copy. They are not in a dump.
- No automatic removal of moved-aside folders. The docs say how to clear them.
- No backup schedule, off-server copy, monitoring setup or deployment-specific values. Those live in the private deployment plan.
- No change to `deploy.sh`, `/health` or any MCP code.
- No change to any deployment's own restore procedure or restore test. Aligning them with `restore-collection.sh` is the deployment's job, tracked outside this repo.
- No README work (phase 8). No update of the umbrella roadmap (a separate commit there).
- No deployment: nothing in this change runs on the server.

## Implementation Approach

The restore is a script in the dump script's pattern, so the docs point at code the smoke test runs on every push. The smoke test reuses its stack as the throwaway server. It moves the server past the dump first; otherwise restoring over the same volume would look the same as doing nothing. The docs come after the script, so they can quote its real behaviour and output. The manual desktop check follows the docs as written. Closing phase 7 waits for the review.

## Critical Implementation Details

**State sequencing in the restore.** For each user: copy the dump into a staging folder in the volume and set its owner. Only then rename the existing folder aside, then rename the staging folder into place. If the copy fails, the live folder is untouched. Validate the whole dump before stopping any service.

**Dot-prefixed names are reserved.** Moved-aside and staging folders start with `.`. `dump-collection.sh` must skip dot-prefixed folders, or the next dump would treat `.<user>.before-restore-…` as a user and dump it. A side effect to document: moved-aside folders are not in backups.

## Phase 1: Restore script and smoke proof

### Overview

Add `scripts/restore-collection.sh`, make the dump skip reserved folders, and extend the smoke test and its client so CI proves dump → restore → new client download.

### Changes Required:

#### 1. Restore script

**File**: `scripts/restore-collection.sh` (new, executable, LF)

**Intent**: Put every user folder of a dump back into the `sync-data` volume, keeping the previous folders, so that a restore is one tested command for both a real deployment and a throwaway server.

**Contract**:
- Usage: `scripts/restore-collection.sh <dump-dir>`. Exit 2 with a usage line when the argument is missing or not a directory, as `dump-collection.sh` does.
- Before stopping anything: the dump must hold at least one non-dot folder, and every non-dot folder must contain the files `collection.anki2` and `media.db`. `media/` is optional. Otherwise it prints what is missing and exits 1, with services untouched.
- It records which of `anki-sync` and `anki-mcp` are running and stops both (`anki-mcp` too, so no tool call syncs during the swap). On exit, success or failure, it starts again only the services that were running and waits for them to be healthy (`docker compose up -d --no-build --wait <services>`). Mirror the trap structure of `dump-collection.sh:21-36`.
- The copy runs in the sync image as root, with the dump mounted read-only and the volume read-write. For each dump folder `<user>`:
  1. Copy `collection.anki2`, `media.db` and `media/` into `/data/.<user>.restoring`, removing a stale one first, since only this script creates it.
  2. Give every copied path to the image's runtime user, looked up by name (`anki`) and not hardcoded. Files are not readable by other users.
  3. If `/data/<user>` exists, rename it to `/data/.<user>.before-restore-<UTC %Y%m%dT%H%M%SZ>`. Fail if that name already exists.
  4. Rename the staging folder to `/data/<user>`. If this rename fails, rename the moved-aside folder back to `/data/<user>` before reporting the failure, so the server never starts without a user folder (it would serve an empty collection).
- Users in the volume that are not in the dump are left alone.
- Output: one line per user with the media file count and the moved-aside folder name (or "no previous folder"). No file contents, no secrets. Exit 1 if any user failed, after reporting it by type and message, as in `dump-collection.sh:122-124`.
- A header comment in the style of `dump-collection.sh:1-7`, which also says that the server must have the dump's sync user and that the working copy is not touched.

#### 2. Dump skips reserved folders

**File**: `scripts/dump-collection.sh`

**Intent**: Moved-aside and staging folders must not be dumped as users.

**Contract**: `main()` selects only directories whose name does not start with `.` (`:113`). The "no user folder" error stays for a volume with only dot folders. Add one sentence to the header comment.

#### 3. Smoke client commands

**File**: `scripts/smoke_client.py`

**Intent**: A fresh client that full-downloads from the server stands in for the desktop `test` profile, as `upload` already stands in for the desktop elsewhere.

**Contract**:
- A shared helper downloads into a new temporary collection: log in, `sync_collection`, full download when required, reopen, sync media and wait. It returns the `required` value of the first sync. It follows the pattern of `upload` (`:47-72`) and `Desktop.sync_down` in `mcp/tests/test_collection_sync.py:54-63`.
- `add-note <url> <user> <password>`: downloads, adds a fourth Basic note (`delta` / `fourth`) to deck `Smoke`, and syncs it with a normal sync (not a full upload). Fails if the sync after the change still needs a full sync.
- `download-check <url> <user> <password> <expected-notes>`: downloads into an empty collection. It fails unless the first sync required `FULL_DOWNLOAD`, the note count equals `<expected-notes>`, and `smoke.mp3` in the collection's media folder has exactly `MEDIA_BYTES`.
- The module docstring documents both commands. The password is never printed.

#### 4. Smoke test steps

**File**: `scripts/smoke.sh`

**Intent**: Prove the "Done when" on the throwaway stack with the real dump script and the real restore script.

**Contract**: after `check-dump` (`:155`), in this order:
1. Refusals: `restore-collection.sh` with no argument exits 2. With an empty directory it exits 1, and `anki-sync` is still running afterwards.
2. `smoke_client.py add-note`, then `download-check … 4`: the server has moved past the dump.
3. `scripts/restore-collection.sh "$dump"`. It restarts both services and waits for healthy, which includes `anki-mcp` `/health` 200.
4. `download-check … 3`: a new client gets the dump's 3 notes and the mp3.
5. The volume holds exactly one `.smoke.before-restore-*` entry next to `smoke`. List it with a `docker compose run --rm --no-deps` of the sync image, mounting `sync-data` read-only.
6. A second dump into a fresh directory holds only the folder `smoke`, and `check-dump` on it finds 3 notes. Then `docker compose up -d --no-build --wait`, as after the first dump.
- Update the header comment (`:2-6`) to mention the restore.

### Success Criteria:

#### Automated Verification:

- Existing tests still pass: `scripts/test.sh`
- Smoke test passes from freshly built images, including every new step: `scripts/smoke.sh --build`
- Shellcheck passes on all scripts, including `restore-collection.sh` (CI `images` job; shellcheck is not installed locally)
- CI is green on the `m5-operations` branch (test, secrets, images)

#### Manual Verification:

- The smoke run's added time is measured locally and noted in the PR (research estimate 10-20 s)
- A deliberately broken restore fails the smoke test: temporarily skip the swap in `restore-collection.sh`, and `download-check … 3` must fail on 4 notes (revert afterwards)

**Implementation Note**: After this phase and its automated verification, pause for confirmation of the manual checks before phase 2.

---

## Phase 2: docs/operations.md

### Overview

Write the backup, restore, upgrade and monitoring procedures in general terms, using the scripts' real behaviour, and check the restore section by hand with the desktop `test` profile.

### Changes Required:

#### 1. Operations guide

**File**: `docs/operations.md`

**Intent**: One place for an operator of any deployment to back up, restore, upgrade, roll back and monitor the stack. It speaks only of "the server" and "the reverse proxy", with `docker compose` run from the repository root.

**Contract**: sections in this order. The existing Media section is kept unchanged at the end, and the restore section links to its wipe procedure.
- **Backup**:
  - `scripts/dump-collection.sh <existing dir>`. It stops the sync server for a few seconds, during which `anki-mcp` `/health` answers 503.
  - Layout `<dir>/<user>/{collection.anki2,media.db,media/}`. Files belong to the user who ran it. The target is never wiped, so media accumulate: for a dump that may be restored, use a new, empty directory (a reused one restores media files the restored `media.db` does not list).
  - Exit status. Dot-prefixed folders are skipped.
  - Not in a dump: `.env` (keep it separately, it holds secrets) and sign-ins (the connector signs in again). The working copy needs no backup.
  - Copying the dump off the server is the deployment's job.
- **Restore**:
  - When to use it, and to dump the current state first if it should be kept: moved-aside folders are not in backups.
  - Prerequisite: the server has the dump's sync user.
  - `scripts/restore-collection.sh <dump-dir>`: what it does, its output, and that users not in the dump are untouched.
  - The procedure, in this order, so that no tool call syncs the old working copy against the restored server:
    1. Remove the `anki-mcp` container and the `mcp-data` volume: the first commands of the Media wipe procedure (link to it).
    2. `scripts/restore-collection.sh <dump-dir>`. `anki-mcp` is not running, so it restarts only `anki-sync`.
    3. Download the working copy again (`python -m anki_bridge.media_sync`, as in the Media section), then `docker compose up -d anki-mcp`.
    - Without steps 1 and 3, the first tool call fails once and the next one recovers; the working copy's media after that are untested.
  - Afterwards, on each device: desktop Anki shows the "Check Database" message on its first sync and the full-sync prompt on the next (checked in 2.3); other clients, such as AnkiDroid, show a sync error and then a full-sync prompt, and the choice is the same. Choose **Download** to get the restored state. Choose **Upload** only from the one device whose copy should win, which undoes the restore for what that device holds.
  - Undoing a restore: stop both services, move the restored `<user>` folder aside, rename `.<user>.before-restore-<UTC>` back to `<user>` (its WAL travels with it), start again. Devices then go through the same full-sync prompt.
  - Clearing moved-aside folders once satisfied: the list and remove commands, run in the sync image against `sync-data`.
  - **Checking a backup on a throwaway server**:
    - A local dev stack whose `.env` has the dump's sync user.
    - `COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml` for the scripts.
    - Restore, point a separate desktop profile (never the main one) at it, choose Download, compare counts.
    - Data restored locally never leaves the machine.
- **Upgrade and rollback**:
  - `scripts/deploy.sh <full commit SHA on origin/main>` and its preconditions: `.env`, no local changes to tracked files, commit on `origin/main`, full SHA of the repository's object format.
  - Images exist only for commits CI pushed: `main` and `v*`, after the smoke test passed.
  - On "did not become healthy", run the printed command with the previous SHA. A rollback is the same command.
  - An `anki` version change: dump first, and update the desktop and phone clients together (`docker-compose.yml` `x-anki-version`). If a rollback crosses the version change, restore the dump taken before it. Whether an older server opens a newer collection is untested.
- **Monitoring**:
  - `GET /health`, no token: 200 `{"status":"ok"}`, or 503 `{"status":"sync_server_unreachable"}`. The check's timeout must be above 3 s.
  - `POST /mcp` without a token: 401 with a `WWW-Authenticate` header carrying `resource_metadata`. `GET` and `HEAD /mcp` answer 405, so they do not test the token check.
  - 503 is expected for a few seconds during a dump, a restore or a deploy.
  - These are the server's answers. The reverse proxy should pass them through unchanged.

#### 2. Commands list

**File**: `CLAUDE.md` (bridge)

**Intent**: Agents find the new script next to the dump.

**Contract**: one line under "Commands": `scripts/restore-collection.sh <dir>`, with a short comment (restores a dump into the sync server's volume; moves old folders aside; stops both services while it runs).

### Success Criteria:

#### Automated Verification:

- No deployment-specific details in the changed files: every file in `git diff main --name-only` (docs, `CLAUDE.md`, scripts and `context/changes/m5-operations/`) passes `grep -nE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+|https?://'` with only local or placeholder hits, and a local deny-list check finds nothing. The deny list (the real deployment's domain, host paths, schedule times and backup tool names) is read from the private deployment docs at run time and never written into this repo.
- The secret scan passes in CI (gitleaks)

#### Manual Verification:

- Desktop `test` profile restore check on the local dev stack, following `docs/operations.md` as written:
  1. Dump the dev stack with the `test` profile's synthetic cards.
  2. Add a card in the profile and sync.
  3. Follow the docs' restore procedure (working copy removed first, restore, download again) with `COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml`.
  4. The profile's first sync shows the "Check Database" message and the next one the full-sync prompt. After **Download** it holds the dump's cards, and the mp3 plays.
  5. Fix the docs wherever the desktop behaves differently.
- The docs read correctly for a stranger: every command can be run from the repository root, and nothing names a real deployment

**Implementation Note**: After this phase, pause for confirmation of the manual checks, then run `/10x-impl-review` before phase 3.

---

## Phase 3: Close phase 7

### Overview

After the review passes, mark phase 7 done in the bridge plan and merge.

### Changes Required:

#### 1. Bridge plan

**File**: `context/2026-12-04-anki-bridge-plan.md`

**Intent**: Record that phase 7 is done in the repo.

**Contract**:
- Tick the three phase 7 checkboxes (`:316-318`).
- Add one sentence under the list saying how "Done when" is met: the smoke test's new client, plus the manual desktop `test` profile check.
- Extend the status line (`:3`) with "phase 7 done in the repo (<date>, `context/changes/m5-operations/`)". Keep the existing wording about phase 6.

### Success Criteria:

#### Automated Verification:

- The three phase 7 lines are ticked: `sed -n '/^### Phase 7/,/^### Phase 8/p' context/2026-12-04-anki-bridge-plan.md | grep -c '^- \[x\]'` prints 3
- CI is green on `main` after the merge

#### Manual Verification:

- The status line reads correctly, and phase 6's wording is unchanged
- The `m5-operations` branch is merged to `main` after review, and nothing is deployed

---

## Addendum: implementation review (2026-12-13)

Changes made after `reviews/impl-review.md`:

- The restore also restarts a service that was `restarting`, traps HUP (the dump too), and says when `anki-sync` stays stopped.
- It refuses a source with a non-empty `-wal` or `-journal` file or a symbolic link, fails when the container sees no user folder, and removes the staging folder of a failed copy.
- Row 2.3: the desktop Anki check ran headless against a throwaway server, not the dev stack. The guide's procedure then ran on the dev overlay (isolated project name, temporary env file, synthetic data) with the smoke client in place of desktop Anki. Audio was compared by size and bytes, not listened to; AnkiDroid was not checked.

## Testing Strategy

### Unit Tests:

- None new: no MCP code changes. `scripts/test.sh` guards against regressions.

### Integration Tests:

- `scripts/smoke.sh` is the integration test. It checks the restore refusals, the move past the dump, the restore, the new-client download (`FULL_DOWNLOAD`, note count, mp3 bytes), the moved-aside folder, and the dump that skips reserved folders.

### Manual Testing Steps:

1. Break the swap in `restore-collection.sh` and see the smoke test fail on 4 notes. Revert.
2. Run the desktop `test` profile restore check on the dev stack, following the docs.
3. Read the docs end to end for private details and runnable commands.

## Performance Considerations

The smoke test gains two stop/start cycles of `anki-sync` (restore, second dump) and three small downloads. That adds an estimated 10-20 s to the `images` job. Measure it and note it in the PR.

## Migration Notes

None. Existing dumps keep their layout and restore as they are. Existing volumes have no dot-prefixed folders until the first restore.

## References

- Research: `context/changes/m5-operations/research.md`
- Phase 7: `context/2026-12-04-anki-bridge-plan.md:312-320`
- Pattern to follow: `scripts/dump-collection.sh:1-142`
- Smoke stack and client: `scripts/smoke.sh:85-155`, `scripts/smoke_client.py:47-110`
- Download pattern: `mcp/tests/test_collection_sync.py:54-63`
- Working copy wipe: `docs/operations.md:28-36`
- Sync image user: `sync/Dockerfile:16-20`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: Restore script and smoke proof

#### Automated

- [x] 1.1 Existing tests still pass: `scripts/test.sh` — 99f5acb
- [x] 1.2 Smoke test passes from freshly built images, including every new step: `scripts/smoke.sh --build` — 99f5acb
- [x] 1.3 Shellcheck passes on all scripts, including `restore-collection.sh` (CI `images` job) — 99f5acb
- [x] 1.4 CI is green on the `m5-operations` branch (test, secrets, images) — 99f5acb

#### Manual

- [x] 1.5 The smoke run's added time is measured locally and noted in the PR — 99f5acb
- [x] 1.6 A deliberately broken restore fails the smoke test — 99f5acb

### Phase 2: docs/operations.md

#### Automated

- [x] 2.1 No deployment-specific details in the changed files — 468c0d5
- [x] 2.2 The secret scan passes in CI (gitleaks) — 468c0d5

#### Manual

- [x] 2.3 Desktop `test` profile restore check on the local dev stack, following `docs/operations.md` as written — 468c0d5
- [x] 2.4 The docs read correctly for a stranger — 4157c10

### Phase 3: Close phase 7

#### Automated

- [x] 3.1 The three phase 7 lines are ticked — dca9fc3
- [x] 3.2 CI is green on `main` after the merge — 65d5a20

#### Manual

- [x] 3.3 The status line reads correctly, and phase 6's wording is unchanged
- [x] 3.4 The `m5-operations` branch is merged to `main` after review, and nothing is deployed — 65d5a20
