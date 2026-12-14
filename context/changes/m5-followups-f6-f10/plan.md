# M5 follow-ups F6 and F10 Implementation Plan

## Overview

Close the last two follow-ups of the phase 6 implementation review (`context/archive/2026-12-14-m5-write-tools-audio/follow-ups/review-fixes.md`, details in `reviews/impl-review.md` of the same folder):

- F6: `add_cards` builds its duplicate comparison pool once per call instead of once per card.
- F10: one test each for five contract behaviours that can break today with every test still green.

F6 changes runtime code but no contract: `added`, `skipped`, `similar_to` ids and scores stay identical. F10 adds tests only. Everything stays in `mcp/`, apart from the plan's status line and the ticks in the archived `review-fixes.md`.

## Current State Analysis

- `add_cards` already builds the key-phrase pool once (`_phrase_pool`, `mcp/anki_bridge/writes.py:63-69`) and appends each accepted note to it (`writes.py:142`).
- The slow part is `_duplicates` (`writes.py:72-92`): it calls `find_similar` for every card (`writes.py:84`), and `find_similar` reads every note in scope again (`mcp/anki_bridge/similar.py:65-66`) and normalizes its text again. For 50 cards against N notes that is about 50 × N note reads under the lock. The review measured 16 s at 3,000 notes and 45 s at 8,000.
- `find_similar` also checks its inputs: threshold range and the 500-character limit (`similar.py:52-61`). It ranks by `(-score, id)`, rounds scores to one decimal and keeps at most `MAX_MATCHES = 20` (`similar.py:78-88`). Notes added earlier in the same call count as matches because they are already in the collection when the next card is checked.
- Existing in-batch coverage: `test_a_card_is_compared_with_earlier_ones_of_the_call` (`mcp/tests/test_writes.py:425`) covers a repeated key phrase, a word card against a key in both orders, and a similar sentence.
- F10 gaps (none is covered by the m5-review-fixes tests):
  1. `timeout` media outcome: `_guarded_media_sync` returns `MEDIA_TIMEOUT` when `_media_sync` runs out of time (`mcp/anki_bridge/collection.py:340-352`, `:354-369`). No test.
  2. Unreadable media database: `media_guard_ok` returns False on `sqlite3.Error`/`OSError` (`collection.py:112-134`). The tests cover only a missing or empty file (`mcp/tests/test_collection_sync.py:132`).
  3. Filtered deck: `_target_deck` refuses a filtered deck under the parent (`writes.py:57-59`). `test_a_deck_that_may_not_take_cards_is_refused` (`test_writes.py:440`) has no filtered case.
  4. File name from `write_data`: `record` keeps the name returned by `_write` (`mcp/anki_bridge/audio.py:341`), which may be `name-<sha1>.ext`. No test.
  5. `python -m anki_bridge.media_sync` (`mcp/anki_bridge/media_sync.py`): no test.

## Desired End State

- One `add_cards` call reads each note in scope once, plus one read of each note it adds. The results are the same as with one card per call: the same `added`/`skipped` split, and the same `similar_to` ids, scores and order.
- The `find_similar` tool returns exactly what it returns today.
- Each of the five F10 behaviours has a test that fails when the behaviour is broken on purpose. Each break is recorded in "Deliberate-break checks" below.
- Merged after `/10x-impl-review` with CI green, deployed, F6 and F10 ticked, the change noted in the plan status and archived.

Verify with `scripts/test.sh` and the checks of phase 3.

### Key Discoveries:

- `col.add_note` puts the new note in the collection at once, so today the next card's `find_similar` sees it. The new pool must add an accepted note right after `col.add_note`. It must build that entry from `col.get_note(note.id)`, which is what today's code reads, so that any normalization Anki applies on save is matched.
- `_stored` (`audio.py:200-202`) reuses any non-empty file under the requested name. `write_data` therefore returns another name only when the file under the requested name is empty or missing. An empty file under the target name makes the library return `el_<hex>-<sha1>.mp3`.
- `_media_sync` reads `MEDIA_SYNC_TIMEOUT` from the module when it is called (`collection.py:346`), so a test can set it to 0.
- `load_settings` reads `config.yaml` from the current directory when `CONFIG_FILE` is not set (`mcp/anki_bridge/config.py:142-145`). A subprocess test must run in a clean directory. The env names it needs: `SYNC_URL`, `ANKI_SYNC_USER`, `ANKI_SYNC_PASSWORD`, `MCP_DATA_DIR`.

