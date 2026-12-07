# Finish phase 2 (read-only MCP server) Implementation Plan

## Overview

Close the gap between `mcp/` and phase 2 of `context/2026-12-04-anki-bridge-plan.md` ("the design plan"), then verify the phase against a local stack and a local copy of a real collection. After this change the read tools match their contracts and the working copy recovers by itself from schema changes made on the desktop.

## Current State Analysis

The skeleton exists: server, `/health`, GitHub OAuth allowlist, sync wrapper and six tools; 84 tests pass with the pinned `anki`. The gaps are listed per tool and config key in `research.md`.

- Reading cards is spread over `phrases.py:86` and `stats.py:49`; there is no key phrase, cloze or `wrong` reading.
- `daily_phrases` has two groups, ignores the note type and returns Polish text in `why`.
- `week_stats` lacks ratings, minutes and the young/mature split, and uses another `hard` rule.
- `today_status` does not exist; `search_notes` returns a bare list.
- The working copy is downloaded again only when it has never held anything (`collection.py:39`, `:115`).

## Desired End State

- The seven phase 2 tools return the shapes in the design plan, without the fields that come in phase 6.
- Cloze notes are read from their own fields everywhere and are never `daily_phrases` candidates.
- `daily_phrases` gives each group its own places (by default 4 passive, 2 fresh, at most 2 failed), so phrases known from cards reach the list instead of phrases still being relearned.
- After a schema change on the desktop the next call downloads the collection and goes on, unless the working copy holds unsynced changes or the server's collection is empty.
- Verified by `scripts/test.sh`, a request without a token getting 401, MCP Inspector and Claude Code against the local stack, and `preview.py` on a local copy of a real collection.

### Key Discoveries:

- `find_similar` calls the sentence reader (`similar.py:63`). The key-phrase reading must be a separate function, or duplicate detection silently stops comparing sentences.
- After a desktop schema change the library asks for `FULL_SYNC`, not `FULL_DOWNLOAD`, so relaxing `_is_pristine` alone is not enough (`collection.py:115`).
- `select mod = ls from col` tells whether the copy holds nothing unsynced. Counting `usn = -1` rows does not.
- With the server's collection emptied, the library asks a clean copy for `FULL_UPLOAD`.
- On a new day `col.sched.deck_due_tree` unburies cards. The change stays in the local copy: `col.mod` does not move and the sync server keeps the old state.
- A missing parent deck is an error, not an empty result (`phrases.py:72`); the note type follows the same rule.
- Found during the phase 5 checks, on a local copy of a real collection: failed items crowded the others out of the list, no fresh item got in, a whole sentence was among them, and one phrase appeared twice, with and without a leading "be". This led to phase 5 below; the old phase 5 is now phase 6.
- `normalize_phrase` (`cards.py:195`) serves `exclude`, duplicate dropping and, from phase 6 of the design plan, the `add_cards` duplicate check, so the leading "be" applies to all three.

## What We're NOT Doing

- Phase 6 fields: `week_stats` `minutes_per_day`, `mature`, `by_deck`, `by_note_type`; `today_status` `forecast`, `studied` and its `days` input.
- Write tools, audio, and the config keys only they need (`FRONT_PROMPT`, `WRONG_LABEL`, `MAX_AUDIO_PER_CALL`).
- Accepting several note types in `NOTE_TYPE`, or any non-cloze type, in `daily_phrases`.
- Downloading when the library asks for `FULL_UPLOAD`.
- Changing what `search_notes` shows as `front` / `back` for cloze notes (the first two fields).
- Tracking unsynced media files in the full-sync guard (nothing writes media before phase 6).
- Images, CI and production compose (phase 3).
- Leaving out yesterday's proposals in `daily_phrases`: the seeded order already changes every day, and which days to exclude is the caller's call.
- Counting how often a phrase was used actively; `ACTIVE_TAG` stays a yes/no. Counting belongs to the caller.

## Implementation Approach

Build the reading functions first, because `daily_phrases`, `week_stats` and the cloze handling all depend on them. Then the groups, then the statistics. The re-download rule is independent and gets its own phase. Logic stays in the core modules; `server.py` only registers `today_status`, changes one return type and updates docstrings. Every phase is test-first on synthetic collections and ends with the whole suite green.

