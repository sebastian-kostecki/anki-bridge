# Operations (plan phase 7) — Plan Brief

> Full plan: `context/changes/m5-operations/plan.md`
> Research: `context/changes/m5-operations/research.md`

## What & Why

Phase 7 of the bridge plan asks for three things. First, a restore of a `dump-collection.sh` dump into a throwaway sync server that a new client can sync from. Second, documented expected statuses for uptime checks. Third, `docs/operations.md` with backup, restore and upgrade. A real backup has been restored once outside this repo, but the repo has no repeatable proof and no written procedure. Target: done by 2026-12-17, in one evening.

## Starting Point

`/health` (200 only when the sync server answers, otherwise 503) is implemented and tested. The smoke test already makes a dump with the real script and opens it. Nothing restores a dump. `docs/operations.md` has only the Media section.

## Desired End State

`scripts/restore-collection.sh <dump-dir>` restores a dump in one command and keeps the previous data. On every push, CI does the following: dumps the smoke stack, moves it past the dump, restores, and has a new client download the dump's 3 notes and mp3. `docs/operations.md` tells any operator how to back up, restore, check a backup, upgrade, roll back and monitor, without naming a real deployment. Phase 7 is ticked.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) | Source |
| --- | --- | --- | --- |
| Where the proof runs | Extend `scripts/smoke.sh`, not pytest | Only the smoke test runs the real dump script, image and uid 1000 ownership | Research |
| Restore form | `scripts/restore-collection.sh`, called by the smoke test | The docs point at code CI runs on every push, so they cannot drift | Plan |
| Old data on restore | Whole user folder moved aside to `.<user>.before-restore-<UTC>`, after staging | Nothing is deleted, the old WAL leaves with the folder, and media match the restored `media.db` | Plan |
| Reserved names | `dump-collection.sh` skips dot-prefixed folders | Otherwise moved-aside folders would be dumped as users | Plan |
| Working copy after restore | Docs order the existing Media wipe around the restore: remove `anki-mcp` and `mcp-data` first, restore, download again | Deterministic, and no tool call runs in between; media self-recovery was never tested | Plan, plan review F1 |
| `test` profile wording | Automated new client in the smoke test + one manual desktop check on the dev stack | Meets "Done when" literally and checks the desktop prompts the docs describe | Plan |
| Monitoring token check | `POST /mcp` without a token → 401; `GET`/`HEAD` → 405 | An uptime check that sends `GET` never sees the 401 | Research |

## Scope

**In scope:**
- `scripts/restore-collection.sh`, and the dump skipping dot-prefixed folders
- Two `smoke_client.py` commands (`add-note`, `download-check`) and the new smoke steps
- `docs/operations.md`: Backup, Restore, Upgrade and rollback, Monitoring; one `CLAUDE.md` command line
- Ticking phase 7 and updating the plan's status line after review

**Out of scope:**
- A pytest restore test; MCP, `/health` or `deploy.sh` changes
- The restore script wiping the working copy; automatic removal of moved-aside folders
- Backup schedules, off-server copies, monitoring setup and anything deployment-specific (private plan)
- Deployment, README (phase 8) and the umbrella roadmap (a separate commit)

## Architecture / Approach

The restore follows the dump script's pattern: a POSIX sh wrapper, Python run in the sync image as root, counts and paths only in the output. It validates the dump before stopping anything and stops `anki-sync` and `anki-mcp`. For each user it stages a copy owned by `anki`, moves the live folder aside, and swaps the staged copy in. Then it restarts what was running and waits for healthy. The smoke stack serves as the throwaway server. Smoke sequence: dump → add a 4th note → new client sees 4 → restore → new client sees 3 + mp3 → moved-aside folder exists → a second dump holds only `smoke/`.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Restore script and smoke proof | Tested restore command, with CI proving dump → restore → download | Shellcheck runs only in CI; added smoke time is not yet measured (estimate 10-20 s) |
| 2. docs/operations.md | Backup, restore, upgrade/rollback, monitoring; manual desktop `test` profile check | The desktop's real messages after a restore differ from the research's library messages |
| 3. Close phase 7 | Checkboxes ticked, status line updated, merged after review | None of note |

**Prerequisites:** Docker and uv locally; the local dev stack and the desktop `test` profile for the manual check; phase 6 deployed (it is).
**Estimated effort:** One evening for phases 1-2, plus a short session after review for phase 3.

## Open Risks & Assumptions

- The sync server ignores dot-prefixed folders in `SYNC_BASE`. This is untested, so the smoke test covers it: the server runs and serves with `.smoke.before-restore-*` present.
- Whether an older server opens a collection written by a newer `anki` is untested. The docs therefore prescribe a dump before an `anki` version change.
- The statuses through a real reverse proxy are not checked in this repo. The docs state the server's answers and that the proxy should pass them through.

## Success Criteria (Summary)

- `scripts/smoke.sh --build` and CI pass, with the restore proof included. A deliberately broken restore makes the smoke test fail.
- The desktop `test` profile, following `docs/operations.md`, gets the documented prompts and downloads the restored cards and mp3.
- Phase 7 is ticked in the bridge plan, with no deployment-specific details anywhere in the repo.
