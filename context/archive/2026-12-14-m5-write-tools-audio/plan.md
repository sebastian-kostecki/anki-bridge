# Write tools and audio (plan phase 6) Implementation Plan

## Overview

Phase 6 of `context/2026-12-04-anki-bridge-plan.md`: the first tools that change the collection. `add_cards` formats cards per the collection model and skips duplicates, `update_note`, `suspend`/`unsuspend` and `add_tags`/`remove_tags` change existing notes, `record_audio` records ElevenLabs audio, and media sync is turned on behind a guard that keeps a damaged working copy from deleting media everywhere. The `week_stats`/`today_status` fields deferred from phase 2 land too, and read tools stop syncing back when nothing changed.

## Current State Analysis

- Nothing writes. `cards.py` only reads (`read_note`, `cards.py:179`); `find_similar` (`similar.py:45`) works on plain strings and scans every note in scope.
- `WorkingCopy.session()` (`collection.py:79-88`) syncs before and after every call under a `threading.Lock`; a failed second sync turns a successful read into `sync_failed`. Media is never synced (`collection.py:9-11,122`), and `test_media_is_left_alone` (`test_collection_sync.py:97`) pins that.
- The server exposes exactly seven read tools; `test_exactly_the_read_tools_are_exposed` (`test_server.py:182-188`) is the only guard against an extra (e.g. delete) tool.
- `week_stats`/`today_status` (`stats.py:94-199`) lack `minutes_per_day`, `mature`, `by_deck`, `by_note_type`, `forecast`, `studied` and the `days` input.
- No ElevenLabs settings, `FRONT_PROMPT` or `WRONG_LABEL` exist anywhere; `anki-mcp` already has an outbound network (`docker-compose.yml`).
- There is no `README.md` or `docs/` yet.

All pylib behaviour used below was checked against `anki` 26.09.5 in `research.md` (write calls, `mod = ls` after writes, media layout, background media sync, the deletion risk, the guard query, `future_due`).

## Desired End State

- `add_cards` writes basic notes in five back variants and cloze notes; each reads back through `read_note` to the same `en`, `pl` and `wrong`. Known duplicates are skipped and reported; by default new notes get ElevenLabs audio that plays on every device after their next sync.
- `update_note`, `suspend`/`unsuspend`, `add_tags`/`remove_tags` and `record_audio` work per the contracts; no tool deletes anything.
- Media syncs only from calls that wrote media and from `sync_now`, only after a one-off first download, and never when the media database lists a file missing from the folder. Callers see the media outcome (including "not initialised"), so a missing first download is visible.
- A read that changed nothing does not sync back, so it cannot fail after it succeeded. (A read can still change the collection, e.g. the scheduler unburying cards on day rollover inside `deck_due_tree`; such a read syncs back like a write.)
- `week_stats` and `today_status` return every field of their contracts.
- Deployed, and "dodaj karty do Anki" from the phone after a voice conversation adds cards, skips a known duplicate, and the cards play audio after the next sync.

Verify with `scripts/test.sh` and the manual checks in phase 5.

### Key Discoveries:

- `col.add_note`, `update_note`, `bulk_add`/`bulk_remove`, `suspend_notes` all make `mod = ls` false; a normal sync makes it true again; `media.write_data` does not change `mod` (research, "Collection writes").
- `col.media.write_data(name, data)` returns the final name, which can differ (`name-<sha1>.ext`) when the content differs; the field must use the returned name (`anki/media.py:97`).
- `sync_media()` runs in the background; `col.close()` aborts it; completion and errors come only from polling `media_sync_status()` (`anki/collection.py:1167-1173`).
- `col.media.check()` is not a guard (its `missing` means "referenced but not on disk", and it edits notes). The guard is a read-only `select fname from media where csum is not null` on `collection.media.db2` compared with the folder.
- `unsuspend_cards` returns no count (`anki/scheduler/base.py:140`).
- `col._backend.graphs(search=..., days=N).future_due` gives the forecast per day offset; SQL on `due` mixes units by queue.
- A key phrase together with a note (e.g. "zamiast: …") is a common input, so the key-phrase-and-note combination is needed, not hypothetical.
- Test fixtures always write `revlog.ivl = 1` (`tests/conftest.py:101`).

## What We're NOT Doing