## Critical Implementation Details

- **State sequencing**: `today_status` must call `deck_due_tree` before it counts `overdue` and `new_waiting`; otherwise cards buried the day before are missing from those two numbers on a new day.

## Phase 1: Config and card reading

### Overview

Add the new config keys, give the project one place that turns a note into `en`, `pl` and `wrong`, and fix the two tools that only need that: `find_similar` and `search_notes`.

### Changes Required:

#### 1. Collection model settings

**File**: `mcp/anki_bridge/config.py`, `config.example.yaml`, `docker-compose.yml`

**Intent**: Add the phase 2 keys so nothing about the collection model is hardcoded.

**Contract**: New `Settings` fields and defaults: `cloze_note_type="Luka + Audio"`, `cloze_field_text="Tekst"`, `cloze_field_hint="Podpowiedz"`, `hard_lapses=3`, `mature_ivl=21`, `active_tag="aktywne"`, `passive_n=2`. Each is in `_MODEL_KEYS`, in `config.example.yaml` and in the `anki-mcp` environment list of `docker-compose.yml` (without the last, the variable never reaches the container). The three numbers are integers; `hard_lapses < 1`, `mature_ivl < 1` or `passive_n < 0` stop the start with a `ValueError`.

#### 2. Reading cards

**File**: `mcp/anki_bridge/cards.py`

**Intent**: One entry point that reads any note, following "Reading cards" in the design plan.

**Contract**: `read_note(note, settings)` returns `en`, `pl` and `wrong` (absent when there is none).

- Cloze note type: `en` is the audio text field; when that is empty, the cloze text with markers removed (`{{c1::word::hint}}` becomes `word`). `pl` is the hint field.
- Any other note type: front and back as `front_and_back` gives them. A key phrase is a `<small>` holding `<b>key</b> = meaning`; when present, `en` is the key and `pl` the meaning. A `<small>` with only one of the two is not a key phrase. Otherwise `en` and `pl` come from `english_phrase` and `native_meaning`.
- `wrong` is the first struck-through span of the back (`s`, `strike`, `del`).
- All values are plain text. `english_phrase` keeps returning the sentence.

#### 3. find_similar

**File**: `mcp/anki_bridge/similar.py`

**Intent**: Match cloze notes by their sentence instead of their raw first two fields.

**Contract**: For cloze notes compare against `read_note` `en` and `pl`; for other notes keep comparing the sentence reading. English variants also split on `;`. The output shape does not change.

#### 4. search_notes

**File**: `mcp/anki_bridge/cards.py`, `mcp/anki_bridge/server.py`

**Intent**: Report how many notes match, also beyond `limit`.

**Contract**: Returns `{total, notes}`; `notes` keeps today's items. The tool's return type and docstring follow.

#### 5. Tests

**File**: `mcp/tests/conftest.py`, `test_cards.py`, `test_similar.py`, `test_config.py`, `test_server.py`

**Intent**: Cover every back variant and the cloze reading, and update the changed shape.

**Contract**: The synthetic `Deck` gains a cloze note type and a way to add cloze notes. Tests cover the four back variants of the design plan (key phrase preferred over the bold sentence, `wrong` only on the mistake variant), cloze with and without audio text, `find_similar` finding a cloze sentence and still finding the sentence of a key-phrase card, `total` above `limit`, and the new keys from environment and YAML.

### Success Criteria:

#### Automated Verification:

- Reading, similarity and config tests pass: `scripts/test.sh tests/test_cards.py tests/test_similar.py tests/test_config.py`
- Full suite passes: `scripts/test.sh`

---

## Phase 2: daily_phrases

### Overview

Bring `daily_phrases` to the six rules of the design plan.

### Changes Required:

#### 1. Candidates and groups

**File**: `mcp/anki_bridge/phrases.py`

**Intent**: Only the basic note type is a candidate, and mature phrases not yet used actively get their own group.

