<!-- IMPL-REVIEW-REPORT -->
# Implementation Review: Finish phase 2 (read-only MCP server)

- **Plan**: context/changes/m2-mcp-readonly/plan.md
- **Scope**: Full plan
- **Reviewed phases**: 1, 2, 3, 4, 5, 6
- **Date**: 2026-12-07
- **Verdict**: REJECTED
- **Findings**: 1 critical, 1 warning, 5 observations

## Verdicts

| Dimension | Verdict |
|-----------|---------|
| Plan Adherence | PASS |
| Scope Discipline | PASS |
| Safety & Quality | FAIL |
| Architecture | PASS |
| Pattern Consistency | PASS |
| Success Criteria | PASS |

149 tests pass and both images build. Manual checks 6.3 and 6.5 were run with the substitutes recorded in `change.md`.

## Findings

### F1 — Data from a real collection in public documents

- **Severity**: ❌ CRITICAL
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: context/changes/m2-mcp-readonly/plan.md:33, change.md:22, plan-brief.md:29 and :63
- **Detail**: Counts and the resulting list from a check on a real collection break the "no personal data" rule of this public repo. They entered in the phase 5 commit, which was not pushed (the remote branch was at `4154b38`). The same documents also name documents and milestones of the parent repo (plan.md:45-46 and :377-391).
- **Fix**: Replace the figures with a general statement, trim the parent-repo references, and rewrite the unpushed commits so the figures do not stay in history.
  - Strength: Nothing has been published yet, so the data never leaves the machine.
  - Tradeoff: Commit hashes change; the hashes recorded in Progress must be updated.
  - Confidence: HIGH — checked against the remote branch.
  - Blind spot: Only the context documents were searched for figures.
- **Decision**: FIXED (2026-12-08) — figures, the real example and the parent-repo details removed; the unpushed commits from phase 5 on were rewritten. General mentions of a parent repo remain in older commits.

### F2 — A lost media folder in the working copy deletes media everywhere

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/collection.py:127 and :152
- **Detail**: With `collection.media/` removed but its media database kept, the next sync reports `up_to_date` and deletes the media on the server, and then on the desktop. Reproduced on synthetic data. No tool call causes it; a partial cleanup or restore of the volume would.
- **Fix A ⭐ Recommended**: Turn media sync off until a tool needs media (phase 6 of the design plan).
  - Strength: No phase 2 tool reads or writes media; also removes the media wait under the global lock.
  - Tradeoff: Phase 6 has to turn it on again with a guard; the design plan and one sync test change.
  - Confidence: HIGH — the only media users are future write tools.
  - Blind spot: Not tested how a copy that never synced media behaves when it is turned on later.
- **Fix B**: Keep media sync and drop the media database when it lists files missing from the folder.
  - Strength: Keeps the current behaviour and prepares phase 6.
  - Tradeoff: More code around library internals.
  - Confidence: MEDIUM — the guard is not prototyped.
  - Blind spot: Partial loss of files.
- **Decision**: FIXED via Fix A (2026-12-08) — media is not synced; a test covers the lost media folder.

### F3 — `done` can be true while reviews are pending

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/stats.py:163-189
- **Detail**: A due card moved to a filtered deck outside the parent deck counts in `overdue` but not in the queue, so `done` is true. Reproduced on synthetic data.
- **Fix**: Describe the limit in the tool description and the design plan.
- **Decision**: FIXED (2026-12-08) — limit stated in the tool description and the design plan.

### F4 — Edge inputs give masked errors or a long lock

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: stats.py:84-92, cards.py:150-153 and :268, similar.py:41-70
- **Detail**: Extreme years and oversized note ids raise internal errors instead of `validation_error`; wrong cloze field names do the same; a very long `find_similar` text holds the global lock for many seconds.
- **Fix**: Bound dates, ids and text length, and raise `NotFound` for a missing cloze field.
- **Decision**: FIXED (2026-12-08) — dates, note ids and text length are bounded, a missing cloze field is named; tests added.

### F5 — Authentication hardening before the server is public

- **Severity**: 👁 OBSERVATION
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/auth.py:32-51
- **Detail**: The allowlist matches the login name, which someone else can register after a rename. `/register` needs no authentication and registrations never expire.
- **Fix**: Handle in phase 3: document or switch to numeric user ids, and set a registration lifetime or a rate limit at the proxy.
  - Strength: Neither matters on a local stack.
  - Tradeoff: Has to be remembered at deployment.
  - Confidence: MEDIUM — the registration behaviour was read from library code, not tested.
  - Blind spot: How clients react to an expired registration.
- **Decision**: DEFERRED to phase 3 of the design plan (2026-12-08).

### F6 — A successful read is lost when the second sync fails

- **Severity**: 👁 OBSERVATION
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/collection.py:87-89
- **Detail**: Read tools also sync back, as the design plan asks. A short network error after the read turns the result into `sync_failed`.
- **Fix**: Revisit with the write tools; no change now.
  - Strength: Keeps one sync rule for all tools.
  - Tradeoff: Double latency and a rare false failure remain.
  - Confidence: MEDIUM — read from the code, not reproduced.
  - Blind spot: Whether a read can leave local changes that need the second sync.
- **Decision**: DEFERRED to phase 6 of the design plan (2026-12-08).

### F7 — Two reading rules are missing from the design plan

- **Severity**: 👁 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: context/2026-12-04-anki-bridge-plan.md:134; mcp/anki_bridge/phrases.py:155, cards.py:174-181
- **Detail**: Notes with an empty `en` or `pl` are never candidates, and a back without bold text falls back to its first line. The design plan says neither.
- **Fix**: Add one clause for each to the design plan.
- **Decision**: FIXED (2026-12-08) — both rules added to the design plan.