- No delete tool, no tool that changes note types, templates or deck options, no deck creation.
- No media sync from read tools, no media sync at startup, and no first media download inside a tool call.
- No `col.media.check()` anywhere.
- No ElevenLabs SDK and no new runtime dependency; no model other than the configured one for cards (longer texts with another model are a later, separate setting).
- No interactive review of recordings; no re-recording of notes whose audio field is filled, unless their ids are passed explicitly.
- No README for strangers and no full `docs/operations.md` (phase 7); only the media section of it.
- No Bugsink or other deployment monitoring changes (private deployment plan).
- `update_note` does not touch the audio file field and does not format HTML.

## Implementation Approach

Safety first: phase 1 makes the sync wrapper able to sync media without risk before any tool produces media. Phase 2 adds the writer and every write tool except audio, each written card proven by reading it back with the existing reader. Phase 3 adds audio on top, so the media path is exercised by real files. Phase 4 (stats) is independent and low-risk. Phase 5 deploys and verifies the end-to-end outcome.

Transport-agnostic split stays: `cards` writer functions, a new `audio` module, media sync and guard in `collection`, a new `writes` module (or functions in `cards`) for the tool logic, `server.py` only adapting.

## Critical Implementation Details

- **Lock across processes.** The one-off media download runs in a separate container on the same volume (`docker compose run --rm --no-deps anki-mcp ...`), so it has its own memory limit and an out-of-memory kill cannot take the server down. `WorkingCopy` must hold an exclusive `fcntl.flock` on a lock file in the data dir in addition to its thread lock, for every session, `sync_now` and the media command, so the two never open the collection at the same time.
- **No unbounded waits.** Acquiring the lock (thread lock and flock) has a timeout (`LOCK_TIMEOUT`, a module constant, e.g. 60 s); when it expires the call fails with a new error code `busy` before anything runs, so no call executes after the connector gave up. Polling `media_sync_status()` has a deadline (`MEDIA_SYNC_TIMEOUT`, e.g. 120 s); when it passes, the copy is closed (which aborts the media sync), the outcome is `timeout`, and the files stay dirty for the next media sync (the next writing call or `sync_now`). The one-off command waits on the lock without a timeout.
- **Media sync order.** Inside a writing session: first sync → guard check (fail before writing) → work → collection sync back → guard check again → `sync_media` → poll `media_sync_status()` until inactive or the deadline → close. Collection sync keeps `sync_media=False`, which avoids the untested media-under-`FULL_*` path.
- **First media download marker.** Tools start a media sync only when a marker file in the data dir says the first full media sync finished and `collection.media.db2` exists (marker without the database counts as not initialised, so a lost database never turns a tool call into a full media download); only the one-off command writes the marker, after a complete sync. A wiped volume loses the marker with the media, so the command has to run again; the `full_sync_required` message and `docs/operations.md` say so.
- **Unsynced media and the full-sync guard** (deferred from phase 2): no change needed. A full download leaves `collection.media/` and its database alone (`server_usn=None`), so dirty files survive it and upload on the next media sync; `_nothing_unsynced` keeps looking at the collection only.
- **Duplicates inside one call.** Every accepted card's normalized phrases join the comparison pool before the next card is checked, for both the key-phrase check and the `find_similar` check.
- **Lock time.** `add_cards` with audio holds the lock for up to `MAX_AUDIO_PER_CALL` sequential TTS calls plus a media sync, and `find_similar` scans the deck once per card; measure in phase 5 and lower the default limit if the connector times out.

## Phase 1: Sync and media guard

### Overview

Reads no longer sync back when nothing changed; the working copy gets a cross-process lock, a guarded media sync, a one-off first-download command, and `sync_now` syncs media too.

### Changes Required:

#### 1. Working copy

**File**: `mcp/anki_bridge/collection.py`

**Intent**: Replace "media is never synced" with "media is synced only by writers, behind a guard and after the first download", skip the sync back when nothing changed, and make the lock hold across processes.

