# Finish phase 2 (read-only MCP server): Plan Brief

> Full plan: `context/changes/m2-mcp-readonly/plan.md`
> Research: `context/changes/m2-mcp-readonly/research.md`

## What & Why

Finish, verify and commit the read-only MCP server. Its tools lag behind the contracts in `context/2026-12-04-anki-bridge-plan.md`, and one schema change on the desktop currently stops it until someone wipes its working copy.

## Starting Point

Server, auth, sync wrapper and six tools exist and 84 tests pass. Missing: `today_status`, the passive group, key-phrase and cloze reading, several `week_stats` fields, `search_notes` `total` and the safe re-download.

## Desired End State

All seven phase 2 tools match their contracts, cloze notes are read correctly everywhere, and the working copy downloads itself again when that loses nothing. Checked with MCP Inspector, Claude Code and a local copy of a real collection.

## Key Decisions Made

| Decision | Choice | Why | Source |
| --- | --- | --- | --- |
| When to download again | On `FULL_SYNC` or `FULL_DOWNLOAD` with nothing unsynced | A desktop schema change asks for `FULL_SYNC` | Research |
| Emptied server (`FULL_UPLOAD`) | Fail, `full_sync_required` | An empty server may mean data loss; the copy is a spare | Plan |
| Note types in `daily_phrases` | Only `NOTE_TYPE`; preview shows what is skipped | Matches the contract and checks it on real data | Plan |
| `find_similar` on cloze notes | Fix now | Small once the reading functions exist | Plan |
| `hard` for multi-card notes | The worst card's lapses | Same unit as the `HARD_LAPSES` threshold | Plan |
| `today_status.last_review` | Any card of the parent deck, suspended included | It tells when a device last synced | Plan |
| Key phrase vs sentence | Separate functions | Duplicate detection must keep comparing sentences | Research |
| `daily_phrases` places | 4 passive, 2 fresh, at most 2 failed (config keys) | On a real collection failed items crowded out fresh ones | Real-collection check |
| Failed and fresh | Failed only when the newest answer is not Again; fresh from 7 days to under `MATURE_IVL` | The list is for phrases ready to use, not ones being relearned | Real-collection check |
| Spare places | Passive, then fresh; failed never above its count | Keeps the list on known-but-unused phrases | Plan |
| Whole sentences | Never candidates | A sentence cannot be woven into a conversation as a phrase | Real-collection check |
| 5-of-8 expressions | Swap only inside a group | Keeps the places per group exact | Plan |

Smaller choices: no `days` input on `today_status` until `forecast` exists; a cloze note with no audio text reads as its sentence without markers; a missing `NOTE_TYPE` is an error; suspended cards do not make a note `hard`; duplicate matching ignores a leading "be"; yesterday's proposals are not excluded (the order changes daily).

## Scope

**In scope:** new config keys, card reading, `daily_phrases` rules and places per group, `week_stats` additions, `today_status`, `search_notes` `total`, re-download rule, document updates, manual checks.

**Out of scope:** phase 6 fields and write tools, audio, images and CI, tracking unsynced media.

## Architecture / Approach

Logic stays in the core modules (`cards`, `phrases`, `similar`, `stats`, `collection`); `server.py` stays a thin adapter. Reading comes first because the phrase and statistics tools depend on it. Tests run on synthetic collections and a real local sync server.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Config and card reading | New keys, key phrase / cloze / `wrong`, `find_similar`, `total` | Real cards written differently from the four back variants |
| 2. `daily_phrases` | Note type filter, passive group, `why`, separators | The swap rule has many edge cases |
| 3. Statistics | `week_stats` fields, `today_status` | Day boundaries and buried cards |
| 4. Re-download | Safe full-download guard | Wrong branch would overwrite unsynced work |
| 5. Places per group in `daily_phrases` | 4/2/2 places, failed and fresh conditions, no sentences, "be" duplicates | Rewritten selection tests must still cover the old edge cases |
| 6. Documents and verification | Updated design plan, "done when" checks | Needs your OAuth app, test profile and collection copy |

**Prerequisites:** `uv` and Docker; for phase 6 a filled `.env`, the desktop test profile and a copy of the collection.
**Estimated effort:** about 4 sessions across 6 phases.

## Open Risks & Assumptions

- Whether the real collection has tagged notes of other note types is unknown until phase 6.
- The state of the working copy after a sync interrupted half-way was not tested.
- The unbury done by the deck counts was observed to stay local with the pinned `anki`; a version upgrade could change that, and the phase 3 test would show it.

## Success Criteria (Summary)

- Today's phrases from a real collection read well, with key phrases and passive items.
- A schema change on the desktop needs no action on the server.
- No tool works without a valid token.
