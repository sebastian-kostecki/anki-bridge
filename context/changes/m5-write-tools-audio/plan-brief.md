# Write tools and audio (plan phase 6) — Plan Brief

> Full plan: `context/changes/m5-write-tools-audio/plan.md`
> Research: `context/changes/m5-write-tools-audio/research.md`

## What & Why

Phase 6 of the anki-bridge plan: the first tools that change the collection. After a voice conversation, Claude must be able to add cards straight to Anki (formatted, duplicates skipped, ElevenLabs audio attached), fix, suspend and tag notes, without file imports or a desktop running. The stats fields deferred from phase 2 complete `week_stats` and `today_status`.

## Starting Point

The MCP server has seven read tools; nothing writes and media is never synced. Every call syncs before and after under a thread lock, so a failed second sync can turn a successful read into an error. A reader (`read_note`) defines how every card shape is read; no writer exists.

## Desired End State

`add_cards` writes five basic back variants and cloze notes that read back identically, skips known duplicates and records audio by default. `update_note`, `suspend`/`unsuspend`, `add_tags`/`remove_tags` and `record_audio` work per contract, with no delete anywhere. Media syncs only from writers, after a one-off first download, behind a guard against deleting files. A read that changed nothing does not sync back, so it cannot fail after it succeeded. On the phone, "dodaj karty do Anki" adds cards that play audio after the next sync.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) | Source |
| --- | --- | --- | --- |
| Key phrase + note | Fifth back variant `…<small><b>key</b> = meaning</small><br><small>note</small>` | A key phrase together with a note (e.g. "zamiast: …") is a common input. | Research + Plan |
| Duplicate reach | Key phrase compared with every note's `en` (word cards and key phrases one pool), plus `find_similar`, plus earlier cards of the same call | One phrase is practised on one card, matching `daily_phrases`. | Plan |
| Unknown deck | `validation_error`; deck must exist under `PARENT_DECK` | A typo cannot create decks; decks are made on the desktop. | Plan |
| First media download | One-off `python -m anki_bridge.media_sync` in a separate `docker compose run` container (own memory limit), rehearsed locally at real size first; tools media-sync only after it, and only when they wrote media (plus `sync_now`) | The long download never hits a connector timeout. | Plan |
| Media guard | Refuse media sync when `collection.media.db2` lists a file missing from the folder; checked before writing | A media sync from such a copy deletes files on every device. | Research |
| Audio failure / limit | Notes stay; record up to `MAX_AUDIO_PER_CALL`; report `audio:{recorded, failed, remaining}` | No lost work; `record_audio` fills the rest. | Plan |
| Read sync-back | Skip when nothing changed (`mod = ls`) | A read can no longer fail after it succeeded. | Research + Plan |
| ElevenLabs | `eleven_v4`, plain `urllib`, `el_<sha1>` names from voice, model, speed, text | Stable for words and sentences; no new dependency; old files reused when values match. | Research (owner) |
| Cross-process lock | `flock` on a lock file next to the thread lock; tool calls time out with `busy`, media sync polling has a deadline | The one-off command and tool calls never open the collection together, and no call runs after the connector gave up. | Plan + review |
| `update_note` safety | Raw values, but the note must still read to non-empty `en`/`pl`; never touches the audio file field; `audio_outdated` also when the English changes without `audio` | Stops a fix from breaking a card or leaving stale audio unnoticed. | Plan + review |
| Deploy | Last, manual phase of this change | The phase's acceptance is the phone flow on the real server. | Plan |

## Scope

**In scope:** write tools and their MCP adapter; card formatter; duplicate checks; media guard, media sync, one-off first-download command; ElevenLabs audio and `record_audio`; deferred stats fields and `today_status(days)`; settings, compose, examples; `docs/operations.md` media section; bridge plan update; deploy and phone check.

**Out of scope:** delete tools, deck creation, note type or deck option changes; media sync from reads or at startup; `col.media.check()`; ElevenLabs SDK; other TTS models for long texts; README and the rest of `docs/operations.md` (phase 7); deployment monitoring.

## Architecture / Approach

Plain modules stay transport-agnostic: the formatter sits next to the reader in `cards.py`, tool logic in a new `writes.py`, ElevenLabs and naming in a new `audio.py`, the media guard and sync in `collection.py`; `server.py` only adapts and injects the TTS client. A writing session: sync → guard → work → sync back → guard → media sync → wait for it → close.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Sync and media guard | No sync-back after unchanged reads, file lock, guarded media sync, one-off command | Media deletion if the guard is wrong |
| 2. Card writer and write tools | Five basic variants + cloze, `add_cards` (no audio), `update_note`, suspend, tags | Writer and reader drifting apart |
| 3. Audio | `audio.py`, `record_audio`, audio in `add_cards` | Cost and lock time; `eleven_v4` and `speed` |
| 4. Deferred stats fields | `minutes_per_day`, `mature`, `by_deck`, `by_note_type`, `studied`, `forecast`, `days` | `mature` from the review log at past moments |
| 5. Deploy and end-to-end | Real server, first media download, phone check | Connector timeout; memory of the first download |

**Prerequisites:** backups and monitoring of the deployment green (done); an ElevenLabs key and voice id; the earlier tool's voice/model/speed strings if old recordings should be reused.
**Estimated effort:** ~3-4 sessions across 5 phases.

## Open Risks & Assumptions

- The connector's tool-call timeout is unknown; a batch with 30 recordings may exceed it, so the limit may have to go down.
- Memory of the first media download inside the 384 MB limit is unmeasured; a local rehearsal at real size (phase 1) measures it before production, and it runs in its own container.
- `eleven_v4` is assumed to accept (and ignore) `voice_settings.speed`; checked in phase 3.

## Success Criteria (Summary)

- From the phone, "dodaj karty do Anki" adds cards of both note types, skips a known duplicate, and they play audio after the next sync.
- No path deletes media or notes; a damaged media folder stops media sync instead.
- `week_stats` and `today_status` return every contract field.