## What We're NOT Doing

- No change to any tool contract, docstring or the contract text of `context/2026-12-04-anki-bridge-plan.md`. "Each card is also compared with the ones added earlier in the same call" stays true.
- No second in-batch duplicate test: `test_writes.py:425` already proves it and serves as the deliberate-break target for F6.
- No wall-clock timing test in CI: timing is measured locally and written below. CI checks the number of note reads instead.
- No faster fuzzy matching (rapidfuzz `process.cdist`, indexes): the comparisons stay card × note, only the reads and the normalization move out of the loop.
- Nothing outside `mcp/`, apart from the status line of the bridge plan and the two ticks in the archived `review-fixes.md`. No config, compose or script change. The measurement script is not committed.
- No dates, windows or other details of the real deployment in any file of this repo.

## Implementation Approach

Phase 1 changes `similar.py` so that a comparison pool can be built once and extended, and makes `find_similar` a thin wrapper over it. `add_cards` then fills that pool and the key-phrase pool in one pass over the notes in scope. The equivalence test compares one batch call with the old path (one card per call), so no old code has to be kept around. Phase 2 adds tests only. Phase 3 releases, deploys and closes. Phases 1 and 2 are independent; phase 1 goes first because it is the only runtime change.

## Phase 1: One comparison pool per call (F6)

### Overview

`add_cards` reads every note in scope once per call and adds each accepted note to both pools, so duplicate checks no longer grow with cards × notes reads.

### Changes Required:

#### 1. Comparison pool

**File**: `mcp/anki_bridge/similar.py`

**Intent**: Split `find_similar` into building a pool and matching against it. Each pool entry holds what one comparison needs for a note: the id, the stripped front and back for the result, and the normalized English and native variants. A note is turned into an entry exactly as the loop body does today: cloze notes through `read_note`, other notes through `english_phrase(back)` and `native_meaning(front)`.

**Contract**:

- A pool type with `add(note)` and `matches(text, native=None, threshold=None) -> list[dict]`.
- A builder that adds every note in scope, in note-id order.
- `matches` keeps today's input checks (threshold range, 500-character limit, empty text), scoring, rounding, ordering by `(-score, id)` and the `MAX_MATCHES` cap.
- `find_similar(col, settings, text, native=None, threshold=None)` keeps its signature and result. It builds the pool and calls `matches`.
- The module stays free of MCP code.

#### 2. add_cards

**File**: `mcp/anki_bridge/writes.py`

**Intent**: Build both pools in one pass over the notes in scope, reading each note once with `col.get_note`. `_duplicates` matches against the comparison pool instead of calling `find_similar`. After `col.add_note`, read the note back once and add it to both pools.

**Contract**:

- `add_cards` keeps its signature and result.
- Reads per call: at most the notes in scope plus the cards added.
- The phrase-pool lookup and the "an exact phrase match scores 100" rule are unchanged.
- The order of the checks is unchanged: deck and cards are validated and notes built before any duplicate check.

#### 3. Tests

**File**: `mcp/tests/test_writes.py` (and `mcp/tests/test_similar.py` if a pool-level case fits there better)

**Intent**: Prove that the results did not change and that reads no longer scale with cards × notes.

**Contract**:

- **Equivalence** (`test_a_batch_gives_the_same_result_as_one_by_one`): a synthetic collection holds word, key-sentence, sentence and cloze notes, including more than 20 notes similar to one card, so the `MAX_MATCHES` cap is hit. A copy of the collection file is made after it is built. A batch of about 12 mixed cards goes to `add_cards` in one call on one copy, and one card per call on the other. The batch includes:
  - an exact phrase duplicate of a note in the collection,
  - a similar sentence,
  - a cloze duplicate,
  - a phrase repeated inside the batch,
  - a sentence repeated inside the batch,
  - a near miss below the threshold,
  - the card that matches more than 20 notes.

  Assert the same `added` count and positions, the same `skipped` cards, and the same `similar_to` ids, scores and order. Ids of notes added in the call are mapped by their position in `added`.
