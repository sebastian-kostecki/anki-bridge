<!-- IMPL-REVIEW-REPORT -->
# Implementation Review: Operations (plan phase 7)

- **Plan**: context/changes/m5-operations/plan.md
- **Scope**: Phases 1-2 of 3 (row 2.4 still open; phase 3 not started)
- **Reviewed phases**: 1, 2
- **Date**: 2026-12-13
- **Verdict**: NEEDS ATTENTION
- **Findings**: 0 critical, 4 warnings, 6 observations

## Verdicts

| Dimension | Verdict |
|-----------|---------|
| Plan Adherence | WARNING |
| Scope Discipline | PASS |
| Safety & Quality | WARNING |
| Architecture | PASS |
| Pattern Consistency | PASS |
| Success Criteria | WARNING |

## Automated checks

- `scripts/test.sh`: 392 passed.
- `scripts/smoke.sh --build`: passed, 41 s in total.
- Shellcheck: not installed locally; the CI `images` job passed.
- CI on PR #12: `test`, `secrets`, `images` all succeeded.
- IP/URL grep over the changed files: local and placeholder hits only. Deny-list check: no hits.

## Findings

### F1 — A crash-looping sync server is left stopped after a restore

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: scripts/restore-collection.sh:75-83
- **Detail**: Only `--status running` counts, so an `anki-sync` that is `restarting` or `exited` is stopped and not started again. Damaged data can cause exactly that, and it is when one restores. The script then prints `restored from` and exits 0 with the server down. The plan asked to restart only what was running, so the gap is partly in the plan.
- **Fix A ⭐ Recommended**: Count `restarting` as running, and when `anki-sync` is not started again, print that it was left stopped with the command to start it.
  - Strength: Covers the crash loop and keeps a deliberately stopped server stopped.
  - Tradeoff: An `exited` server still needs one manual command.
  - Confidence: MEDIUM — based on Docker status semantics, not reproduced on a real crash loop.
  - Blind spot: A server that is running but unhealthy makes `up --wait` fail after the swap; this is reported, but not tested.
- **Fix B**: Always start `anki-sync` after a successful restore.
  - Strength: The server is up after every successful restore.
  - Tradeoff: Changes the planned contract and starts a server that was stopped on purpose.
  - Confidence: HIGH — small change in the exit trap.
  - Blind spot: The docs and the header comment need the same change.
- **Decision**: FIXED via Fix A (crash loop reproduced on a dev stack: restarting before, healthy after)

### F2 — A dropped terminal leaves the services stopped

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: scripts/restore-collection.sh:70-72; scripts/dump-collection.sh (same gap, older than this change)
- **Detail**: INT and TERM are trapped, HUP is not. Under dash, HUP ends the script with 129 without running the EXIT trap, so an SSH drop during a large copy leaves the services down.
- **Fix**: Add `trap 'exit 129' HUP` to both scripts.
- **Decision**: FIXED

### F3 — The monitoring commands fail as written

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: docs/operations.md:152-156
- **Detail**: `curl -i "$MCP_BASE_URL/health"` relies on a variable that is only in `.env`, which nothing loads into the shell. Unset, curl fails with a bad URL. The plan requires every command to run as written (row 2.4).
- **Fix**: Use the `<MCP_BASE_URL>` placeholder, in line with line 3 of the guide, and say the value is the one in `.env`.
- **Decision**: FIXED

### F4 — Row 2.3 is ticked, but the check differed from its text

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Success Criteria
- **Location**: context/changes/m5-operations/plan.md:309
- **Detail**: The row asks for a check on the local dev stack, following the guide as written, where the mp3 plays. The PR says desktop Anki ran headless against a throwaway server, and lists the local dev stack and audio playback as not checked. So the commands in "Checking a backup on a throwaway server" (`COMPOSE_FILE` with the dev overlay) have not been run.
- **Fix A ⭐ Recommended**: Run that section once on the dev stack with synthetic cards and listen to the mp3.
  - Strength: Tests the only documented procedure that has not been run.
  - Tradeoff: A few minutes of manual work; creates local dev volumes.
  - Confidence: HIGH — the steps are already written.
  - Blind spot: Existing local dev volumes were not inspected.
- **Fix B**: Keep the tick and record the deviation under the row in the plan.
  - Strength: No extra work; the desktop behaviour itself was checked.
  - Tradeoff: The dev-overlay commands stay unproven.
  - Confidence: HIGH — the PR already states what was skipped.
  - Blind spot: None significant.
- **Decision**: FIXED via Fix A, except listening to the mp3 and desktop Anki on the dev stack (recorded in the plan addendum)

### F5 — Nothing prevents a restore from overlapping a dump

- **Severity**: 👁 OBSERVATION
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: scripts/restore-collection.sh:75-122
- **Detail**: A dump that is in progress (for example a scheduled one) restarts `anki-sync` on exit, possibly in the middle of the folder swap. Two restores at once share the staging folder. Inferred from the code.
- **Fix**: State in the Restore section that no dump, deploy or second restore may run at the same time, including scheduled ones. A shared lock in both scripts is the stronger option if this should be enforced.
- **Decision**: FIXED (documented; no lock added)

### F6 — An incomplete source passes validation

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: scripts/restore-collection.sh:25-41
- **Detail**: A raw copy of a user folder with a `-wal` file is accepted and the WAL is silently dropped, losing recent changes. A dump that failed while copying media has both databases and is accepted too. The previous folder is still moved aside in both cases.
- **Fix**: Refuse a source that holds `*-wal` or `*-journal` files, and say in the docs not to restore a dump that exited non-zero.
- **Decision**: FIXED

### F7 — A symlinked user folder restores nothing and reports success

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: scripts/restore-collection.sh:25-41, 162-172
- **Detail**: An absolute symlink passes the host check but does not resolve in the container, so zero users are restored with exit 0. A renamed folder also succeeds, as a new user, and leaves the real one untouched (visible only as `no previous folder`).
- **Fix**: Reject symlinked user folders and exit 1 when no user was restored.
- **Decision**: FIXED

### F8 — An interrupted or failed swap leaves traces the docs do not cover

- **Severity**: 👁 OBSERVATION
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: scripts/restore-collection.sh:147-172
- **Detail**: A kill or reboot between the two renames leaves no live user folder, and a server started then serves an empty collection. After a failed copy (disk full), `.<user>.restoring` stays and keeps using space. With several users, some may be restored and others not.
- **Fix**: Remove the staging folder on failure, and say in the docs to list the volume and check for `<user>` after an interrupted or failed run.
- **Decision**: FIXED

### F9 — Two edge cases in the guide

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: docs/operations.md:87, 148
- **Detail**: A second undo fails, because `mv -T` will not replace a non-empty `.<user>.undone-restore`. A rollback to a commit older than this change removes `scripts/restore-collection.sh` from the checkout, so "then restore" cannot run.
- **Fix**: Say to remove an old `.undone-restore` folder first, and to restore with a copy of the script (with `scripts/lib.sh`) or from a newer checkout in that rollback case.
- **Decision**: FIXED

### F10 — The smoke test checks are looser than their messages

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Success Criteria
- **Location**: scripts/smoke.sh:168-184
- **Detail**: The refusal check ("without stopping") only looks for a running `anki-sync`, so a stop followed by a restart would pass. `anki-mcp` is not checked right after the restore, and the later `up --wait` would hide a failure to restart it.
- **Fix**: Compare the container's `StartedAt` around the refusal, and assert that `anki-mcp` is running after the restore.
- **Decision**: FIXED