**Contract**: Candidates are limited to `NOTE_TYPE`; a note type that does not exist raises `NotFound`. Groups in priority order: `failed` (`rated:7:1`), `fresh` (`prop:ivl<MATURE_IVL`), `passive` (`prop:ivl>=MATURE_IVL` and no `ACTIVE_TAG`). A note belongs to the first group it matches. `PASSIVE_N=0` means no passive group at all, also not as fill-up. `why` is `failed`, `fresh` or `passive`. `en` and `pl` come from `read_note`.

#### 2. Separators

**File**: `mcp/anki_bridge/phrases.py`

**Intent**: `en` carries no list separators.

**Contract**: Commas and semicolons are dropped inside a sentence and become ` / ` between variants.

#### 3. Selection

**File**: `mcp/anki_bridge/phrases.py`

**Intent**: Keep places for passive phrases and protect them in the expression swap (design plan rule 3).

**Contract**: With `floor = min(PASSIVE_N, n, passive candidates)`:

1. `floor` places go to passive; failed then fresh take the remaining places; places they cannot fill go to more passive.
2. While fewer than `ceil(5n/8)` chosen items are expressions, bring in unchosen expressions in priority order. Each replaces the lowest-priority chosen non-expression it may replace: a failed or fresh one always; a passive one only when the newcomer is passive or more than `floor` passive items are chosen. A newcomer with nothing to replace is skipped and the next one is tried.
3. The result stays in priority order.

#### 4. Preview script and tool text

**File**: `mcp/anki_bridge/preview.py`, `mcp/anki_bridge/server.py`

**Intent**: Show on a real collection what the rules do, including what the note type filter leaves out.

**Contract**: `preview.py` prints candidate counts per group and, per note type name, how many otherwise eligible tagged notes the filter skipped (the query lives in `phrases.py`). The `daily_phrases` docstring names the three `why` values.

#### 5. Tests

**File**: `mcp/tests/test_phrases.py`

**Intent**: Cover the new rules and update the tests that describe the old ones.

**Contract**: The five passive cases of the design plan's test list; the note type filter and the missing note type; cloze notes never returned; key phrase in `en` / `pl`; semicolons in a sentence and between variants. `test_failed_first_then_fresh_and_mature_cards_are_left_out` changes: a mature note without `ACTIVE_TAG` is now passive.

### Success Criteria:

#### Automated Verification:

- Phrase tests pass: `scripts/test.sh tests/test_phrases.py`
- Full suite passes: `scripts/test.sh`

---

## Phase 3: Statistics

### Overview

Complete `week_stats` for phase 2 and add `today_status`.

### Changes Required:

#### 1. week_stats

**File**: `mcp/anki_bridge/stats.py`

**Intent**: Add the missing fields and switch `hard` to the design plan's rule.

**Contract**:

- `ratings: {again, hard, good, easy}` counts every answer in the range.
- `minutes` is the sum of `revlog.time` (milliseconds) as the nearest whole minute; `prev_week` becomes `{reviews, minutes, retention}`.
- `retention_young` / `retention_mature` split answers to review cards by `revlog.lastIvl` below / at least `MATURE_IVL`; `null` without such answers.
- `hard`: notes in the parent deck, whatever the range, with a not suspended card of at least `HARD_LAPSES` lapses. `lapses` is the highest such card's value; order by it, then note id; at most 10.
- `hard` and `failed_this_week` items take `en`, `pl`, `wrong` from `read_note`; `wrong` is omitted when absent. `en` keeps its commas here.

#### 2. today_status

**File**: `mcp/anki_bridge/stats.py`

**Intent**: Say what the collection holds for today, for a check without the user present.

**Contract**: `today_status(col, settings)` returns `{date, queue: {new, learning, review}, overdue, done, new_waiting, last_review}`.

- `date`: today's Anki day, which starts at the collection's rollover hour.
- `queue`: the scheduler's counts for the parent deck (`deck_due_tree`), deck limits applied.
- `overdue`: review-queue cards of the parent deck due before today (the original due date for cards in a filtered deck). Learning cards are only in `queue.learning`.
- `done`: `queue.learning == 0` and `queue.review == 0`.
- `new_waiting`: new-queue cards of the parent deck.
- `last_review`: newest answer (ease 1–4) on **any** card of the parent deck, suspended and buried included; ISO 8601 in UTC, or `null`.