- **Read count** (`test_a_call_reads_each_note_once`): wrap `col.get_note` in a counter. With 200 notes in scope and 50 new cards (most of them added), one `add_cards` call reads at most 200 + 50 notes.
- **In-batch duplicates:** `test_a_card_is_compared_with_earlier_ones_of_the_call` stays as is. It is the deliberate-break target: skip adding an accepted note to the comparison pool and its "similar sentence" case must fail.

#### 4. Local timing (not committed)

**Intent**: Give the review's numbers a before/after on comparable data.

**Contract**:

- A throwaway script in a scratch directory outside the repo builds synthetic collections of 3,000 and 8,000 notes and times one `add_cards` call of 50 cards, without audio, on `main` and on this branch.
- The numbers go into "Performance Considerations" below. Only synthetic data and timings are recorded, no machine details.

### Success Criteria:

#### Automated Verification:

- Full suite passes: `scripts/test.sh`
- Writer and similarity tests pass: `scripts/test.sh tests/test_writes.py tests/test_similar.py`
- The equivalence and read-count tests pass: `scripts/test.sh tests/test_writes.py -k "one_by_one or reads_each_note"`

#### Manual Verification:

- Deliberate break: with accepted notes not added to the comparison pool, the "similar sentence" case of `test_a_card_is_compared_with_earlier_ones_of_the_call` and the equivalence test fail. Restored afterwards, recorded in "Deliberate-break checks"
- Local timings at 3,000 and 8,000 synthetic notes, before and after, written into "Performance Considerations"

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 2: Contract tests (F10)

### Overview

One test for each behaviour the review could break with the suite still green. Each is checked once by breaking the behaviour on purpose.

### Changes Required:

#### 1. Timeout media outcome

**File**: `mcp/tests/test_collection_sync.py`

**Intent**: A media sync that does not finish in time is reported as `timeout`, not raised.

**Contract**:

- On an initialised copy, set `collection.MEDIA_SYNC_TIMEOUT` to 0 and make the collection's media sync status always report "active".
- Write a file in a `session(media=True)`.
- The session ends without an exception, and `session.media == MEDIA_TIMEOUT`.
- Deliberate break: `_guarded_media_sync` returns `MEDIA_SYNCED` where it returns `MEDIA_TIMEOUT`. Do not break it by removing the deadline check: with the status forced to "active" the test would then hang instead of failing.

#### 2. Unreadable media database

**File**: `mcp/tests/test_collection_sync.py`

**Intent**: The guard refuses a media database it cannot read.

**Contract**:

- A directory whose `collection.media.db2` holds bytes that are not an SQLite database, next to a media folder.
- `media_guard_ok(directory)` is False.
- No sync server is needed.
- Deliberate break: the `except` branch of `media_guard_ok` returns True.

#### 3. Filtered deck

**File**: `mcp/tests/test_writes.py`

**Intent**: `add_cards` refuses a filtered deck below the parent deck, which otherwise passes the parent check.

**Contract**:

- A filtered deck named under `PARENT_DECK` (e.g. `Angielski::Cram`, made with `col.decks.new_filtered`).
- `add_cards` to it raises `ValidationFailed` matching "filtered", and the note count stays 0.
- Deliberate break: remove the `is_filtered` check. The note then lands in another deck and the test fails.

#### 4. File name returned by write_data

**File**: `mcp/tests/test_audio.py`

**Intent**: The audio file field gets the name the media folder actually holds, not the requested one.

**Contract**:

- An empty file under the requested `el_` name in the media folder before `record_audio`.
- The field holds `[sound:<returned name>]`, where the returned name differs from the requested one, and that file holds the recording.
- If the library does not rename in this case, wrap `col.media.write_data` so that it stores under another name and returns that name.
- Deliberate break: call `_write` in `record` without keeping its result.

#### 5. media_sync command

**File**: `mcp/tests/test_collection_sync.py`

**Intent**: `python -m anki_bridge.media_sync` runs the first media download and reports counts only.

**Contract**:

- Run as a subprocess with `sys.executable -m anki_bridge.media_sync`, in a temporary working directory with no `config.yaml`.
- Env: `SYNC_URL` (the test sync server), `ANKI_SYNC_USER`, `ANKI_SYNC_PASSWORD`, `MCP_DATA_DIR`.
- Success, using the `desktop` fixture's one media file: exit code 0; stdout says `media synced: 1 files in the media folder (0 before)`; the copy's marker file exists; the password is in neither stdout nor stderr.
- Without `ANKI_SYNC_PASSWORD`: a non-zero exit, and stderr names the missing setting.
- Deliberate break: remove the `if __name__ == "__main__"` call of `main()`.

### Success Criteria:

#### Automated Verification:

- Full suite passes: `scripts/test.sh`
- The new tests pass: `scripts/test.sh tests/test_collection_sync.py tests/test_writes.py tests/test_audio.py`

#### Manual Verification:

- Each of the five deliberate breaks makes its test fail and is restored; results recorded in "Deliberate-break checks", and `git diff` of `mcp/anki_bridge/` is empty for this phase

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 3: Release and close

### Overview

Review, merge, deploy F6, confirm a normal batch on the phone, then close the follow-ups and archive the change.

### Changes Required:

#### 1. Pull request and review

**Intent**: One branch `m5-followups-f6-f10` and one PR. `/10x-impl-review` runs before the merge, and its findings are handled in the same branch.

**Contract**:

- Synthetic data only.
- The PR description lists F6 (no contract change, the read count, the local timings) and the five F10 tests.

#### 2. Deployment (manual)

**Intent**: Put the merge on the server in the window set by the private deployment plan. F10 alone would need no deploy; F6 does.

**Contract**:

- `scripts/deploy.sh <full merge SHA>`. Rollback is the previous SHA.
- No config or volume change.

#### 3. Docs after deploy

**File**: `context/archive/2026-12-14-m5-write-tools-audio/follow-ups/review-fixes.md`, `context/2026-12-04-anki-bridge-plan.md`

**Intent**: Tick F6 and F10, naming this change, and add the change to the plan's status line. Then archive the change with `/10x-archive`.

**Contract**:

- Only the two checkboxes and the status line change.
- The status line names the PR and the archive folder, with no deployment date or window, e.g. "phase 6 review follow-ups F6 and F10 done (PR #N, merged and deployed, `context/archive/<folder>/`)".

### Success Criteria:

#### Automated Verification:

- CI is green on the PR (tests, secret scan, smoke test)

#### Manual Verification:

- `/10x-impl-review` has no open critical finding and the PR is merged
- Deployed with `scripts/deploy.sh <full merge SHA>` in the private plan's window; `/health` answers 200
- A normal `add_cards` batch from the phone behaves as before: expected cards added, a known duplicate skipped, audio recorded
- F6 and F10 ticked in the archived `review-fixes.md`, the change noted in the plan status without deployment dates, and the change archived

**Implementation Note**: The deploy and the phone check happen on the real server. Nothing from them (ids, counts, times, dates) goes into this repo.

---

## Testing Strategy

### Unit Tests:

- Comparison pool: same matches as today for cloze and basic notes, the `MAX_MATCHES` cap, and the input checks kept.
- `media_guard_ok` on a database it cannot read.
- `add_cards` to a filtered deck below the parent.
- `record` with an empty file under the requested name.

### Integration Tests:

- One batch call vs one card per call on copies of the same synthetic collection.
- Note reads per `add_cards` call bounded by notes in scope plus added cards.
- Media sync timing out in a real session against the local sync server.
- `python -m anki_bridge.media_sync` against the local sync server, success and missing setting.

### Manual Testing Steps:

1. After deploy, add a short batch of cards from the phone, including one known duplicate. Check that the result lists the duplicate in `skipped` and the rest in `added`, and that the new cards play audio after the next sync.

## Performance Considerations

The comparisons stay card × note, but each is two small fuzzy matches on strings normalized in advance. The reads drop from about cards × notes to notes + cards. The pool holds a few short strings per note, which is small at a few thousand notes.

Local timings, one `add_cards` call of 50 cards without audio, synthetic collections (filled in during phase 1):

| Notes in scope | Before | After |
|----------------|--------|-------|
| 3,000 | 16.24 s | 2.19 s |
| 8,000 | 42.52 s | 5.61 s |