**Contract**:
- `session(media: bool = False)`: after the body, sync back only when `mod != ls`; with `media=True`, run the guard before yielding (raise `SyncFailed` with a clear message, nothing written) and, after the sync back, run guard + media sync + wait, returning the media outcome to the caller (e.g. through an attribute or a small result object; the implementer picks the shape).
- `media_guard_ok(directory) -> bool`: no `collection.media.db2` → true; otherwise every `fname` with `csum is not null` exists in `collection.media/`. Opens the database read-only.
- Media sync outcome: `synced`, `skipped_not_initialised` (no marker, or marker without `collection.media.db2`), `timeout`, or failure; a failure or timeout after the collection synced back is reported, not raised, because the notes exist and the files stay dirty for the next media sync.
- `sync_now()`: collection sync as today plus a guarded media sync when initialised; result gains `media` with the outcome.
- `first_media_sync()`: guarded full media sync, wait until done (no deadline), then write the marker.
- Lock: thread lock plus `fcntl.flock(LOCK_EX)` on `<data_dir>/.lock` around every operation, both with `LOCK_TIMEOUT` for tool calls (`busy` on expiry, nothing run).
- `_FULL_SYNC_MESSAGE` adds that after deleting the volume the one-off media command must run again.
- Module docstring states the new media rule.

**File**: `mcp/anki_bridge/errors.py`: new error `Busy` with code `busy`.

#### 2. One-off command

**File**: `mcp/anki_bridge/media_sync.py` (new, `python -m anki_bridge.media_sync`)

**Intent**: Run the first media download outside any tool call, so a long download never meets a connector timeout.

**Contract**: Loads settings like the server, builds a `WorkingCopy`, calls `first_media_sync()`, prints file counts (no secrets, no file names), exits non-zero with the error code on failure.

#### 3. Operations note

**File**: `docs/operations.md` (new, only this section; phase 7 extends the file)

**Intent**: Tell operators when and how to run the first media download, and what the guard refusing a media sync means.

**Contract**: Section "Media": run `docker compose run --rm --no-deps anki-mcp python -m anki_bridge.media_sync` (a separate container on the same volume, so its memory never counts against the running server) after the first deploy of phase 6 and after the `mcp-data` volume is wiped; tool calls that wait longer than the lock timeout get `busy` while it runs; a media outcome `skipped_not_initialised` means the command has not run on this volume; a guard refusal means files went missing from the volume: wipe the volume and run the command again, never "repair" the media database.

#### 4. Tests

**File**: `mcp/tests/test_collection_sync.py`

**Intent**: Replace `test_media_is_left_alone` with tests of the new rule against the real sync server.

**Contract**:
- A copy whose media database lists a file missing from the folder refuses a media sync (session with `media=True` raises `sync_failed` before the body runs; `sync_now` reports the refusal); another client still has the file afterwards.
- `first_media_sync` downloads the server's media and writes the marker; without the marker, `sync_now` and a media session report `skipped_not_initialised` and download nothing.
- A file written in a media session after initialisation reaches another client.
- A read session that changed nothing does not sync back (a sync server stopped after the first sync does not turn the read into an error); a write session still syncs back and still fails loudly when it cannot.
- The file lock blocks a second `WorkingCopy` on the same directory until the first finishes; a tool-call session that waits longer than the lock timeout (patched short in the test) fails with `busy` and its body never runs.
- A marker without `collection.media.db2` reports `skipped_not_initialised` and downloads nothing.
- `test_collection_sync.py:88` (exact `sync_now()` dict) gains the `media` key.

### Success Criteria:

#### Automated Verification:

- All tests pass: `scripts/test.sh`
- The media-deletion case is refused and the file survives on another client: `scripts/test.sh tests/test_collection_sync.py -k media`
- A read with the sync server stopped after the first sync succeeds: `scripts/test.sh tests/test_collection_sync.py -k read`

#### Manual Verification:

- Against the local stack (`docker-compose.dev.yml`) with the `test` profile holding an mp3: `python -m anki_bridge.media_sync` in a `docker compose run` container downloads the media, and `sync_now` then reports media `synced`
- Rehearsal at real size, locally: a sync server holding a copy of the real media set (from `scripts/dump-collection.sh`, kept on the machine, never committed) and the one-off command under the production memory limit; the command finishes, and its duration and peak memory are noted (numbers only, in the private deployment notes)

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 2: Card writer and write tools

### Overview

A formatter that writes every card variant in the shape `read_note` reads, `add_cards` without audio, and the other write tools, all exposed through MCP with write annotations.

### Changes Required:

#### 1. Settings

**File**: `mcp/anki_bridge/config.py`, `config.example.yaml`, `docker-compose.yml`, `.env.example`

**Intent**: Add the two front/back labels of the collection model.

