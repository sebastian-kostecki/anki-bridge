---
date: 2026-12-11T07:41:48+01:00
researcher: Claude (Opus 5.5)
git_commit: 062f5e9fa8a4937e4d5761eb8fc04183462decddc5317a99ae790d3b98cafa47
branch: m5-write-tools-audio
repository: anki-bridge
topic: "Plan phase 6: write tools, media sync and audio, deferred stats fields"
tags: [research, add_cards, media-sync, record_audio, elevenlabs, week_stats, today_status, collection]
status: complete
last_updated: 2026-12-11
last_updated_by: Claude (Opus 5.5)
last_updated_note: "Owner decision: eleven_v4 is the model for cards; open question 8 and the ElevenLabs findings updated."
---

# Research: plan phase 6 (write tools and audio)

**Date**: 2026-12-11T07:41:48+01:00
**Researcher**: Claude (Opus 5.5)
**Git Commit**: 062f5e9 (`main`, branch `m5-write-tools-audio` created from it, nothing committed yet)
**Branch**: m5-write-tools-audio
**Repository**: anki-bridge

## Research Question

What does phase 6 of `context/2026-12-04-anki-bridge-plan.md` ("Write tools and audio") need from the current code and from the pinned `anki` package (26.09.5) and the ElevenLabs API: `add_cards` with the duplicate check, `update_note`, `suspend`/`unsuspend`, `add_tags`/`remove_tags`, media sync with a guard, `record_audio`, the `week_stats`/`today_status` fields deferred from phase 2, and the open question whether read tools still sync back after the read? Which contract gaps must the plan settle first?

## Summary

- **Nothing writes yet.** `cards.py` only parses HTML; no formatter exists (`cards.py:179-212`). The reading rules an `add_cards` formatter must satisfy are all in `read_note` and its helpers, so a round-trip test (write, then `read_note`) can pin every variant.
- **The pylib calls for writes are plain and checked**: `new_note`/`add_note`, `update_note`, `sched.suspend_notes`/`unsuspend_cards`, `tags.bulk_add`/`bulk_remove`, `media.write_data`. Each of the collection writes tried made `mod = ls` false, and a normal sync made it true again, so the existing "nothing unsynced" test in `collection.py:47-50` stays valid for the new writes.
- **Media sync is the risky part, and the plan's guard is needed.** In 26.09.5 a media sync from a copy whose media database lists a file that is missing from the folder uploads a deletion, and other devices then delete the file (observed against a local sync server). The guard can be a read-only comparison of `collection.media.db2` (`media` table, `csum is not null`) with `collection.media/`. `col.media.check()` is not a substitute.
- **Media sync has no upload-only mode.** A copy that never synced media downloads the whole media set on its first media sync; hand-editing `meta.lastUsn` failed and reset the database. The `mcp-data` volume must therefore hold every media file, and the first media sync can be long.
- **Media sync runs in the background, and `col.close()` aborts it.** The wrapper must poll `media_sync_status()` until it is inactive before closing, or new mp3 files stay unsynced until the next media sync.
- **ElevenLabs:** one `POST /v1/text-to-speech/{voice_id}` per note, with `xi-api-key`; plain HTTP is enough (the SDK pulls pydantic, requests, websockets). **Owner decision: cards use `eleven_v4`**, which is the most stable for single words and sentences; longer texts may use another model later. `eleven_v4` ignores `speed` (0.7-1.2, honoured by `eleven_multilingual_v2` and `eleven_flash_v2_5`), so the speed setting only feeds the file-name hash. Because the name hashes voice, model, speed and text, old recordings are reused only when all four values and their string forms match the old tool.
- **Deferred stats fields have clear homes in `stats.py`**; the due forecast should come from the stats backend (`col._backend.graphs(...).future_due`), not hand-written SQL.
- **Contract gaps** for the plan (details in Open Questions): a sentence card with both a key phrase and a note, duplicates inside one `add_cards` call, unknown decks, partial failure of audio after notes are added, where the first full media download happens, how long one call may hold the lock, and the sync-back after reads.