Medians of three runs. The first version of the pool made the `find_similar` tool slower (0.27 s to 0.44 s at 3,000 notes, 0.70 s to 1.15 s at 8,000) because it stripped HTML for every note in scope. After the review (F1) a pool entry keeps the raw front and back, and HTML is stripped only for the matches returned. `find_similar` is then as fast as on `main`: 0.33 s on `main` and 0.32 s after the fix at 3,000 notes, 0.88 s for both at 8,000 (medians of seven runs, synthetic collections).

## Deliberate-break checks

Filled in during phases 1 and 2. Each break is reverted right after the run.

| Behaviour | Break | Failing test | Result |
|-----------|-------|--------------|--------|
| In-batch duplicates (F6) | accepted note not added to the comparison pool | `test_a_card_is_compared_with_earlier_ones_of_the_call`, equivalence test | Red: the "similar sentence" case and the equivalence test; restored |
| `timeout` media outcome | `MEDIA_SYNCED` returned instead of `MEDIA_TIMEOUT` | timeout test | Red: the timeout test; restored |
| Unreadable media database | `media_guard_ok` returns True on a read error | unreadable database test | Red: the unreadable database test; restored |
| Filtered-deck refusal | `is_filtered` check removed | filtered deck test | Red: the filtered deck test; restored |
| Name from `write_data` | `_write` result not kept | returned name test | Red: the returned name test; restored |
| `media_sync` command | `main()` not called under `__main__` | media_sync command test | Red: both command tests (success and missing setting); restored |

## Migration Notes

None. No config, schema or volume change, and callers see the same results.

## References

- Follow-ups: `context/archive/2026-12-14-m5-write-tools-audio/follow-ups/review-fixes.md`
- Findings F6, F10: `context/archive/2026-12-14-m5-write-tools-audio/reviews/impl-review.md`
- Previous fixes (F5, F7, F8, F9) and their tests: `context/archive/2026-12-14-m5-review-fixes/plan.md`
- Code: `mcp/anki_bridge/similar.py:44-88`, `mcp/anki_bridge/writes.py:49-153`, `mcp/anki_bridge/collection.py:112-134`, `:340-369`, `mcp/anki_bridge/audio.py:200-224`, `:336-357`, `mcp/anki_bridge/media_sync.py`, `mcp/anki_bridge/config.py:136-165`
- Tests: `mcp/tests/test_writes.py:425`, `:440`, `mcp/tests/test_collection_sync.py:132`, `:222`, `mcp/tests/test_audio.py:609`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: One comparison pool per call (F6)

#### Automated

- [x] 1.1 Full suite passes: `scripts/test.sh` — e7727f5
- [x] 1.2 Writer and similarity tests pass: `scripts/test.sh tests/test_writes.py tests/test_similar.py` — e7727f5
- [x] 1.3 The equivalence and read-count tests pass: `scripts/test.sh tests/test_writes.py -k "one_by_one or reads_each_note"` — e7727f5

#### Manual

- [x] 1.4 Deliberate break: with accepted notes not added to the comparison pool, the "similar sentence" case of `test_a_card_is_compared_with_earlier_ones_of_the_call` and the equivalence test fail. Restored afterwards, recorded in "Deliberate-break checks"
- [x] 1.5 Local timings at 3,000 and 8,000 synthetic notes, before and after, written into "Performance Considerations"

### Phase 2: Contract tests (F10)

#### Automated

- [x] 2.1 Full suite passes: `scripts/test.sh` — e9d0a7d
- [x] 2.2 The new tests pass: `scripts/test.sh tests/test_collection_sync.py tests/test_writes.py tests/test_audio.py` — e9d0a7d

#### Manual

- [x] 2.3 Each of the five deliberate breaks makes its test fail and is restored; results recorded in "Deliberate-break checks", and `git diff` of `mcp/anki_bridge/` is empty for this phase

### Phase 3: Release and close

#### Automated

- [x] 3.1 CI is green on the PR (tests, secret scan, smoke test)

#### Manual

- [ ] 3.2 `/10x-impl-review` has no open critical finding and the PR is merged
- [ ] 3.3 Deployed with `scripts/deploy.sh <full merge SHA>` in the private plan's window; `/health` answers 200
- [ ] 3.4 A normal `add_cards` batch from the phone behaves as before: expected cards added, a known duplicate skipped, audio recorded
- [ ] 3.5 F6 and F10 ticked in the archived `review-fixes.md`, the change noted in the plan status without deployment dates, and the change archived