**Contract**: `front_prompt` (default `Powiedz po angielsku`) and `wrong_label` (default `Nie:`) in `Settings` and `_MODEL_KEYS`; `FRONT_PROMPT` and `WRONG_LABEL` in the `anki-mcp` environment list and the examples.

#### 2. Formatter

**File**: `mcp/anki_bridge/cards.py` (writer functions next to the reader)

**Intent**: Turn a structured card into field values, one place for every HTML shape, so writer and reader cannot drift.

**Contract**:
- Front: `native<br><small style='color:#888'>{front_prompt}</small>`, plus `<br><span style='color:#888;font-size:0.7em'>(hint)</span>` when `hint` is given (the brackets are what keeps the hint out of `pl`).
- Basic backs (all text HTML-escaped):
  - word (`example`): `<b>en</b><br><br><i>example</i>`, plus `<br><small>note</small>` with `note`;
  - key (`key`): `<b>en</b><br><br><small><b>key.en</b> = key.native</small>`;
  - key + note (`key` and `note`): the key variant followed by `<br><small>note</small>`;
  - mistake (`wrong`, `rule` optional): `<b>en</b><br><br><span style='color:#a33'>{wrong_label} <s>wrong</s></span>`, plus `<br><small>rule</small>`;
  - note (`note` only): `<b>en</b><br><br><small>note</small>`.
  Any other combination (e.g. `example` with `wrong`, `rule` without `wrong`, `key` with `example`) is a `validation_error`.
- Cloze: text field = `cloze` as given (must contain `{{c1::…}}`), hint field = `hint`.
- Audio text field: `audio` when given, else `en`; word cards `en` + ". " + `example` (no double full stop); cloze the sentence without markers. Audio file field stays empty.
- Input validation: required fields non-empty, length limits like `find_similar` (`MAX_TEXT`), tags non-empty without spaces.

#### 3. Write operations

**File**: `mcp/anki_bridge/writes.py` (new)

**Intent**: The transport-agnostic logic of the write tools.

**Contract**:
- `add_cards(col, settings, deck, cards) -> {added:[id], skipped:[{card, similar_to:[{id, score}]}]}`:
  - `deck` must exist (`col.decks.id_for_name`) and be `parent_deck` or below it, otherwise `validation_error` before anything is written; every card validated before the first note is added.
  - Note types and configured fields must exist, otherwise `not_found` (like `_configured_field`).
  - Duplicate if `find_similar` (on `en`, with `native`) finds a match at the configured threshold, or if the card's key phrase (`key.en`; word cards: `en`) equals, after `normalize_phrase`, the `read_note` `en` of any note under the parent deck (word cards and key phrases form one pool), or matches a card accepted earlier in the same call. Cloze candidates go to `find_similar` without markers. `similar_to` lists the matching note ids (empty score for exact key matches is fine; the implementer picks a consistent shape).
  - At most 50 cards per call (`validation_error` above).
- `update_note(col, settings, id, fields)`: `fields` keys among `front`, `back`, `audio` (cloze notes: `front` is the cloze text, `back` the hint); values are raw field content. After applying, `read_note` must still give non-empty `en` and `pl`, otherwise `validation_error` and nothing is saved. Returns the note like `get_notes` plus `audio_outdated: true` when the audio text changed, and also when `front` or `back` changed without `audio` in `fields` (conservative: the recording and, for cloze notes, `en` may still hold the old sentence). Never touches the audio file field. The tool docstring says: when you change the English, pass `audio` too; for cloze notes `audio` is the sentence `en` is read from.
- `suspend`/`unsuspend(note_ids) -> {notes, cards_changed}`: unsuspend counts suspended cards of those notes before calling `unsuspend_cards`.
- `add_tags`/`remove_tags(note_ids, tags) -> {notes_changed}` via `col.tags.bulk_add`/`bulk_remove`.
- Note id validation as `get_notes` (1-100 ids, positive 64-bit, unknown ids → `not_found`, nothing changed).

#### 4. MCP adapter

**File**: `mcp/anki_bridge/server.py`

**Intent**: Expose the write tools with honest annotations and update the server instructions.

**Contract**: Tools `add_cards` (with `record_audio` parameter added in phase 3), `update_note`, `suspend`, `unsuspend`, `add_tags`, `remove_tags`; annotations `readOnlyHint: False`, `destructiveHint: False` except `update_note` (`True`, it overwrites fields), `openWorldHint: False` until phase 3. `instructions` describe read and write access and say there is no delete. Docstrings carry the card input shapes so Claude needs no HTML.

