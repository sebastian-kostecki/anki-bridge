<!-- PLAN-REVIEW-REPORT -->
# Plan Review: Operations (plan phase 7)

- **Plan**: `context/changes/m5-operations/plan.md`
- **Mode**: Deep (checks run inline, no sub-agent)
- **Date**: 2026-12-13
- **Verdict**: REVISE (minor) → SOUND after fixes
- **Findings**: 0 critical, 3 warnings, 3 observations

## Verdicts

| Dimension | Verdict |
|-----------|---------|
| End-State Alignment | PASS |
| Lean Execution | PASS |
| Architectural Fitness | PASS |
| Blind Spots | WARNING |
| Plan Completeness | WARNING |

## Grounding

7/7 paths ✓ (`scripts/restore-collection.sh` absent, as a new file should be), 8/8 symbols ✓ (dump `main()` :113, trap :21-36, smoke :149-155, `upload` :47-72, `Desktop.sync_down` :54-63, phase 7 :316-318, `sync/Dockerfile` :16-20, wipe :28-36), brief↔plan ✓, Progress↔Phase ✓

## Findings

### F1 — The restore restarts anki-mcp before the documented wipe

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Blind Spots
- **Location**: Phase 1 §1 (restart contract), Phase 2 Restore → "Afterwards"
- **Detail**: The working copy is wiped because its media recovery after a restore was never tested. But `restore-collection.sh` starts `anki-mcp` again as soon as it finishes, and the docs only tell the operator to wipe after that. A tool call in that gap runs the untested path (one `SyncFailed`, then a full download plus a media sync against a server whose media usn went backwards). The Media wipe procedure already begins with `docker compose rm --stop --force anki-mcp`. Run before the restore, it means the script finds `anki-mcp` not running and restarts only `anki-sync`.
- **Fix**: Order the docs' restore procedure as: remove the `anki-mcp` container and the `mcp-data` volume → `restore-collection.sh` (restarts only `anki-sync`) → download the working copy again → `up -d anki-mcp`. Keep the "fails once, then recovers" note for operators who skip it.
  - Strength: Docs only. The window disappears, and the reason for choosing the wipe holds.
  - Tradeoff: The Restore section gets slightly longer.
  - Confidence: HIGH. `ps --status running` finds no `anki-mcp` after `rm`, and the contract restarts only what was running.
  - Blind spot: The manual check 2.3 has to follow this order to exercise it.
- **Decision**: FIXED (Restore procedure steps 1-3 in Phase 2, scope line, manual check 2.3 step 3, brief decision row)

### F2 — "Media match media.db" is false for a reused dump target

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Blind Spots
- **Location**: Key Discoveries (2nd bullet); Phase 2 Backup/Restore
- **Detail**: The Key Discoveries say the restored folder's `media/` matches the restored `media.db`. But the dump never wipes its target (`dump-collection.sh:103-108`), so a reused target holds media files the restored `media.db` no longer lists. What the server does with them is untested (research open question 4).
- **Fix**: Correct the claim. The docs recommend dumping into a new, empty directory when the dump may be restored.
- **Decision**: FIXED

### F3 — The privacy check misses most of what it claims to check

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Completeness
- **Location**: Phase 2 Success Criteria (2.1)
- **Detail**: The criterion promises no hostnames, schedules or absolute host paths. Its command only greps `docs/operations.md` for IPs and URLs. It skips `CLAUDE.md`, the scripts and the committed change folder, and cannot catch a bare domain, a host path, a time of day or a tool name. The private deployment docs already contain a restore procedure with real values that an implementer could adapt.
- **Fix**: Check every file in `git diff main --name-only`, plus a local deny-list check whose patterns are read from the private deployment docs at run time and never committed.
- **Decision**: FIXED (criterion text and Progress title 2.1 updated before implementation)

### F4 — No way back from a restore

- **Severity**: OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Blind Spots
- **Location**: Phase 1 §1 steps 3-4; Phase 2 Restore
- **Detail**: The old folder is moved aside so a restore can be undone, but the docs only say how to delete moved-aside folders. If step 4 fails after step 3, there is no live user folder, and the server would serve an empty collection.
- **Fix**: If step 4 fails, rename the moved-aside folder back. Document "Undoing a restore".
- **Decision**: FIXED

### F5 — Device behaviour is documented for "each device", checked only on desktop

- **Severity**: OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Blind Spots
- **Location**: Phase 2 Restore → "Afterwards"; manual check 2.3
- **Detail**: The research experiments used the library and 2.3 uses desktop Anki. No mobile client is checked, and its messages may differ.
- **Fix**: Name desktop Anki's messages as checked. Describe other clients generically (sync error, then a full-sync prompt, same choice).
- **Decision**: FIXED

### F6 — A deployment's own restore procedure will diverge from the tested script

- **Severity**: OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Architectural Fitness
- **Location**: What We're NOT Doing
- **Detail**: Skipping dot folders in the dump is compatible with the known dump wrapper. But a deployment that keeps its own copy-over restore commands, or its own restore test, will no longer do what the public tested script does.
- **Fix**: State in scope that aligning a deployment's procedure is the deployment's job, tracked outside this repo.
- **Decision**: FIXED (generic scope line; the follow-up itself belongs to the private deployment repo)
