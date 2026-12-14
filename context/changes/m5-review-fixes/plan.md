# M5 review fixes (F5, F7, F8, F9) Implementation Plan

## Overview

Close four follow-ups of the phase 6 implementation review (`context/archive/2026-12-14-m5-write-tools-audio/follow-ups/review-fixes.md`, details in `reviews/impl-review.md` of the same folder):

- F5: writes must not drop media references.
- F7: the default recording selection must be able to finish.
- F8: cloze text must not carry raw markup.
- F9: recordings get a length cap, and a half-written file is never reused.

All changes stay in `mcp/` and in the contract text of `context/2026-12-04-anki-bridge-plan.md`.

## Current State Analysis

- `record_audio` is annotated `_ONLINE_WRITE`, so its `destructiveHint` is false (`mcp/anki_bridge/server.py:39`, `:315`). `test_server.py:225` asserts that only `update_note` is destructive.
- `audio.record` replaces the whole audio file field whatever it holds. It checks only that the field exists before paying (`audio.py:266`) and overwrites the field in `_attach` (`audio.py:218`). The default selection takes only notes with an empty field (`writes.py:287-293`), so the overwrite matters only for `note_ids`.
- `update_note` replaces raw field content (`writes.py:203-212`), so a value without the field's `[sound:]` or `<img>` drops that reference. The tool is annotated destructive, and its docstring asks the caller to keep the markup.
- `_unrecorded` keeps notes without audio text in the default selection and only sorts them last (`writes.py:294`). `remaining` therefore never reaches 0 while such a note exists. A note ElevenLabs always rejects (HTTP 400) stays at the head of the oldest-first order and uses up a place of every call.
- `_cloze_card` keeps cloze text unescaped unless the HTML reader would change it (`cards.py:539-541`). Text such as an unclosed `<img` or `<!--` passes through raw.
- `MAX_TEXT = 500` (`cards.py:26`) limits each `add_cards` input text, not the recorded text:
  - a word card's audio text is `en` + `. ` + `example` (`cards.py:487`), up to about 1,002 characters;
  - an existing note's audio text has no limit at all (`audio.py:270-273`).