#### 5. Tests

**File**: `mcp/tests/test_writes.py` (new), `mcp/tests/test_server.py`

**Intent**: Prove every written variant reads back, duplicates are skipped, and nothing beyond the listed tools exists.

**Contract**:
- Round trip for word, key, key + note, mistake (with and without rule), note, hint on the front, and cloze: `read_note` gives the input `en`, `pl` (key variants: `key.en`/`key.native`) and `wrong`; text with `<`, `&` and quotes survives.
- Duplicates: skipped by `find_similar` (sentence), by key phrase against an existing key card, against an existing word card's `en` (the "make sure" case), and against an earlier card in the same call.
- Unknown deck and deck outside the parent → `validation_error`, nothing added; invalid combination → `validation_error`.
- `update_note` rejection when the note would no longer read; audio file field untouched; `audio_outdated` when the audio text changes, when `back` (basic) or `front` (cloze) changes without `audio`; false when `fields` holds values equal to the current ones.
- Suspend/unsuspend counts (also for already suspended/unsuspended notes); tag counts.
- `test_exactly_the_read_tools_are_exposed` becomes an exact-set test of read plus write tools, asserts no tool name contains "delete" or "remove_note", and checks write annotations.

### Success Criteria:

#### Automated Verification:

- All tests pass: `scripts/test.sh`
- Every variant reads back: `scripts/test.sh tests/test_writes.py -k round_trip`
- Exact tool set, no delete: `scripts/test.sh tests/test_server.py -k exposed`

#### Manual Verification:

- Through MCP Inspector against the local stack, `add_cards` with one card of each variant shows the cards correctly formatted in the `test` profile on desktop Anki after a sync

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 3: Audio

### Overview

ElevenLabs recordings with the established file names, the `record_audio` tool, and audio for new cards by default.

### Changes Required:

#### 1. Settings and deployment config

**File**: `mcp/anki_bridge/config.py`, `docker-compose.yml`, `.env.example`, `config.example.yaml`

**Intent**: Configure ElevenLabs and the per-call limit.

**Contract**: Server variables `ELEVENLABS_API_KEY` (`repr=False`, optional: without it audio is "not configured"), `ELEVENLABS_VOICE_ID`, `ELEVENLABS_MODEL` (default `eleven_v4`), `ELEVENLABS_SPEED` (default `1.0`, kept as the exact string because it feeds the hash); model key `max_audio_per_call` (default 30, minimum 1). All added to the `anki-mcp` environment list and the examples, with a comment that voice, model and speed must match an earlier tool's values (same string forms) for its recordings to be reused, and that changing any of them gives new file names.

#### 2. Audio module

**File**: `mcp/anki_bridge/audio.py` (new)

**Intent**: Naming, the HTTP call and storing the file, independent of MCP.

**Contract**:
- `file_name(voice, model, speed, text) -> "el_" + sha1(f"{voice}|{model}|{speed}|{text}").hexdigest()[:16] + ".mp3"`.
- A `TextToSpeech` protocol with one method `(text) -> bytes`; the real one does `POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}` with `xi-api-key`, JSON `text`, `model_id`, `voice_settings.speed`, query `output_format=mp3_44100_128`, through `urllib.request` with a timeout. The client's constructor takes the base URL (default `https://api.elevenlabs.io`; a code parameter for tests, not a setting). Errors map by HTTP status (401 bad key, 402 credits, 404 voice, 422/400 input, 429 limit, 5xx) to a short reason; the key never appears in logs, errors or results.
- `record(col, settings, tts, note_ids) -> {recorded, skipped, failed:[{id, reason}]}`: text = plain text of the audio text field (skipped when empty); when the named file already exists in the media folder, reuse it without calling the API; otherwise call TTS, store through `col.media.write_data`, and set the audio file field to `[sound:<returned name>]` with `col.update_note`. Sequential, one note at a time; a 401/402 stops the batch (every remaining note counts as failed with that reason).

#### 3. Tools

**File**: `mcp/anki_bridge/writes.py`, `mcp/anki_bridge/server.py`

**Intent**: `record_audio` per its contract and audio in `add_cards`.

