---
change_id: m5-followups-f6-f10
title: M5 follow-ups F6, F10 (add_cards duplicate pool once per call, missing tests)
status: archived
created: 2026-12-14
updated: 2026-12-14
archived_at: 2026-12-14T12:56:48Z
---

## Notes

Change in the bridge repo: put it in bridge/context/changes/m5-followups-f6-f10/ (cwd is the umbrella; read bridge/CLAUDE.md and bridge/context/2026-12-04-anki-bridge-plan.md first, bridge rules win).

Scope: the last two review follow-ups from bridge/context/archive/2026-12-14-m5-write-tools-audio/follow-ups/review-fixes.md. Findings with detail and locations: reviews/impl-review.md in the same folder. F5, F7, F8, F9 are done (bridge/context/archive/2026-12-14-m5-review-fixes/): check its tests first and do not duplicate what it already covers.

- F6: add_cards re-reads every note in scope for each new card (measured in the review: 50 cards took 16 s at 3,000 notes and 45 s at 8,000, under the lock). Build the duplicate comparison pool once per call and append accepted cards to it, so duplicates inside one batch are still skipped. Results must stay identical: same added/skipped, same similar_to ids and scores. Add a test that proves a duplicate within one batch is skipped, and a rough timing check only if it is stable in CI (otherwise note the numbers in the plan, measured locally on a synthetic collection).
- F10: one test each for behaviour that can break with all tests green today:
  1. the `timeout` media outcome
  2. the guard refusing an unreadable media database
  3. the filtered-deck refusal
  4. using the file name returned by write_data (not the requested one)
  5. `python -m anki_bridge.media_sync`
  Each test must fail when the behaviour is broken: show that by breaking it on purpose once (deliberate-break check), then restore.

Out of scope: any change to tool contracts, docs beyond the plan's status line and the archived review-fixes.md ticks, anything outside mcp/.

Constraints: public repo, no personal data or deployment details, no dates or windows of the real deployment in any bridge file; synthetic test data only. One branch m5-followups-f6-f10, PR, merge after /10x-impl-review, CI green. F10 is tests only and needs no deploy. F6 changes runtime code: deploy with scripts/deploy.sh <full merge SHA> in the window set by the private deployment plan; after deploy a normal add_cards batch from the phone behaves as before. Then tick F6 and F10 in the archived review-fixes.md, note the change in the plan status, archive the change. Budget: one evening.
