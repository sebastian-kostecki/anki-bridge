<!-- IMPL-REVIEW-REPORT -->
# Implementation Review: Write tools and audio (plan phase 6)

- **Plan**: context/changes/m5-write-tools-audio/plan.md
- **Scope**: Phases 1-4 of 5 (phase 4 has manual row 4.3 pending; phase 5 not reviewed)
- **Reviewed phases**: 1, 2, 3, 4
- **Date**: 2026-12-11
- **Verdict**: NEEDS ATTENTION
- **Findings**: 0 critical, 4 warnings, 6 observations

## Verdicts

| Dimension | Verdict |
|-----------|---------|
| Plan Adherence | PASS |
| Scope Discipline | PASS |
| Safety & Quality | WARNING |
| Architecture | PASS |
| Pattern Consistency | PASS |
| Success Criteria | PASS |

Automated criteria rerun: `scripts/test.sh` 381 passed; `-k media` 8, `-k read` 2, `-k round_trip` 15, `-k exposed` 1, `-k "limit or dry_run"` 8, `test_stats.py` 37 passed.

## Findings

### F1 — A recording batch can undo an edit made on another device

- **Severity**: ⚠️ WARNING (the reviewer rated it critical; lowered because it needs an edit of a note of the running batch, synced while that batch runs, and review history is not touched)
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/audio.py:216, :253
- **Detail**: `record` loads every note before the first TTS request and later saves each whole note. A field fix and a new tag synced from another device during the batch are overwritten at the sync back, with no error. Reproduced with a local sync server.
- **Fix A ⭐ Recommended**: Store all audio files first without touching notes, then sync again, reload each note, check its audio text is unchanged, set only the audio file field and sync back.
  - Strength: the window shrinks from the length of the batch to well under a second.
  - Tradeoff: the session needs a second sync in the middle; more code in collection.py.
  - Confidence: HIGH — the mechanism is reproduced and Anki merges notes by modification time.
  - Blind spot: a schema change made elsewhere during the batch is not covered.
- **Fix B**: Document that notes should not be edited while recordings run.
  - Strength: no code.
  - Tradeoff: the loss stays silent.
  - Confidence: HIGH — nothing changes.
  - Blind spot: none significant.
- **Decision**: FIXED via Fix A

### F2 — A call can outlast the client's tool timeout

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/server.py:306, writes.py:324, collection.py:237
- **Detail**: One call may wait 60 s for the lock, make up to 30 sequential TTS requests and wait 120 s for media sync, while a client gives up after about 60 s. The call keeps running; a retry of `record_audio` without ids then records and pays for the next batch.
- **Fix A ⭐ Recommended**: Set `MAX_AUDIO_PER_CALL=10` on the deployment and measure at manual step 5.6.
  - Strength: configuration only.
  - Tradeoff: more calls for large batches.
  - Confidence: MED — the connector's timeout and the real TTS latency are not measured.
  - Blind spot: lock wait and media sync are still unbounded relative to the client.
- **Fix B**: One deadline per call (about 40 s) covering lock wait, TTS and media sync; return `remaining`.
  - Strength: holds whatever the batch size and latency.
  - Tradeoff: changes three modules.
  - Confidence: MED — needs care so that added notes are still reported.
  - Blind spot: duplicate checks alone can take long on a large collection (F6).
- **Decision**: ACCEPTED — Fix A: MAX_AUDIO_PER_CALL=10 is set on the deployment; measure at manual step 5.6

### F3 — A failed sync back reads as "nothing happened"

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/collection.py:247-248; context/2026-12-04-anki-bridge-plan.md (architecture, "A failed operation syncs nothing back")
- **Detail**: When the sync after a write fails, the caller gets only `sync_failed: cannot reach the sync server`, but the change is saved in the working copy and goes out with the next call. The result is lost and media is not synced; repeating `record_audio` records further notes. Reproduced.
- **Fix**: Give this case its own message (the change is saved, will sync with the next call, do not repeat it) and correct the sentence in the bridge plan.
- **Decision**: FIXED

### F4 — The change documents describe the owner's routine

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: context/changes/m5-write-tools-audio/plan.md:37, plan-brief.md:22
- **Detail**: Both lines refer to the private learning routine, including a weekday. CLAUDE.md forbids personal data and schedules in this public repo. Already on `main`.
- **Fix**: Reword to "a key phrase plus a note is a common input". Git history keeps the old text.
- **Decision**: FIXED

### F5 — Writes can drop media references with no way back

- **Severity**: 👁️ OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/audio.py:251, server.py:306, writes.py:175-224
- **Detail**: `record_audio(note_ids=...)` replaces the whole audio file field, so another recording or an image there is lost, and the tool is annotated `destructiveHint: false`. `update_note` can replace a field holding `[sound:]` or `<img>` with plain text. Reproduced.
- **Fix**: Mark `record_audio` destructive and refuse to replace anything but an `el_` reference.
- **Decision**: SKIPPED — queued in follow-ups/review-fixes.md

### F6 — Duplicate checks grow with cards times notes

- **Severity**: 👁️ OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/writes.py:129, similar.py:65
- **Detail**: Every new card re-reads every note in scope. 50 cards took 16 s at 3,000 notes and 45 s at 8,000, under the lock. Small for a collection of a few hundred notes.
- **Fix**: Build the comparison pool once per call and append accepted cards to it.
- **Decision**: SKIPPED — queued in follow-ups/review-fixes.md

### F7 — The default recording selection can stop making progress

- **Severity**: 👁️ OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/writes.py:288-291, 335
- **Detail**: Notes without audio text stay selected, so `remaining` can stay above 0 for ever. Notes that always fail (HTTP 400) stay at the head and can block the rest. Reproduced.
- **Fix**: Leave notes without text out of the default selection and put failing ones last.
- **Decision**: SKIPPED — queued in follow-ups/review-fixes.md

### F8 — Cloze text can carry raw broken markup

- **Severity**: 👁️ OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/cards.py:536-541
- **Detail**: Text such as an unclosed `<img` or `<!--` is stored unescaped and can swallow the rest of the card template. Not rendered in Anki.
- **Fix**: Always HTML-escape cloze text, as basic cards do.
- **Decision**: SKIPPED — queued in follow-ups/review-fixes.md

### F9 — No size limits around recordings of existing notes

- **Severity**: 👁️ OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/audio.py:180, :238
- **Detail**: The 500-character limit applies to new cards only, so a long audio text is sent to the paid API in full. Any non-empty file counts as a finished recording, so a truncated one is reused. Both reproduced with fakes.
- **Fix**: Fail notes over a length cap without a request; remove a file whose write failed.
- **Decision**: SKIPPED — queued in follow-ups/review-fixes.md

### F10 — Some contract behaviour has no test

- **Severity**: 👁️ OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Success Criteria
- **Location**: mcp/tests/
- **Detail**: Breaking these left all tests green: the `timeout` media outcome, the guard refusing an unreadable media database, the filtered-deck refusal, using the file name returned by `write_data`. `python -m anki_bridge.media_sync` has no test either.
- **Fix**: Add one test for each.
- **Decision**: SKIPPED — queued in follow-ups/review-fixes.md