**Contract**:
- `record_audio(note_ids=None, query=None, dry_run=False) -> {recorded, skipped, failed, remaining}` (plus `characters` on `dry_run`, so the caller sees the cost). Default selection: notes under the parent deck of both configured note types with an empty audio file field. `query` narrows that selection (ANDed with the parent deck, both note types and the empty audio file field); `note_ids` and `query` together are a `validation_error`. Only explicit `note_ids` re-record notes whose field is filled. At most `max_audio_per_call` notes per call; `remaining` counts the rest. `dry_run` changes nothing and calls nothing.
- `add_cards(..., record_audio=True)`: after the notes are added, records the first `max_audio_per_call` new notes; result gains `audio: {recorded, failed, remaining}` and `media` with the media outcome (`synced`, `skipped_not_initialised`, `timeout` or the failure; same values as `sync_now`). Notes stay whatever happens to audio.
- Without an API key: `record_audio` (not dry run) and `add_cards` with `record_audio=true` fail with `validation_error` before anything is written.
- Both run in a media session (`session(media=True)`); `openWorldHint: True` for both.
- `create_server` takes the `TextToSpeech` client as a parameter so tests inject a fake.

#### 4. Tests

**File**: `mcp/tests/test_audio.py` (new), `mcp/tests/test_server.py`

**Intent**: Pin naming, reuse, limit, dry run and failure handling without calling the real API.

**Contract**: Name of a known input matches a precomputed value; an existing file is reused without a TTS call; the limit and `remaining`; `dry_run` counts and writes nothing; a failing fake (and a 402 stopping the batch) leaves added notes in place and reports failures; `add_cards` default records audio; `record_audio` `query` keeps filled notes out and `note_ids` with `query` is rejected; the API key does not appear in `repr(settings)` or any error text; an HTTP-level test of the real client against a local stub server checks the request shape (path, header, body) and the status mapping.

### Success Criteria:

#### Automated Verification:

- All tests pass: `scripts/test.sh`
- Limit and dry run: `scripts/test.sh tests/test_audio.py -k "limit or dry_run"`

#### Manual Verification:

- With a real API key against the local stack: `record_audio` with `dry_run` on one note, then a real call, produces an `el_<hash>.mp3` that plays in the `test` profile on desktop Anki after a sync
- The same call with `eleven_v4` is accepted with `voice_settings.speed` in the body (if the API rejects it, drop `speed` from the body but keep it in the hash, and note the deviation in the plan)

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 4: Deferred stats fields

### Overview

The `week_stats` and `today_status` fields left out in phase 2, per the rules in the bridge plan.

### Changes Required:

#### 1. week_stats

**File**: `mcp/anki_bridge/stats.py`

**Intent**: Complete the contract.

**Contract**:
- `minutes_per_day: {<date>: minutes}` from the existing per-day bisect, rounded like `minutes`.
- `mature: {start, end}`: not suspended notes under the parent deck with at least one card whose interval at the moment (start of `from`, end of `to`) is at least `mature_ivl`, the interval being `revlog.ivl` of the card's last answer (ease 1-4) before the moment.
- `by_deck: [{deck, reviews, retention}]` by the card's current deck (`odid` or `did`, full name) and `by_note_type: [{note_type, reviews, retention}]`, most reviews first, retention as in `_retention`.

#### 2. today_status

**File**: `mcp/anki_bridge/stats.py`, `mcp/anki_bridge/server.py`

**Intent**: Add `studied`, `forecast` and the `days` input.

**Contract**: `today_status(days=7)`, `1 <= days <= 30` else `validation_error`. `studied: {reviews, new, minutes}` for answers in today's Anki day; `new` = cards whose first answer ever (`min(id)` with `ease > 0 and type != 4`) is today. `forecast: {<date>: due}` for each of the next `days` days after today (zero days included) from `col._backend.graphs(search=<parent deck, not suspended>, days=days).future_due`.

#### 3. Tests

**File**: `mcp/tests/test_stats.py`, `mcp/tests/conftest.py`, `mcp/tests/test_server.py`

**Intent**: Cover the new fields.

**Contract**: `review()` fixture gains an `ivl` parameter; tests for `minutes_per_day`, `mature` at both boundaries (a card that became mature inside the range counts only at the end; suspended notes never), `by_deck`/`by_note_type` order and retention, `studied.new` ignoring rescheduling rows, `forecast` for cards due in 3 and 5 days, `days` bounds; the server test asserts `today_status` takes `days`.

### Success Criteria:

#### Automated Verification:

- All tests pass: `scripts/test.sh`
- Stats tests: `scripts/test.sh tests/test_stats.py`

