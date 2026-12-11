<!-- PLAN-REVIEW-REPORT -->
# Plan Review: Write tools and audio (plan phase 6)

- **Plan**: context/changes/m5-write-tools-audio/plan.md
- **Mode**: Deep (codebase checks done inline; research had already tested the pylib behaviour empirically)
- **Date**: 2026-12-11
- **Verdict**: REVISE → SOUND after fixes
- **Findings**: 0 critical, 4 warnings, 3 observations

## Verdicts

| Dimension | Verdict |
|-----------|---------|
| End-State Alignment | PASS |
| Lean Execution | PASS |
| Architectural Fitness | PASS |
| Blind Spots | WARNING |
| Plan Completeness | WARNING |

## Grounding
11/11 existing paths ✓ (4 new files absent as expected), 10/10 symbols ✓, Progress↔Phase ✓, brief↔plan ✓

## Findings

### F1 — update_note leaves en and audio stale

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Blind Spots
- **Location**: Phase 2 §3 (update_note)
- **Detail**: `audio_outdated` was true only when the audio text field changed. For cloze notes `read_note` takes `en` from the audio text field, so fixing the cloze text without `audio` leaves `en` (used by `find_similar`, `week_stats`, the duplicate pool) at the old sentence and passes the non-empty check. For basic notes a corrected `back` leaves the audio text and recording on the old phrase with `audio_outdated: false`.
- **Fix A ⭐ Recommended**: `audio_outdated` also when front/back change without `audio`; docstring tells Claude to pass `audio` when changing the English.
  - Strength: No new formatting logic; raw values stay raw.
  - Tradeoff: Relies on Claude following the docstring.
  - Confidence: HIGH — matches the rule that update_note does not format.
  - Blind spot: None significant.
- **Fix B**: Re-derive the audio text from the new fields when the old one was the default.
  - Strength: Correct without Claude's help.
  - Tradeoff: Needs `example` parsed from raw HTML; a second formatting path.
  - Confidence: MED — "default" is fuzzy for hand-made notes.
  - Blind spot: Notes from the earlier tool may not follow the rule.
- **Decision**: FIXED (Fix A)

### F2 — First media download shares the server's memory

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Blind Spots
- **Location**: Phase 1 §2–3, Phase 5 §2
- **Detail**: `docker compose exec` ran the one-off download as a second anki process inside the `anki-mcp` container, sharing its memory limit with the server, with the first measurement only in production. An out-of-memory kill could take the server down mid-download.
- **Fix**: Run it with `docker compose run --rm --no-deps anki-mcp ...` (own container and limit, same volume; flock works across containers on one host) and rehearse locally at real media size in phase 1 (copy kept on the machine, never committed).
  - Strength: The server stays up; the memory problem shows locally first.
  - Tradeoff: One more manual step.
  - Confidence: MED — flock across containers on one volume not tried here.
  - Blind spot: Real media size unknown to the reviewer.
- **Decision**: FIXED

### F3 — Unbounded waits under the lock

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Blind Spots
- **Location**: Critical Implementation Details; Phase 1 §1
- **Detail**: Polling `media_sync_status()` and acquiring the thread lock + flock had no limit: a hung media sync blocks every tool, and calls queued behind the one-off download run after the connector gave up.
- **Fix**: `MEDIA_SYNC_TIMEOUT` deadline (close aborts, outcome `timeout`, files stay dirty) and `LOCK_TIMEOUT` for tool calls with a new `busy` error before anything runs.
- **Decision**: FIXED

### F4 — Uninitialised media is invisible after a volume wipe

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Blind Spots
- **Location**: Phase 1 §1, Phase 3 §3, Migration Notes
- **Detail**: After the volume is deleted (as `_FULL_SYNC_MESSAGE` advises), the marker is gone and `add_cards` reported only `media_synced: false`, so audio never reaches devices without a visible reason. A marker without `collection.media.db2` would pass the guard and trigger a full media download inside a tool call. The phase-2 deferral "unsynced media in the full-sync guard" was not closed in the plan.
- **Fix**: `add_cards` returns the media outcome string; the full-sync message and operations doc mention the media command; the marker counts only with the db2; the plan states why the full-sync guard needs no media check.
- **Decision**: FIXED

### F5 — record_audio `query` semantics undefined

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Completeness
- **Location**: Phase 3 §3
- **Detail**: How `query` combines with the parent-deck scope, note types and the empty audio field, and what `note_ids` + `query` means, was not specified.
- **Fix**: `query` ANDed with the default selection; `note_ids` with `query` is `validation_error`; only `note_ids` re-record filled notes.
- **Decision**: FIXED

### F6 — "Reads never fail" is broader than the mechanism

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Blind Spots
- **Location**: Desired End State; Phase 1 §1
- **Detail**: The skip depends on `mod = ls`; `today_status` calls `col.sched.deck_due_tree` (`stats.py:168`), which likely unburies cards on day rollover (a write), so such a read still syncs back and can fail. Not verified (compiled backend).
- **Fix**: Reworded the end state to "a read that changed nothing does not sync back" (plan and brief).
- **Decision**: FIXED

### F7 — Test seams and touched tests not named

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Completeness
- **Location**: Phase 1 §4, Phase 3 §2/§4
- **Detail**: The real TTS client hardcoded the API URL but is tested against a local stub; `test_collection_sync.py:88` asserts the exact `sync_now()` dict, which changes with `media`.
- **Fix**: Client constructor takes a base URL (code parameter, not a setting); phase 1 tests list the `sync_now` dict update.
- **Decision**: FIXED
