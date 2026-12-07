---
change_id: m2-mcp-readonly
title: Finish, verify and commit the read-only MCP server (phase 2)
status: implementing
created: 2026-12-07
updated: 2026-12-07
archived_at: null
---

## Notes

Scope: Phase 2 of context/2026-12-04-anki-bridge-plan.md (MCP server, read-only, locally) = umbrella roadmap milestone M2. Much of mcp/ already exists uncommitted; the change covers finishing, verifying and committing Phase 2.

Also commit `context/2026-12-04-anki-bridge-plan.md` as part of this change (it is not in git yet and already points here). Keep the plan generic: deployment-specific choices stay out of this repo.

Scope set on 2026-12-07 (after the umbrella's plan audit):

- In: `today_status` (without `forecast` and `studied`), the passive group in `daily_phrases`, `search_notes` `total`, `week_stats` `ratings`, `minutes`, young/mature retention, `hard`, `failed_this_week`.
- Moved to phase 6: `week_stats` `minutes_per_day`, `mature`, `by_deck`, `by_note_type`; `today_status` `forecast` and `studied`.
- New: on "full sync required" the working copy is downloaded again when it holds nothing unsynced; otherwise `full_sync_required` as before.
