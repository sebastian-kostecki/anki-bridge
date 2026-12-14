# M5 follow-ups F6 and F10 — Plan Brief

> Full plan: `context/changes/m5-followups-f6-f10/plan.md`

## What & Why

Two follow-ups from the phase 6 implementation review are still open.

- **F6:** `add_cards` re-reads every note in scope for each new card, under the lock. The review measured 50 cards at 16 s with 3,000 notes and 45 s with 8,000.
- **F10:** five contract behaviours could be broken with every test still green.

This change makes the duplicate check read each note once per call, and adds one test for each of the five behaviours.

## Starting Point

`add_cards` already builds its key-phrase pool once per call. Its fuzzy check, though, calls `find_similar` per card, and `find_similar` reads and normalizes every note in scope each time (`similar.py:65`). A test for duplicates inside one batch already exists (`test_writes.py:425`).

The five untested behaviours:

- the `timeout` media outcome,
- the guard refusing an unreadable media database,
- the filtered-deck refusal,
- using the file name returned by `write_data`,
- `python -m anki_bridge.media_sync`.

## Desired End State

One `add_cards` call reads each note in scope once, plus each note it adds. Its results stay identical to one card per call: the same `added`/`skipped`, and the same `similar_to` ids, scores and order. The `find_similar` tool is unchanged.

Each F10 behaviour has a test that was shown to fail when the behaviour was broken on purpose. The change is deployed, F6 and F10 are ticked, and the change is archived.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) |
| --- | --- | --- |
| Proof that results are unchanged | New test: one batch call vs one card per call on copies of the same synthetic collection; the existing in-batch test is the deliberate-break target | One card per call is exactly the old code path, so no old code has to be kept for comparison |
| In-batch duplicate test | No second copy; `test_writes.py:425` (four cases) already proves it | The brief says not to duplicate covered behaviour |
| Speed check in CI | Count `col.get_note` calls (at most notes + cards per call) instead of timing | Deterministic on shared runners, and it fails if per-card re-reads come back |
| Timing numbers | Measured locally at 3,000 and 8,000 synthetic notes, before and after, written into plan.md; the script is not committed | Gives the review's numbers a comparable before/after without flaky CI |
| Pool design | `similar.py` gets a pool with `add(note)` and `matches(...)`; `find_similar` builds it and matches, so the tool is unchanged; `add_cards` fills both pools in one pass and adds each new note right after `col.add_note`, read back from the collection | Keeps today's ranking, rounding and 20-match cap, and matches what Anki saves |
| Timeout test | `MEDIA_SYNC_TIMEOUT` set to 0 and the sync status forced to "active"; the break swaps the returned outcome, not the deadline check | Deterministic; removing the deadline check would hang instead of fail |
| `write_data` name test | An empty file under the requested name makes the library return `el_…-<sha1>.mp3` | `_stored` reuses any non-empty file, so only an empty one triggers a rename |
| `media_sync` test | Real `python -m` subprocess against the local sync server, in a clean directory; success, no password in output, missing-setting exit | Tests the command as run in operations, without picking up a local `config.yaml` |

## Scope

**In scope:**

- `similar.py` and `writes.py` (F6).
- New tests in `test_writes.py`, `test_collection_sync.py` and `test_audio.py`.
- Deliberate-break checks.
- Local timing.
- PR, review, deploy, the phone check, the two ticks, the plan status line and the archive.

**Out of scope:**

- Any tool contract or docstring change.
- Bridge plan text beyond the status line.
- Faster fuzzy matching.
- Anything outside `mcp/`.
- Deployment dates or windows in any repo file.

## Architecture / Approach

The comparison pool is built once per call from the notes in scope. Each entry holds a note's id, its stripped front and back, and its normalized English and native variants. Each card is matched against the pool, and an accepted note is added to it, so later cards of the same call see it.

The key-phrase pool is filled in the same pass, so each note is read once. `find_similar` is a thin wrapper: it builds a pool and matches.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. One comparison pool per call (F6) | Pool in `similar.py`, `add_cards` on it, equivalence and read-count tests, local timings | A subtle difference in ranking or in how a new note is read changes `similar_to`; the equivalence test catches it |
| 2. Contract tests (F10) | Five tests, each proven by a deliberate break | The timeout test depends on how the library reports media sync status |
| 3. Release and close | Merged PR, deploy, phone check, ticks, status, archive | Deploy only in the private plan's window |

**Prerequisites:** `main` clean at the archived m5-review-fixes change; uv for `scripts/test.sh`; access to the server for the deploy.
**Estimated effort:** one evening across 3 phases (deploy and phone check in the deployment window).

## Open Risks & Assumptions

- The library is assumed to rename a write over an empty file. If it does not, the test wraps `write_data` to return another name.
- The equivalence test maps ids of notes added in the call by their position, because the two copies give them different ids.
- The archive folder name carries the archive date by the 10x convention. That is a docs date, not the deployment window.

## Success Criteria (Summary)

- A 50-card batch no longer re-reads the collection per card, and the duplicate results are the same as before.
- Each of the five F10 behaviours has a test that fails when the behaviour is broken.
- After the deploy, a normal `add_cards` batch from the phone behaves as before.
