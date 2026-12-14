---
change_id: m5-write-tools-audio
title: Write tools and audio (plan phase 6)
status: archived
created: 2026-12-11
updated: 2026-12-14
archived_at: 2026-12-14T07:06:30Z
---

## Notes

Scope: plan phase 6, "Write tools and audio" (`context/2026-12-04-anki-bridge-plan.md`): `add_cards` with the duplicate check, `update_note`, `suspend`/`unsuspend`, `add_tags`/`remove_tags`, media sync with a guard against deleting media, `record_audio` (ElevenLabs), and the `week_stats` / `today_status` fields deferred from phase 2. The plan's open question on whether read tools still sync back after the read is part of it.

These are the first tools that change a real collection: they are deployed only after the collection has moved to the server (phases 4-5) and the deployment's backups and monitoring work.

Deviation from the plan (owner decision, 2026-12-11): a recording batch also stops on an unknown voice (HTTP 404) and when ElevenLabs does not answer, not only on 401 and 402.

Manual row 1.5 was accepted with a synthetic media set about 3.5 times the size of the real one.

Deployed 2026-12-13. Row 4.3 was checked on the deployed server's real collection instead of a local copy; row 5.7 is accepted by the automated test (1.3). Row 5.5 (the per-call limit) was checked on 2026-12-14 with one call on 13 already recorded notes.

The review follow-ups F5-F10 (`follow-ups/review-fixes.md`) are still open and go to a later change.