## Detailed Findings

### Reading module and what a formatter must produce

- `read_note(note, settings)` (`mcp/anki_bridge/cards.py:179`) is the single reader. A note is cloze when its note type name equals `settings.cloze_note_type` (`cards.py:181`); any other type is read as basic. `settings.note_type` is used only by `phrases.py` (`:81,86,111`), not by the reader.
- Basic notes: a key phrase is `<small><b>phrase</b> = meaning</small>`, with text after the bold part starting with `=` (`_key_phrase`, `cards.py:156-170`). Without one, `en` is the first `<b>`/`<strong>` span (`english_phrase`, `cards.py:129-139`) and `pl` is the first non-empty line of the front outside `<small>`, without `(…)`/`[…]` groups (`native_meaning`, `cards.py:142-150`). So a front of `native<br><small …>{FRONT_PROMPT}</small><br><span …>(hint)</span>` reads back as `native` only if the hint stays bracketed on its own line.
- `wrong` is the first `<s>`/`<strike>`/`<del>` span (`_STRUCK_TAGS`, `cards.py:25`, read at `:198`); `WRONG_LABEL` must stay outside the `<s>` element.
- Cloze notes: `en` is the audio text field, else the cloze field without `{{c1::…}}` (`_CLOZE`, `cards.py:29`, private); `pl` is the hint field (`cards.py:181-189`).
- `normalize_phrase` (`cards.py:203`) is public and pure (NFKC, casefold, apostrophes dropped, non-word runs to spaces, leading "to ", then "be "); `daily_phrases` uses it (`phrases.py:213,216`). It fits the key-phrase duplicate check.
- `find_similar(col, settings, text, native=None, threshold=None)` (`similar.py:45`) works on plain strings, so it can run before a note exists. For basic notes it compares `english_phrase(back)`, deliberately not the key phrase (`similar.py:72`), and reads cloze notes through `read_note` (`similar.py:68-70`). A cloze candidate must be stripped of `{{c1::…}}` by the caller. Each call scans every note in scope (`similar.py:65`), so a batch of N cards is N full scans while the lock is held.
- `FRONT_PROMPT`, `WRONG_LABEL`, `MAX_AUDIO_PER_CALL` and all ElevenLabs settings exist nowhere in `mcp/`, the compose file or the examples. A new setting touches `Settings` (`config.py:71-103`), `_MODEL_KEYS` (`config.py:18-37`) or the server variables (`config.py:146-157`), the `environment:` list of `anki-mcp` (`docker-compose.yml:65-94`) and `.env.example`/`config.example.yaml`. The API key needs `repr=False` like the other secrets.
- `anki-mcp` already has an outbound network for GitHub OAuth (`docker-compose.yml`, `networks: outbound`), so ElevenLabs is reachable without a compose change.

### Collection writes in anki 26.09.5

Line anchors are in `mcp/.venv/lib/python3.13/site-packages/anki/`; behaviour was checked on throwaway collections and a throwaway local sync server.

- Note type and deck lookups return `None` without changing anything: `col.models.by_name` (`models.py:177`), `col.decks.id_for_name` (`decks.py:149`). `col.decks.id(name, create=True)` (`decks.py:120`) would create a deck.
- `col.new_note(notetype)` (`collection.py:535`), fields by name, `note.tags = [...]`, then `col.add_note(note, deck_id)` (`collection.py:538`) sets `note.id` and returns `OpChangesWithCount`.
- `col.update_note(note)` (`collection.py:514`) returns `OpChanges`.
- `col.sched.suspend_notes(nids)` (`scheduler/base.py:158`) returns a count of cards changed (0 for already suspended). There is no `unsuspend_notes`; `unsuspend_cards(cids)` (`scheduler/base.py:140`) returns `OpChanges` without a count, with card ids from `col.card_ids_of_note` (`collection.py:572`). The tool contract says "counts", so unsuspend has to count itself (e.g. suspended cards before the call).
- `col.tags.bulk_add(nids, "t1 t2")` / `bulk_remove` (`tags.py:63,67`) take space-separated tags and count notes changed.
- After `add_note`, `update_note`, `bulk_add` and the suspend calls, `mod = ls` was false; after a normal `sync_collection` it was true again. `write_data` did not change `mod`.