A missing parent deck raises `NotFound`.

#### 3. Tool registration and preview

**File**: `mcp/anki_bridge/server.py`, `mcp/anki_bridge/preview.py`

**Intent**: Expose the tool and make it checkable on a collection copy.

**Contract**: `today_status` is registered as read-only with no inputs; the `week_stats` docstring covers the new fields. `preview.py` gains `--today`.

#### 4. Tests

**File**: `mcp/tests/conftest.py`, `test_stats.py`, `test_server.py`

**Intent**: Cover the new fields with a review log that has real answer times and intervals.

**Contract**: `Deck.review` accepts the answer time and the previous interval. Tests cover ratings, minutes (away from a half minute), young/mature retention, `HARD_LAPSES` with a suspended card and a note with two cards, `wrong` on a mistake card, cloze notes in both lists, and for `today_status`: queue under a deck limit, `overdue`, `done`, `new_waiting`, `last_review` from a suspended card and `null` without answers, and cards buried on an earlier day being counted while `col.mod` stays the same. `TOOLS` includes `today_status`.

### Success Criteria:

#### Automated Verification:

- Statistics and server tests pass: `scripts/test.sh tests/test_stats.py tests/test_server.py`
- Full suite passes: `scripts/test.sh`

---

## Phase 4: Re-download of the working copy

### Overview

Let the working copy recover by itself when a full download loses nothing.

### Changes Required:

#### 1. Full-sync guard

**File**: `mcp/anki_bridge/collection.py`

**Intent**: Download again whenever nothing in the copy would be lost, and the server has something to give.

**Contract**: Download only when the library asks for `FULL_SYNC` or `FULL_DOWNLOAD` **and** the copy holds nothing unsynced: it is pristine (`_is_pristine`) or `select mod = ls from col` is true. `FULL_UPLOAD` and every other case raise `FullSyncRequired` and change nothing. The download is logged. There is still no upload path. The module docstring and `_FULL_SYNC_MESSAGE` describe the new rule: unsynced changes or an empty server need a person.

#### 2. Tests

**File**: `mcp/tests/test_collection_sync.py`

**Intent**: Cover both branches against the real local sync server.

**Contract**: `test_schema_change_on_desktop_is_never_resolved_here` and `test_a_synced_copy_without_cards_is_not_downloaded_over` now expect a download (and are renamed). New: a copy with an unsynced note and a desktop schema change fails and keeps the note. `test_a_copy_with_data_is_never_uploaded` (emptied server) and `test_unsynced_local_data_is_not_overwritten` stay unchanged. A download after a schema change lets `session()` run the operation and is logged.

### Success Criteria:

#### Automated Verification:

- Sync tests pass: `scripts/test.sh tests/test_collection_sync.py`
- Full suite passes: `scripts/test.sh`

---

## Phase 5: Places per group in daily_phrases

### Overview

Give each `daily_phrases` group its own places and tighten who belongs to a group, so the list carries phrases that are known on the card and ready to be used in a conversation.

### Changes Required:

#### 1. Settings

**File**: `mcp/anki_bridge/config.py`, `config.example.yaml`, `docker-compose.yml`

**Intent**: The places per group and the lower bound of fresh are configuration, like `PASSIVE_N`.

**Contract**: `passive_n` default 2 → 4. New integer keys `fresh_n=2`, `failed_n=2`, `fresh_min_ivl=7`, each in `_MODEL_KEYS`, `_MINIMUMS` (all three at least 0), `config.example.yaml` and the `anki-mcp` environment list. `fresh_min_ivl` not below `mature_ivl` stops the start with a `ValueError`. A count of 0 turns its group off.

#### 2. Groups

**File**: `mcp/anki_bridge/phrases.py`

**Intent**: Only phrases that are coming back or already known are candidates.

**Contract**: Candidates as today (`NOTE_TYPE`, phrase tag, parent deck, not new, not suspended), then:

- failed: failed in the last 7 days (`rated:7:1`) and the note's newest answer (ease 1–4, any of its cards) is not Again. A note failed in the last 7 days whose newest answer is Again is in no group.
- fresh: interval from `FRESH_MIN_IVL` to under `MATURE_IVL`, not failed in the last 7 days.
- passive: as today (interval at least `MATURE_IVL`, no `ACTIVE_TAG`).
- A note whose `en` is a sentence (`cards.is_sentence`) is in no group. Key phrases of sentence cards are not sentences, so those notes stay.

