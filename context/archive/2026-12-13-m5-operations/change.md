---
change_id: m5-operations
title: Operations (plan phase 7)
status: archived
created: 2026-12-13
updated: 2026-12-13
archived_at: 2026-12-13T13:35:07Z
---

## Notes

Scope: plan phase 7, "Operations" (`context/2026-12-04-anki-bridge-plan.md`): the three checkboxes and its "Done when" (a restore of a dump into a throwaway sync server lets the `test` profile sync from it). Target: done by 2026-12-17; budget one evening.

What exists and is not redone:

- `/health` answers 200 only when the sync server answers, otherwise 503 (covered by a test); `scripts/smoke.sh` checks `/health` 200 and `POST /mcp` without a token 401. Probably only the expected statuses need documenting.
- A restore of a real backup has been tested on the real deployment, outside this repo. What this repo lacks is a general, repeatable proof on synthetic data.
- Phase 6 is deployed; the open change `m5-write-tools-audio` waits for its row 5.5 and is not touched here.

To do:

1. The proof for "Done when": a dump made by `scripts/dump-collection.sh` restored into a throwaway sync server, and a new client (the `test` profile) syncs from it. Synthetic data only. Options: extend `scripts/smoke.sh`, which already makes a dump, or add a pytest test on the `sync_server` fixture; compare them in the research (cost, CI time, what they really prove) and recommend one.
2. `docs/operations.md`: backup (dump), restore, upgrade (`deploy.sh <full SHA>`, rollback = the previous SHA) and the expected statuses for monitoring. In general terms only ("the server", "the reverse proxy"): no hosts, deployment paths, schedules or names of the real deployment's backup tools.
3. After implementation and review: tick the phase 7 checkboxes and update the plan's status line. (The umbrella's roadmap is updated in a separate commit there.)

Flow: branch `m5-operations`, merged to `main` after review. Nothing is deployed to the server: this change is docs and tests. No new documents beyond what phase 7 needs.