### Media

- Layout: `collection.media/` next to `collection.anki2`, created when the collection opens (`media.py:51-52`); `collection.media.db2` beside them, created on the first media operation (a full download does not create it) (`media.py:23-26`). Schema: `media(fname primary key, csum /* null = deleted */, mtime, dirty)`, `meta(dirMod, lastUsn)`.
- `col.media.write_data(name, data)` (`media.py:97`) returns the final name: the same name with the same content returns it unchanged; with different content it is renamed `name-<sha1>.ext`. The field must use the returned name.
- `sync_collection(auth, sync_media=True)` (`collection.py:1164`) and `sync_media(auth)` (`collection.py:1167`) start media sync in the background. Completion and errors come from polling `media_sync_status()` (`collection.py:1173`), which raises the error once (seen: `SyncError` kind `AUTH`, kind `OTHER`).
- `col.close()` during a media sync aborted it (40 queued files stayed `dirty`, nothing uploaded; the next sync picked them up).
- **Deletion risk confirmed:** with a file removed from `collection.media/` while still listed in the media database, a media sync reported one removal upward and another client deleted the file on its next sync. `col.media.check()` (`media.py:180`) does not detect this case (its `missing` means "referenced by notes, not on disk"), it made `mod = ls` false, and upstream it can rename files and edit notes; it is not a guard.
- **Guard that worked in the test:** read `select fname from media where csum is not null` from `collection.media.db2` (read-only) and compare with the folder; no database file means nothing can be deleted.
- First media sync of a copy that never synced media downloads every file; there is no upload-only mode (setting `meta.lastUsn` by hand failed with `SyncError OTHER` and reset the database to `lastUsn=0`).
- The existing test `test_media_is_left_alone` (`mcp/tests/test_collection_sync.py:97`) and the module docstring (`collection.py:9-11`) state "media is never synced"; phase 6 replaces that rule with the guard, so both change deliberately.
- Not tested: whether `sync_collection(sync_media=True)` starts a media sync when it returns `FULL_*`, and the memory used by a large first media download inside the 384 MB limit.

### ElevenLabs

Sources: <https://elevenlabs.io/docs/api-reference/text-to-speech/convert>, <https://elevenlabs.io/docs/models>, <https://elevenlabs.io/docs/eleven-api/resources/errors>, <https://elevenlabs.io/docs/eleven-api/guides/how-to/text-to-speech/migrate-from-openai>, <https://pypi.org/project/elevenlabs/>.

- `POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}`, header `xi-api-key`, JSON body `text`, `model_id` (default `eleven_multilingual_v2`), `voice_settings.speed` (default 1.0, range 0.7-1.2); query `output_format` (default `mp3_44100_128`). The 200 response body is the audio bytes.
- Models: `eleven_multilingual_v2` and `eleven_flash_v2_5` honour `speed`; the migration guide says `eleven_v4` does not; `eleven_turbo_v2*` are deprecated. The model id is part of the file-name hash, so changing it changes every name.
- **Decision (owner, 2026-12-11): `eleven_v4` for cards.** It gives the most stable results on single words and short sentences, which is what cards hold. A longer text (e.g. a prepared speech of a few minutes) may suit another model better; that is outside phase 6 and would come as a separate setting or input, not by changing the card model, since that would change every file name. With `eleven_v4` the `speed` setting has no audible effect and stays only as part of the hash. `eleven_v4` takes up to 10k characters per request and is billed at the higher per-character rate (with v2 and v3, above Flash); its concurrency limit per plan was not found in the models table.
- Errors: 401 bad key, 402 `insufficient_credits`, 422/400 validation, 404 unknown voice, 429 rate or concurrency limit, 5xx. A live call with an invalid key returned 401 with `code: unauthorized`, which differs from the documented code, so handling should branch on the HTTP status.
- Concurrency limits per plan start at 2 parallel requests (Free, multilingual v2); sequential calls stay within every plan. Billing is per input character, also for regenerations, so reusing an existing `el_<hash>.mp3` saves money. `seed` is best effort and outside the hash, so it should stay unset or fixed.
- SDK `elevenlabs` 2.82.0 depends on httpx, pydantic, requests and websockets; one POST with `httpx` or `urllib` is lighter.