- `_stored` treats any non-empty file as a finished recording (`audio.py:178-180`). `col.media.write_data` (Anki's `add_media_file`) writes in place, so a failed write can leave a truncated file under the target name, and the next call reuses it.
- The bridge keeps no state between calls, and each call runs under the working copy lock (`collection.py`).

## Desired End State

- `record_audio` is annotated destructive. It never replaces anything in the audio file field except `[sound:el_…]` references made by this tool or earlier tools with the same names. Any other content fails that note without a request.
- `update_note` refuses (with `validation_error`, nothing saved) a value that leaves out a media reference its field had.
- The default `record_audio` selection holds only notes that have audio text. `skipped` can only be non-empty for `note_ids`, and `remaining` reaches 0 once every selected note is recorded. Notes known to fail go after the others: over-length notes, and notes whose input ElevenLabs rejected earlier in this process.
- Every recorded text is at most 500 characters. A longer one fails its note without a request and does not count in `dry_run` `characters`. `add_cards` refuses a card whose audio text would be longer, so every card it writes can be recorded.
- When storing a recording fails, the file the write left behind is removed, so the next call records the text again.
- Cloze text written by `add_cards` is always HTML-escaped and reads back to the same `en`, `pl` and `wrong`.
- `server.py` docstrings and the bridge plan's tool table describe exactly this.

Verify with `scripts/test.sh` and the manual checks of phase 4.

### Key Discoveries:

- `col.media.files_in_str(note.mid, text)` lists the media references of a field the way Anki's Check Media does: `[sound:]` and `src` of `img`/`audio`/`source`/`object` (`anki/media.py:136-150`). Use it for the `update_note` comparison instead of a new regex.
- `write_data` can return `name-<sha1>.ext` when the target name holds different content (`anki/media.py:97`). A recording reference is therefore `[sound:el_<hex>.mp3]` or `[sound:el_<hex>-<hex>.mp3]`, and the F5 check must accept both forms.
- Every tool body runs inside `working_copy.session()`, under the lock. A process-local set touched only inside the operation needs no lock of its own.
- Forgetting the in-memory set on restart costs one more failed request per such note, and it then goes last again; nothing is recorded or attached for a rejected request.

## What We're NOT Doing

- F6 (duplicate pool per call) and F10 (the missing contract tests), except tests these fixes need.
- No tag or other persistent mark for failed notes: the "failed last" order is in memory only and is forgotten on restart or deploy.
- No change to `characters` beyond leaving out texts that would not be sent.
- No protection against a process killed in the middle of a write: only a write that raises is cleaned up.
- Nothing outside `mcp/` and the plan docs. No change to config, compose files, the media guard or the sync order (F1).
- No new `update_note` rule beyond the media references. Removing media on purpose stays a desktop action.

## Implementation Approach

Phase 1 changes `audio.py` and `add_cards`, where the money is spent: hint, content check, cap and cleanup. Phase 2 builds the selection order on the cap from phase 1, because over-length notes are one of the "known to fail" groups. Phase 3 is independent writer hardening. Phase 4 releases. Each phase updates the plan's contract text for the behaviour it changes, so docs and code never disagree at a commit.

## Phase 1: Recording safety and limits (F5 record_audio, F9)

### Overview

`record_audio` admits that it overwrites and refuses to overwrite anything it did not make. Recorded texts get the 500 cap, and a failed write cleans up after itself.

### Changes Required:

#### 1. Tool annotation

**File**: `mcp/anki_bridge/server.py`

**Intent**: Mark `record_audio` destructive, because with `note_ids` it replaces a filled field. `add_cards` only fills new notes and stays non-destructive.

**Contract**: `record_audio` annotations are `readOnlyHint: false, destructiveHint: true, openWorldHint: true`. The docstring says that a field holding anything but a recording made by this tool is left alone and the note is in `failed`, and that texts over 500 characters fail without a request.

#### 2. Audio module

**File**: `mcp/anki_bridge/audio.py`

**Intent**: Before any request, fail a note in either of two cases:

- its audio file field holds anything but whitespace and `[sound:el_…mp3]` references;
- its audio text is longer than the cap.

`_attach` repeats the field check, because the field may have changed on another device during the recording. If a stored write raises, the file it may have left under the target name is removed when that name held no file before.

**Contract**:

- A module constant for the cap, equal to `cards.MAX_TEXT`. Its length is measured on `audio_text(note)`, the plain text that is sent.
- Failure reasons are safe to show and say what to do, e.g. "the audio file field holds something other than a recording made here; clear it in Anki first" and "the audio text is longer than 500 characters; shorten it".
- `characters()` leaves out notes that would fail either check.
- Removing the leftover file must not raise, and its failure is only logged. The note's reason stays "cannot store the audio file".
- The recording-reference pattern accepts the `-<sha1>` suffix that `write_data` may add.

#### 3. add_cards cap

**File**: `mcp/anki_bridge/cards.py`

**Intent**: Refuse a basic card whose audio text (the given `audio`, or for a word card `en`, a full stop and `example`) is longer than 500 characters, so `add_cards` never writes a note that cannot be recorded.

**Contract**: `ValidationFailed` from `build_card`, reported as `cards[i]: …` like the other card errors. The message names `example` and `audio` as the ways out. Cloze cards cannot exceed the cap (`cloze` is at most 500) and need no change.

#### 4. Bridge plan

**File**: `context/2026-12-04-anki-bridge-plan.md`

**Intent**: Keep the written contracts in line with the code.

**Contract**:

- "Audio and media": one recording is at most 500 characters of plain text; a longer one fails without a request.
- The same section: only `[sound:el_…]` content of the audio file field is ever replaced.
- `record_audio` row: it is now destructive in its hints.
- "`add_cards` input": the audio text, given or derived, takes at most 500 characters.

#### 5. Tests

**File**: `mcp/tests/test_audio.py`, `mcp/tests/test_writes.py` (or `test_cards.py`), `mcp/tests/test_server.py`

**Intent**: Cover each new rule with synthetic notes and the existing `FakeTTS`.

**Contract**:

- `record_audio(note_ids=…)` on a field holding `<img src="x.png">`, a foreign `[sound:other.mp3]` or text fails that note with no TTS call and leaves the field unchanged.
- A field holding `[sound:el_…]` or `[sound:el_…-<sha1>.mp3]` is re-recorded.
- A field changed to foreign content during the recording (simulated in the `sync` callback, as the existing F1 tests do) fails at attach.
- A 501-character audio text fails without a TTS call; a 500-character one is recorded; `dry_run` `characters` leaves the long one out.
- `add_cards` refuses a word card whose `en` + `example` exceed 500, and nothing is added; the same card with a short `audio` is accepted.
- A `write_data` that writes part of the file and raises leaves no file under the name, and the next call calls TTS again for that text.
- `test_server.py`: `destructive_hint` is true for `update_note` and `record_audio` only.

### Success Criteria:

#### Automated Verification:

- Full suite passes: `scripts/test.sh`
- Audio, writer and server tests pass: `scripts/test.sh tests/test_audio.py tests/test_writes.py tests/test_server.py`

#### Manual Verification:

- The diff to `context/2026-12-04-anki-bridge-plan.md` states the 500 cap and the `el_`-only replacement in "Audio and media" and in the `record_audio` and `add_cards` rows, with no deployment details

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 2: Default selection (F7)

### Overview

The default selection holds only notes that can be recorded, and notes known to fail go after the others, so `remaining` reaches 0 and a failing note never blocks the rest.

### Changes Required:

#### 1. Selection

**File**: `mcp/anki_bridge/writes.py`

**Intent**: `_unrecorded` drops notes without audio text instead of sorting them last. It orders the rest as two groups, each oldest first: first notes that can be recorded, then notes known to fail. A note is known to fail when its audio text is over the cap or its id is in the rejected set. The rejected set is passed in by the caller.

**Contract**:

- `record_audio(…, rejected: MutableSet[int] | None = None)` and `add_cards(…, rejected=None)`; `None` keeps today's behaviour minus the no-text notes.
- `remaining` counts the selected notes beyond the limit; with `dry_run`, every selected note.
- `skipped` is non-empty only for `note_ids`.
- Explicit `note_ids` keep their given order.

#### 2. Rejected set

**File**: `mcp/anki_bridge/audio.py`

**Intent**: `record` keeps the rejected set up to date:

- it adds a note whose own request ElevenLabs rejected for its input (HTTP 400 or 422, or an empty answer);
- it removes a note it recorded.

Batch stops (401, 402, 404, unreachable) and changes during the recording are not about the note and leave the set as it is.

**Contract**: `record(…, rejected: MutableSet[int] | None = None)`; the returned dict is unchanged. Over-length notes need not be in the set, because the selection sees their length.

#### 3. Server

**File**: `mcp/anki_bridge/server.py`

**Intent**: `create_server` owns one set for the life of the process and passes it to `add_cards` and `record_audio`. Both run under the working copy lock, so the set needs no lock.

**Contract**: The `record_audio` docstring says:

- notes without audio text are not selected by default;
- skipped happens only with `note_ids`;
- remaining counts the selected notes beyond this call, so it reaches 0 when everything that can be recorded is;
- notes that failed before are taken last.

#### 4. Bridge plan

**File**: `context/2026-12-04-anki-bridge-plan.md`

**Intent**: The `record_audio` row's default selection and `remaining`/`skipped` match the docstring.

**Contract**: The row reads:

- the default selection is notes of the two note types under `PARENT_DECK` with an empty audio file field and an audio text;
- over-length notes and notes whose input was rejected since the server started go last;
- `skipped` only with `note_ids`.

"Audio and media" mentions that the order is not kept across restarts.

#### 5. Tests

**File**: `mcp/tests/test_audio.py`

**Intent**: Pin the new selection and adapt the two tests that encode the old one.

**Contract**:

- `test_a_note_without_audio_text_is_skipped` keeps the skip through `note_ids`. With the default selection, the same notes are not selected and `remaining` is 0.
- `test_notes_without_text_do_not_use_up_the_limit` expects `remaining` 0.
- New: an over-length note sits behind recordable ones in the default order.
- New: a note rejected with HTTP 400 in one call is taken after the others in the next call with a limit of 1, and leaves the set once recorded through `note_ids`.
- New: a 401 stop does not mark the remaining notes as rejected.
- New: repeated default calls with a limit end at `remaining` 0 when notes without text exist.

### Success Criteria:

#### Automated Verification:

- Full suite passes: `scripts/test.sh`
- Audio tests pass: `scripts/test.sh tests/test_audio.py`

#### Manual Verification:

- The `record_audio` docstring and the bridge plan's `record_audio` row say the same about default selection, `skipped` and `remaining`

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 3: Writer guards (F8, F5 update_note)

### Overview

Cloze text is always escaped, and `update_note` cannot drop a media reference.

### Changes Required:

#### 1. Cloze escaping

**File**: `mcp/anki_bridge/cards.py`

**Intent**: Always write the cloze field as `_html(cloze)`, as the basic card fields are written, and remove the condition at `cards.py:539-541`.

**Contract**:

- `{{c1::…}}` and `::hint` markers contain none of `& < >` and survive escaping.
- `_checked` still compares `en`/`pl` (from the audio and hint fields) and passes.
- The cloze text decoded by the reader equals the given sentence, so `cloze_gaps` and duplicate checks see the same text as before.

#### 2. update_note media guard

**File**: `mcp/anki_bridge/writes.py`

**Intent**: Before saving, refuse a changed field whose new value lacks a media reference the old value had.

**Contract**:

- The comparison uses `col.media.files_in_str(note.mid, value)` on the old and new value.
- Each changed field (front, back, audio text) is checked, and a reference counts by file name.
- Error: `ValidationFailed("<key> would lose <file>: keep the reference, or remove it in Anki")`. Nothing is saved, and the other fields of the same call are not saved either.
- The `update_note` docstring adds one sentence on the refusal.
- The bridge plan's `update_note` row gains "a value must keep every media reference its field had".

#### 3. Tests

**File**: `mcp/tests/test_writes.py`, `mcp/tests/test_cards.py`

**Intent**: Prove both guards with synthetic notes.

**Contract**:

- Cloze inputs with `&`, `<`, an unclosed `<img` and `<!--` are stored escaped and read back to the same `en` and `pl` through `read_note`.
- A plain cloze still has the same gaps (`cloze_gaps`).
- `update_note` refuses dropping `[sound:a.mp3]` from back and `<img src="b.png">` from front, and the note is unchanged afterwards.
- `update_note` accepts a value that keeps the reference and changes the text around it.
- Adding a new reference is allowed.

### Success Criteria:

#### Automated Verification:

- Full suite passes: `scripts/test.sh`
- Card and writer tests pass: `scripts/test.sh tests/test_cards.py tests/test_writes.py`

#### Manual Verification:

- The bridge plan's `update_note` row and the tool docstring both state the media-reference rule

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 4: Release and checks

### Overview

Review, merge, deploy and confirm the F7 outcome on the real collection, then close the follow-ups.

### Changes Required:

#### 1. Pull request and review

**Intent**: One branch `m5-review-fixes`, one PR. `/10x-impl-review` runs before the merge, and its findings are handled in the same branch.

**Contract**: The PR uses synthetic data only. Its description lists F5, F7, F8 and F9 with the behaviour changes callers see: `record_audio` is destructive, `skipped` only for `note_ids`, the 500 cap in `add_cards`, and the `update_note` refusal.

#### 2. Deployment (manual)

**Intent**: Put the merge on the server in the window set by the private deployment plan.

**Contract**: `scripts/deploy.sh <full merge SHA>`. Rollback is the previous SHA. No config or volume change is needed.

#### 3. Docs after deploy

**File**: `context/archive/2026-12-14-m5-write-tools-audio/follow-ups/review-fixes.md`, `context/2026-12-04-anki-bridge-plan.md`

**Intent**: Tick F5, F7, F8 and F9 in the archived follow-ups, naming this change, and add the change to the plan's status line.

**Contract**: Only the four checkboxes and the status line change. F6 and F10 stay open.

### Success Criteria:

#### Automated Verification:

- CI is green on the PR (tests, secret scan, smoke test)

#### Manual Verification:

- `/10x-impl-review` has no open critical finding and the PR is merged
- Deployed with `scripts/deploy.sh <full SHA>` in the private plan's window; `/health` answers 200
- A `record_audio` `dry_run` on the default selection reports `remaining` equal to the notes that still need audio (no notes without audio text counted), so it can reach 0
- F5, F7, F8 and F9 ticked in the archived `review-fixes.md` and the change noted in the plan status

**Implementation Note**: The deploy and the dry run happen on the real server; nothing from them (ids, counts, times) goes into this repo.

---

## Testing Strategy

### Unit Tests:

- Audio module:
  - the `el_` reference check with and without the `-<sha1>` suffix;
  - the cap at 500 and 501;
  - `characters` without refused notes;
  - leftover file removal after a failing `write_data`;
  - the rejected set: added on 400/422 and empty audio, kept on 401/402/404/unreachable, removed on success.
- Selection: no-text notes not selected; known-to-fail notes last, oldest first in each group; `note_ids` order kept.
- Writer: cloze escaping round trip; `update_note` media guard keyed by file name.

### Integration Tests:

- Server tool listing: destructive hints (`update_note`, `record_audio`).
- Repeated default `record_audio` calls with a small limit end at `remaining` 0.

### Manual Testing Steps:

1. After deploy, `record_audio` with `dry_run` and no arguments; compare `remaining` with the notes that still lack a recording and have audio text.
2. Optionally, `record_audio` without `dry_run` while `remaining` is small, to see `remaining` reach 0.

## Performance Considerations

`_unrecorded` already reads every note in scope. Computing the audio text for the new filter and sort adds one HTML-to-text pass per selected note, which is small for a collection of a few thousand notes.

## Migration Notes

None. No config, schema or volume change. Callers that relied on `skipped` listing notes without text in the default selection see an empty `skipped` and a lower `remaining`.

## References

- Follow-ups: `context/archive/2026-12-14-m5-write-tools-audio/follow-ups/review-fixes.md`
- Findings F5, F7, F8, F9: `context/archive/2026-12-14-m5-write-tools-audio/reviews/impl-review.md`
- Previous plan (recording order, F1): `context/archive/2026-12-14-m5-write-tools-audio/plan.md`
- Code: `mcp/anki_bridge/audio.py:178-297`, `mcp/anki_bridge/writes.py:178-227`, `:271-340`, `mcp/anki_bridge/cards.py:529-562`, `mcp/anki_bridge/server.py:30-39`, `:315-354`
- Anki media helpers: `anki/media.py:97` (`write_data`), `:136` (`files_in_str`)

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: Recording safety and limits (F5 record_audio, F9)

#### Automated

- [x] 1.1 Full suite passes: `scripts/test.sh` — 968ca3e
- [x] 1.2 Audio, writer and server tests pass: `scripts/test.sh tests/test_audio.py tests/test_writes.py tests/test_server.py` — 968ca3e

#### Manual

- [x] 1.3 The diff to `context/2026-12-04-anki-bridge-plan.md` states the 500 cap and the `el_`-only replacement in "Audio and media" and in the `record_audio` and `add_cards` rows, with no deployment details — 968ca3e

### Phase 2: Default selection (F7)

#### Automated

- [x] 2.1 Full suite passes: `scripts/test.sh` — 5840c0e
- [x] 2.2 Audio tests pass: `scripts/test.sh tests/test_audio.py` — 5840c0e

#### Manual

- [x] 2.3 The `record_audio` docstring and the bridge plan's `record_audio` row say the same about default selection, `skipped` and `remaining` — 5840c0e

### Phase 3: Writer guards (F8, F5 update_note)

#### Automated

- [x] 3.1 Full suite passes: `scripts/test.sh` — 12f3288
- [x] 3.2 Card and writer tests pass: `scripts/test.sh tests/test_cards.py tests/test_writes.py` — 12f3288

#### Manual

- [x] 3.3 The bridge plan's `update_note` row and the tool docstring both state the media-reference rule — 12f3288

### Phase 4: Release and checks

#### Automated

- [x] 4.1 CI is green on the PR (tests, secret scan, smoke test)

#### Manual

- [x] 4.2 `/10x-impl-review` has no open critical finding and the PR is merged
- [x] 4.3 Deployed with `scripts/deploy.sh <full SHA>` in the private plan's window; `/health` answers 200
- [x] 4.4 A `record_audio` `dry_run` on the default selection reports `remaining` equal to the notes that still need audio (no notes without audio text counted), so it can reach 0
- [x] 4.5 F5, F7, F8 and F9 ticked in the archived `review-fixes.md` and the change noted in the plan status