#### 3. Selection

**File**: `mcp/anki_bridge/phrases.py`

**Intent**: Fixed places per group replace the passive-only floor, and the expression rule stops moving places between groups.

**Contract**: `select(pool, n, *, passive_n, fresh_n, failed_n)` (or the settings object):

1. Places are filled group by group in the order passive (`PASSIVE_N`), fresh (`FRESH_N`), failed (`FAILED_N`), each in seeded order, until `n` items are chosen. With `n=5` and the defaults: 4 passive, 1 fresh.
2. Places left after that go to more passive, then more fresh. Failed never exceeds `FAILED_N`. Fewer than `n` items come back when the groups run out.
3. While fewer than `ceil(5n/8)` chosen items are expressions, a chosen single word gives way to an unchosen expression of the same group; the count per group never changes. When a group has no expression left, its words stay.
4. The result is ordered failed, fresh, passive, each in seeded order. `why` values are unchanged.

`preview.py` also prints how many notes were left out as sentences and how many failed notes were left out because their newest answer was Again. The `daily_phrases` docstring in `server.py` describes `fresh` and `failed` by the new conditions.

#### 4. Duplicates

**File**: `mcp/anki_bridge/cards.py`

**Intent**: "in charge" and "be in charge" are one phrase.

**Contract**: `normalize_phrase` also drops a leading "be " after dropping a leading "to " ("to be in charge" → "in charge"). A lone "be" stays "be".

#### 5. Tests

**File**: `mcp/tests/test_phrases.py`, `test_config.py`, `test_cards.py`

**Intent**: Cover the new places and conditions, and rewrite the tests that describe the passive-only floor.

**Contract**: Tests cover: the default split 4/2/2 with every group overfull; spare places going to passive, then fresh, never to failed beyond `FAILED_N`; `n=5`; each count at 0; a failed note whose newest answer is Again left out, one answered Good afterwards kept; fresh at exactly `FRESH_MIN_IVL` in and one day below out; a sentence card left out and a sentence card with a key phrase kept; the expression swap staying inside its group and not reaching 5 of 8 when a group has only words; "be in charge" dropped as a duplicate of "in charge" and through `exclude`; the new config keys and the `fresh_min_ivl` check. The tests for the old floor (`test_passive_places_are_kept_…`, `test_more_passive_phrases_fill_…`, `test_passive_comes_first_…`, `test_expressions_never_push_…`, `test_a_passive_word_gives_way_…`, `test_failed_first_then_fresh_then_passive`) change to the new rules.

### Success Criteria:

#### Automated Verification:

- Phrase, card and config tests pass: `scripts/test.sh tests/test_phrases.py tests/test_cards.py tests/test_config.py`
- Full suite passes: `scripts/test.sh`

---

## Phase 6: Documents and verification

### Overview

Write the decisions into the design plan and run the "done when" checks of phase 2.

### Changes Required:

#### 1. Design plan

**File**: `context/2026-12-04-anki-bridge-plan.md`

**Intent**: Keep the source of truth in step with what was built.

**Contract**:

- Decisions table and global constraints: no download when the server's collection is empty (the library asks for a full upload).
- `week_stats` rule 6: the value of a note is its worst not suspended card.
- `today_status`: `last_review` counts answers on any card of the parent deck; `days` arrives with `forecast`.
- "Reading cards": the cloze fallback for an empty audio text field; `find_similar` reads cloze notes.
- Collection model: `PASSIVE_N=4`, `FRESH_N=2`, `FAILED_N=2`, `FRESH_MIN_IVL=7`.
- `daily_phrases` rules 1–6 as built in phase 5: no sentences, the failed and fresh conditions, places per group and where spare places go, the expression swap inside a group, the leading "be" in rule 5. The phase 2 test list follows.
- Phase 2 checkboxes and the status line, once the checks below pass.

#### 2. Repo rules

**File**: `CLAUDE.md`

**Intent**: The hard rule about full sync states the empty-server exception.