### Deferred stats fields

- `week_stats` (`stats.py:94-160`) is SQL on `revlog` (`answers()`, `stats.py:106-117`, selects `id, cid, ease, type, time, lastIvl`, ease 1-4) with day boundaries from `_day_starts` (`stats.py:34`) and `_rollover` (`stats.py:90`).
  - `minutes_per_day`: the per-day bisect loop (`stats.py:124-125`) summing `time`.
  - `by_deck`, `by_note_type`: need cid → current deck (`odid` or `did`) and cid → note type; `scope_cards` (`cards.py:224`) returns only `(cid, nid)`.
  - `mature{start,end}`: needs `revlog.ivl` (not selected today): the interval set by each card's last answer before the boundary, counted per not-suspended note.
- `today_status` (`stats.py:163-199`):
  - `studied`: answers in today's window; `new` = cards whose first answer is in the window, where the first answer is `min(id)` with `ease > 0 and type != 4` (rescheduling writes `type=4, ease=0` rows, checked).
  - `forecast`: `col._backend.graphs(search=..., days=N).future_due` returned `{3: 1, 5: 1}` for two cards due in 3 and 5 days; SQL on `due` mixes units by queue.
  - The `days` input changes the tool signature.
- Test fixtures write `revlog.ivl = 1` always (`mcp/tests/conftest.py:101`), so `mature` tests need an `ivl` parameter on `review()`.

### Server and tests

- `test_exactly_the_read_tools_are_exposed` (`mcp/tests/test_server.py:182-188`) compares the tool set exactly, asserts `today_status` has no input, and checks read-only hints. It is the only guard against extra tools (e.g. a delete tool); phase 6 must extend it rather than drop it, and the plan asks for a test of "the absence of delete operations".
- `session()` (`collection.py:79-88`) syncs before and after every tool; if the body raises, nothing syncs back. For read tools a failed second sync turns a successful read into `sync_failed`. After a read `mod = ls` holds (see "Historical Context"), so skipping the second sync when nothing changed would remove that failure without losing data.
- `sync_server` (`conftest.py:148`) runs a real `python -m anki.syncserver`; `Desktop` (`test_collection_sync.py:21`) already writes media and syncs it, so media tests can use real syncs.

## Code References

- `mcp/anki_bridge/cards.py:129-212` - reading rules a formatter must round-trip; `:203` `normalize_phrase`; `:224` `scope_cards`
- `mcp/anki_bridge/similar.py:45-77` - `find_similar`, basic notes compared on the bold sentence
- `mcp/anki_bridge/collection.py:9-11,47-50,79-88,122` - media rule, "nothing unsynced", session, `sync_media=False`
- `mcp/anki_bridge/stats.py:34,90,94-160,163-199` - day boundaries, `week_stats`, `today_status`
- `mcp/anki_bridge/config.py:18-37,71-103,146-157` - settings to extend
- `mcp/anki_bridge/errors.py:4-21` - `not_found`, `validation_error` already exist
- `mcp/anki_bridge/server.py:28,146` - read-only annotations; write tools need their own hints
- `mcp/tests/test_server.py:29-37,182-188` - exact tool set
- `mcp/tests/test_collection_sync.py:97` - media test to rewrite
- `docker-compose.yml:65-94` - `anki-mcp` environment list

## Architecture Insights

