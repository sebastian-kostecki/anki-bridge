---
change_id: m5-review-fixes
title: M5 review fixes F5, F7, F8, F9 (record_audio safety, selection, cloze escaping)
status: archived
created: 2026-12-14
updated: 2026-12-14
archived_at: 2026-12-14T09:30:21Z
---

## Notes

Change in the bridge repo: put it in bridge/context/changes/m5-review-fixes/ (cwd is the umbrella; read bridge/CLAUDE.md and bridge/context/2026-12-04-anki-bridge-plan.md first, bridge rules win).

Scope: review follow-ups F5, F7, F8, F9 from bridge/context/archive/2026-12-14-m5-write-tools-audio/follow-ups/review-fixes.md. Findings with detail and locations: reviews/impl-review.md in the same folder.

- F5: mark record_audio destructive (destructiveHint) and refuse to replace an audio file field that holds anything but el_ references. The finding also says update_note can replace a field holding [sound:] or <img> with plain text: decide in the plan whether that is in scope and ask me.
- F7: leave notes without audio text out of the default record_audio selection, so remaining can reach 0; put notes that failed last so they do not block the rest. Keep the documented contract of remaining/skipped consistent (server.py docstring, plan's tool table).
- F8: always HTML-escape cloze text, as basic cards do; a card written by add_cards must still read back to the same en/pl/wrong.
- F9: fail a note whose audio text exceeds a length cap without calling the API (reuse the existing 500-character limit unless research says otherwise); remove a media file whose write failed, so a truncated file is never reused.

Out of scope: F6, F10 (except tests that these fixes need), anything outside mcp/ and the plan docs.

Constraints: public repo, no personal data or deployment details; synthetic test data only; one branch m5-review-fixes, PR, merge after /10x-impl-review. Deploy after merge with scripts/deploy.sh <full SHA> in the window set by the private deployment plan. Manual checks after deploy: a record_audio dry_run on the default selection reports remaining that can reach 0; tick the follow-ups in the archived review-fixes.md and note the new change in the plan status. Budget: one evening.