**Contract**: One added clause in the "No delete tools" bullet.

#### 3. Documentation outside this repo

**Intent**: Documents elsewhere that restate these rules follow, and are committed there.

### Success Criteria:

#### Automated Verification:

- Full suite passes: `scripts/test.sh`
- Both images build: `docker compose -f docker-compose.yml -f docker-compose.dev.yml build`

#### Manual Verification:

- On the local stack, `/mcp` without a token returns 401 and MCP Inspector can log in and call all seven tools
- Claude Code connects to the local stack and gets `daily_phrases` and `today_status`
- A note type change in the desktop test profile, uploaded to the local sync server, is picked up by the next tool call without touching the working copy
- `preview.py --week --today` on a local copy of a real collection gives a sensible list, key phrases and cloze notes read correctly, and the skipped-by-note-type counts are acceptable

---

## Testing Strategy

### Unit Tests:

- Reading: four back variants, cloze with and without audio text, a `<small>` note that is not a key phrase.
- Selection: places per group (4/2/2), spare places to passive then fresh, failed capped, each count at 0, `n` smaller than the places, the expression swap inside a group.
- Groups: failed with a newest answer of Again left out; fresh at the `FRESH_MIN_IVL` boundary; sentences left out, key phrases of sentence cards kept.
- Statistics: the young/mature boundary at exactly `MATURE_IVL`; `hard` at exactly `HARD_LAPSES`.

### Integration Tests:

- Full-sync guard against `python -m anki.syncserver`: download branches and refuse branches.
- MCP adapter: tool list, `search_notes` shape, `today_status` call.

### Manual Testing Steps:

1. Copy `.env.example` to `.env` and fill it for the local stack, then `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build`.
2. Sync the desktop `test` profile to the local sync server; add one cloze note and one key-phrase card.
3. Call the tools from MCP Inspector, then from Claude Code.
4. Add a field to a note type in the test profile, upload, and call a tool again.
5. Run `preview.py` from `mcp/` on a **copy** of the real collection file, never the one Anki uses; the copy stays on this machine and out of the repo.

If step 5 shows that the note type filter drops phrases you want, convert those notes in Anki or open a new change; do not widen the filter here.

## Performance Considerations

None new. `find_similar` already reads every note of the parent deck; the other additions are single queries.

## Migration Notes

Nothing is deployed yet, so the changed `search_notes` shape and `why` values break no client. The working copy is disposable and needs no migration.

## References

- Research: `context/changes/m2-mcp-readonly/research.md`
- Design plan: `context/2026-12-04-anki-bridge-plan.md` (tool contracts, phase 2)
- Full-sync guard: `mcp/anki_bridge/collection.py:103-129`
- After the last phase: review the change, then merge the branch to `main`.

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles.

### Phase 1: Config and card reading

#### Automated

- [x] 1.1 Reading, similarity and config tests pass — 2b89929
- [x] 1.2 Full suite passes — 2b89929

### Phase 2: daily_phrases

#### Automated

- [x] 2.1 Phrase tests pass — 6ddee0e
- [x] 2.2 Full suite passes — 6ddee0e

### Phase 3: Statistics

#### Automated

- [x] 3.1 Statistics and server tests pass — 48befab
- [x] 3.2 Full suite passes — 48befab

### Phase 4: Re-download of the working copy

#### Automated

- [x] 4.1 Sync tests pass — 9e55fc9
- [x] 4.2 Full suite passes — 9e55fc9

### Phase 5: Places per group in daily_phrases

#### Automated

- [x] 5.1 Phrase, card and config tests pass — c8af1af
- [x] 5.2 Full suite passes — c8af1af

### Phase 6: Documents and verification

#### Automated

- [x] 6.1 Full suite passes — bb144a9
- [x] 6.2 Both images build — bb144a9

#### Manual

- [x] 6.3 401 without a token and MCP Inspector calls all seven tools — bb144a9
- [x] 6.4 Claude Code gets daily_phrases and today_status — bb144a9
- [x] 6.5 A desktop note type change is picked up without touching the working copy — bb144a9
- [x] 6.6 preview.py on a copy of a real collection is sensible — bb144a9
