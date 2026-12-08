---
change_id: m2-mcp-readonly
title: Finish, verify and commit the read-only MCP server (phase 2)
status: archived
created: 2026-12-07
updated: 2026-12-08
archived_at: 2026-12-08T07:24:40Z
---

## Notes

Scope: Phase 2 of context/2026-12-04-anki-bridge-plan.md (MCP server, read-only, locally). Much of mcp/ already exists uncommitted; the change covers finishing, verifying and committing Phase 2.

Also commit `context/2026-12-04-anki-bridge-plan.md` as part of this change (it is not in git yet and already points here). Keep the plan generic: deployment-specific choices stay out of this repo.

Scope set on 2026-12-07 (after a plan audit):

- In: `today_status` (without `forecast` and `studied`), the passive group in `daily_phrases`, `search_notes` `total`, `week_stats` `ratings`, `minutes`, young/mature retention, `hard`, `failed_this_week`.
- Moved to phase 6: `week_stats` `minutes_per_day`, `mature`, `by_deck`, `by_note_type`; `today_status` `forecast` and `studied`.
- New: on "full sync required" the working copy is downloaded again when it holds nothing unsynced; otherwise `full_sync_required` as before.

`daily_phrases` rules revised on 2026-12-07, during the phase 5 checks. On a real collection, failed items crowded out the fresh ones. The list exists to move phrases known from cards into active use, so the rules change before phase 2 closes:

- Places for `n=8`: 4 passive, 2 fresh, at most 2 failed. Places a group cannot fill go to the next group.
- failed: failed in the last 7 days **and** the last answer was not Again (the phrase is coming back). Phrases still being relearned stay with Anki.
- fresh: interval from 7 to 20 days (under `MATURE_IVL`), not failed in the last 7 days.
- Notes that read as a whole sentence (no key phrase) are never candidates. Sentence cards with a key phrase still give their key phrase.
- Smaller: duplicate matching also ignores a leading "be".
- Settled in planning: the counts and the 7-day bound are config keys (`PASSIVE_N`, `FRESH_N`, `FAILED_N`, `FRESH_MIN_IVL`); spare places go to passive, then fresh, never to failed beyond its count; the 5-of-8 expression swap stays inside a group.
- Dropped: leaving out yesterday's proposals (the seeded order already changes daily; the caller owns `exclude`).

Phase 6 manual checks, run on 2026-12-07:

- 6.3: a request without a token got 401. Login and all seven tools were checked with a scripted FastMCP client over HTTP, not with MCP Inspector.
- 6.4: checked in Claude Code (`daily_phrases`, `today_status`).
- 6.5: checked on a throwaway sync server with the built images and a synthetic collection; the desktop side was simulated with the `anki` library and the tool was called in process. Desktop Anki was not used.
- 6.6: `preview.py` on a temporary copy of the local stack's working copy; the list was accepted.

Known limit, left as is: a key phrase that itself ends like a sentence is left out of `daily_phrases` by the no-sentences rule, although the plan assumed key phrases are never sentences.