- Keep the transport-agnostic split: a `cards` writer (formatting and adding), an `audio` module (ElevenLabs and file naming) and the media guard in `collection`, with `server.py` only adapting. The plan's target layout already lists `audio.py`.
- One reader, one writer: every written variant should be tested by reading it back through `read_note`, which also keeps `daily_phrases`, `week_stats` and `find_similar` consistent with new cards.
- Write tools need different MCP annotations from the read tools (no `readOnlyHint`; `record_audio` is open-world because it calls ElevenLabs).

## Historical Context (from prior changes)

- `context/archive/2026-12-07-m2-mcp-readonly/research.md:85` - keep `find_similar` (sentence) and the key-phrase match as separate readings; still true (`similar.py:72`).
- `context/archive/2026-12-07-m2-mcp-readonly/research.md:124` - `find_similar` used to compare a cloze note's hint as English; now superseded: it reads cloze notes through `read_note` (`similar.py:68-70`).
- `context/archive/2026-12-07-m2-mcp-readonly/research.md:170-172` - `mod == ls` held after reads and syncs and broke after adding a note; "writes other than adding a note" and media were untested. Now partly answered: `update_note`, `bulk_add` and suspend also break it, `write_data` does not.
- `context/archive/2026-12-07-m2-mcp-readonly/plan.md:34,43` - `normalize_phrase` is meant for the `add_cards` duplicate check; tracking unsynced media in the full-sync guard was deferred to phase 6.
- `context/archive/2026-12-08-m3-images-deploy/plan.md:21-25` - server-side layout `<user>/media.db`, `<user>/media/`; the dump copies them; client media upload pattern in the tests.

## Related Research

- `context/archive/2026-12-07-m2-mcp-readonly/research.md`

## Open Questions

For `/10x-plan` to settle (recommendations in brackets are the researcher's, not decisions):

1. **Sentence card with a key phrase and a note.** A caller wants a sentence whose key phrase is a replacement word and a note naming the word it replaces. The four back variants (plan, "Collection model") have no shape for key + note. Add one (e.g. `<small><b>key</b> = meaning</small><br><small>note</small>`, checked by a read-back test), or reject the combination with `validation_error`? [add it]
2. **Duplicates inside one call.** Two cards in the same `add_cards` call with the same key phrase: compare each candidate also against the cards accepted earlier in the call. [yes]
3. **Unknown deck.** `deck` names a deck that does not exist: create it under `PARENT_DECK`, or `validation_error`? [error; decks are made on the desktop like note types]
4. **Audio after notes are added.** If ElevenLabs fails after the notes are written, keep the notes and report the failures (`record_audio` can fill them later), or roll back? [keep and report]
5. **First media download.** The first media sync downloads the whole media set. Do it inside the first write call, at startup, or through `sync_now`? And should read tools sync media at all? [media sync only in calls that wrote media, plus `sync_now`; document the first download in operations]
6. **Lock time.** `add_cards` with audio for up to `MAX_AUDIO_PER_CALL` notes is up to ~30 sequential TTS calls plus a media sync while the lock is held. The connector's tool-call timeout is unknown; measure, and lower the default limit if needed.
7. **Sync back after reads** (plan phase 6 item). Skip the second sync when `mod = ls`, so a read cannot fail after it succeeded? [yes; writes still sync back and report failure]
8. **ElevenLabs settings and old recordings.** Model decided: `eleven_v4` (see "ElevenLabs"). Still needed: the old tool's voice id, model id and speed in their exact string forms, so that `el_<hash>` names match existing files; if the old tool used a different model, its recordings are not reused (they keep working, new cards get new names). These values live with the user, not in this repo. Plan: `ELEVENLABS_MODEL` defaults to `eleven_v4`; whether `speed` is sent to the API at all (it is ignored by v4) is a plan detail.
9. **Unsuspend count.** `unsuspend_cards` returns no count; count suspended cards before the call to fill the "counts" in the contract.
10. **Media sync under `FULL_*`** and **memory during a large media download** were not tested; cover in the plan's verification.