#### Manual Verification:

- `week_stats` and `today_status` on a local copy of a real collection (never committed, never leaving the machine) give plausible `mature`, `by_deck` and `forecast` values compared with desktop Anki's statistics

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Phase 5: Deploy and end-to-end check

### Overview

Merge, deploy, run the first media download and verify the phase's outcome from the phone. Deployment-specific steps (secrets, hosts, timing) follow the private deployment plan; this repo only states them generically.

### Changes Required:

#### 1. Bridge plan

**File**: `context/2026-12-04-anki-bridge-plan.md`

**Intent**: Record what phase 6 settled so the contracts stay the single source of truth.

**Contract**: Status line; phase 6 checkboxes; "Collection model" gets the key + note back variant; "`add_cards` input" says duplicates compare with every note's `en` and earlier cards of the call, the deck must exist under `PARENT_DECK`, and audio failures keep the notes; the tool table gets the `add_cards` `audio`/`media` fields, `record_audio` `characters` on dry run and its `query` rule, and `update_note` `audio_outdated`; the error codes gain `busy`; the architecture paragraph says reads sync back only when something changed and media syncs only from writers after the first download; the `ELEVENLABS_*` variables and `MAX_AUDIO_PER_CALL` setting.

#### 2. Deployment (manual)

**Intent**: Put the tools on the real server only now that backups and monitoring work.

**Contract**: PR, green CI, merge; deploy the merge SHA with `scripts/deploy.sh`; `ELEVENLABS_*` values in the server's `.env` (voice, model, speed as decided); run the one-off media download once (`docker compose run --rm --no-deps`, per `docs/operations.md`) and check it finished; record the time it took and its peak memory, compared with the local rehearsal.

### Success Criteria:

#### Automated Verification:

- CI is green on the pull request and on `main` after the merge
- All tests pass: `scripts/test.sh`

#### Manual Verification:

- The first media download finishes on the server within the container's memory limit, and `sync_now` then reports media `synced`
- After a voice conversation on the phone, "dodaj karty do Anki" adds cards of both note types, skips a known duplicate, and the new cards play ElevenLabs audio on the phone and on desktop after the next sync
- `record_audio` stops at its per-call limit and reports `remaining`
- An `add_cards` call with audio for a typical batch finishes within the connector's timeout; the duration is noted, and `MAX_AUDIO_PER_CALL` is lowered if it did not
- A read tool still answers while the sync server is briefly stopped after its first sync (or the case is confirmed by the automated test only)

**Implementation Note**: After completing this phase and all automated verification passes, pause here for manual confirmation from the human that the manual testing was successful before proceeding to the next phase.

---

## Testing Strategy

### Unit Tests:

- Formatter round trip for every variant through `read_note`, HTML escaping, invalid combinations.
- Duplicate detection: sentence, key phrase vs key phrase, key phrase vs word card, within one call.
- Audio naming, reuse, limit, dry run, failure modes with a fake TTS; real client against a local stub.
- Stats fields with synthetic revlog rows.

### Integration Tests:

- Real `anki.syncserver`: media guard refusal and file survival on another client, first media sync and marker, media upload from a writing session, read without sync back, file lock.
- MCP adapter: exact tool set, annotations, error codes of the new tools.

### Manual Testing Steps:

1. Local stack: one card of each variant via MCP Inspector, check in desktop Anki.
2. Local stack with a real key: `record_audio` dry run and one real recording; play it.
3. Server: one-off media download, then the phone flow "dodaj karty do Anki".

## Performance Considerations

- `find_similar` scans every note in scope per card; with 50 cards per call and a few thousand notes this is acceptable, but it runs under the lock.
- TTS calls are sequential (within every plan's concurrency limit); the per-call limit bounds both cost and lock time.
- The first media download is the heaviest operation; it runs once, outside tool calls, and its memory is measured in phase 5.

## Migration Notes

- Existing deployments need the one-off media download after upgrading to this version; until then writing tools add notes and audio files but report media `skipped_not_initialised`, and the files sync after the download.
- Old recordings are reused only when voice, model and speed match the earlier tool's exact strings; otherwise they keep working and new cards get new names.
- Rollback is deploying the previous SHA; notes added meanwhile stay (they are ordinary notes in the collection), and dirty media files sync on the next media sync of a version that has one.

## References

- Research: `context/changes/m5-write-tools-audio/research.md`
- Source of truth: `context/2026-12-04-anki-bridge-plan.md` (phase 6, collection model, tool contracts, `week_stats`/`today_status` rules)
- Reader: `mcp/anki_bridge/cards.py:129-212`; `find_similar`: `mcp/anki_bridge/similar.py:45-77`
- Working copy: `mcp/anki_bridge/collection.py:79-150`
- Stats: `mcp/anki_bridge/stats.py:94-199`
- Previous change: `context/archive/2026-12-07-m2-mcp-readonly/plan.md`

## Progress

> Convention: `- [ ]` pending, `- [x]` done. Append ` — <commit sha>` when a step lands. Do not rename step titles. See `references/progress-format.md`.

### Phase 1: Sync and media guard

#### Automated

- [x] 1.1 All tests pass: `scripts/test.sh` — c0d0dd7
- [x] 1.2 The media-deletion case is refused and the file survives on another client: `scripts/test.sh tests/test_collection_sync.py -k media` — c0d0dd7
- [x] 1.3 A read with the sync server stopped after the first sync succeeds: `scripts/test.sh tests/test_collection_sync.py -k read` — c0d0dd7

#### Manual

- [x] 1.4 Against the local stack, the one-off media command downloads the media and `sync_now` then reports media `synced`
- [x] 1.5 Local rehearsal at real media size finishes under the production memory limit (duration and peak memory noted privately)

### Phase 2: Card writer and write tools

#### Automated

- [x] 2.1 All tests pass: `scripts/test.sh` — ceedb2c
- [x] 2.2 Every variant reads back: `scripts/test.sh tests/test_writes.py -k round_trip` — ceedb2c
- [x] 2.3 Exact tool set, no delete: `scripts/test.sh tests/test_server.py -k exposed` — ceedb2c

#### Manual

- [x] 2.4 Through MCP Inspector, one card of each variant shows correctly formatted in the `test` profile after a sync

### Phase 3: Audio

#### Automated

- [x] 3.1 All tests pass: `scripts/test.sh` — 8ae33e9
- [x] 3.2 Limit and dry run: `scripts/test.sh tests/test_audio.py -k "limit or dry_run"` — 8ae33e9

#### Manual

- [x] 3.3 With a real API key, a `record_audio` dry run and one real recording produce an `el_<hash>.mp3` that plays in the `test` profile
- [x] 3.4 `eleven_v4` accepts `voice_settings.speed` in the body (or the deviation is recorded)

### Phase 4: Deferred stats fields

#### Automated

- [x] 4.1 All tests pass: `scripts/test.sh` — a81d66d
- [x] 4.2 Stats tests: `scripts/test.sh tests/test_stats.py` — a81d66d

#### Manual

- [x] 4.3 `week_stats` and `today_status` on a local copy of a real collection give plausible `mature`, `by_deck` and `forecast` values — checked on the deployed server's real collection instead of a local copy (2026-12-13): `by_deck` and `by_note_type` add up to the week's reviews, `mature` grows over the week, `forecast` covers 7 days

### Phase 5: Deploy and end-to-end check

#### Automated

- [x] 5.1 CI is green on the pull request and on `main` after the merge — 02f5c2a
- [x] 5.2 All tests pass: `scripts/test.sh` — 02f5c2a

#### Manual

- [x] 5.3 The first media download finishes on the server within the memory limit and `sync_now` then reports media `synced` — 2026-12-13, well under the limit (numbers noted privately)
- [x] 5.4 "dodaj karty do Anki" from the phone adds cards of both note types, skips a known duplicate, and the cards play audio after the next sync — 2026-12-13: 7 cards (3 basic, 4 cloze) added and recorded, a known phrase skipped, audio plays on the phone and on desktop
- [x] 5.5 `record_audio` stops at its per-call limit and reports `remaining` — 2026-12-14: one call with 13 note ids recorded 10 and reported `remaining` 3 (the files existed already, so nothing was sent to the API)
- [x] 5.6 A typical `add_cards` batch with audio finishes within the connector's timeout (duration noted, limit lowered if needed) — 7 recordings in about 9 s (about 1.3 s each), the whole call well under the timeout; `MAX_AUDIO_PER_CALL` stays at 10
- [x] 5.7 A read still answers when the sync back would have failed (or the automated test is accepted for it) — the automated test (1.3) is accepted for it
