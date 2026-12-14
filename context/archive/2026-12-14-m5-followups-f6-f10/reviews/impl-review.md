<!-- IMPL-REVIEW-REPORT -->
# Implementation Review: M5 follow-ups F6 and F10

- **Plan**: context/changes/m5-followups-f6-f10/plan.md
- **Scope**: Full plan (completed implementation phases; phase 3 is release and close, not yet done)
- **Reviewed phases**: 1, 2
- **Date**: 2026-12-14
- **Verdict**: APPROVED
- **Findings**: 0 critical, 1 warning, 3 observations

## Verdicts

| Dimension | Verdict |
|-----------|---------|
| Plan Adherence | PASS |
| Scope Discipline | PASS |
| Safety & Quality | WARNING |
| Architecture | PASS |
| Pattern Consistency | PASS |
| Success Criteria | WARNING |

Automated checks: `scripts/test.sh` 441 passed; `tests/test_writes.py tests/test_similar.py` 119 passed; `-k "one_by_one or reads_each_note"` 2 passed; `tests/test_collection_sync.py tests/test_writes.py tests/test_audio.py` 223 passed. CI on PR #14 is green (test, secrets, images). After the triage fixes: `scripts/test.sh` 441 passed. Phase 2 commit e9d0a7d touches no file in `mcp/anki_bridge/`.

## Findings

### F1 — Pool strips HTML for every note, slowing find_similar

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/similar.py:94-95
- **Detail**: `Pool.add` calls `cards.html_to_text` on front and back for every note in scope. The old `find_similar` did that only for matches. The result is the same, but the `find_similar` tool got slower: 0.27 s to 0.44 s at 3,000 notes and 0.70 s to 1.15 s at 8,000. The plan records this, but the cost grows with the collection, and `add_cards` never uses `front` or `back` (`_duplicates` reads only `id` and `score`).
- **Fix**: Store the raw front and back in `_Entry` and call `html_to_text` in `Pool.matches` only on the entries left after the sort and the `[:MAX_MATCHES]` cut. Then update the timing note in "Performance Considerations".
- **Decision**: FIXED — `_Entry` keeps raw front/back; `matches` strips HTML only for the returned matches. `find_similar` back to `main` speed (0.32 s vs 0.33 s at 3,000 notes, 0.88 s for both at 8,000); plan's Performance Considerations updated. Break check: without the strip in `matches`, `test_exact_match_ignores_case_and_punctuation` fails.

### F2 — Manual Progress rows unticked despite recorded evidence

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Success Criteria
- **Location**: context/changes/m5-followups-f6-f10/plan.md (Progress 1.4, 1.5, 2.3; Deliberate-break checks table)
- **Detail**: The "Deliberate-break checks" table and the timings table are filled in, but Progress rows 1.4, 1.5 and 2.3 are still `- [ ]`. Five rows of the break table also contain `||`, which adds an empty column.
- **Fix**: Tick 1.4, 1.5 and 2.3, and replace `||` with `|` in the five rows.
- **Decision**: FIXED — Progress 1.4, 1.5, 2.3 ticked; `||` fixed in the break table.

### F3 — Missing-setting test asserts only the variable name

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/tests/test_collection_sync.py:590
- **Detail**: `"ANKI_SYNC_PASSWORD" in result.stderr` also passes on an unrelated traceback that mentions the name, for example a `KeyError`. `media_sync.py:28` prints `ERROR: set ANKI_SYNC_PASSWORD (see .env.example)`.
- **Fix**: Assert `"ERROR: set ANKI_SYNC_PASSWORD" in result.stderr`.
- **Decision**: FIXED — asserts `"ERROR: set ANKI_SYNC_PASSWORD"`. Break check: with the message changed in `media_sync.py`, the test fails.

### F4 — scope_notes lives in similar.py, away from scope_cards

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Pattern Consistency
- **Location**: mcp/anki_bridge/similar.py:126
- **Detail**: `scope_notes` ("every note under the parent deck") is a general scope helper, and `writes.py` now imports it from `similar`. Its sibling `scope_cards` lives in `cards.py`, where `stats.py`, `phrases.py` and `writes.py` already reach scope.
- **Fix**: Move `scope_notes` to `cards.py` next to `scope_cards`, and import it from there in `similar.py` and `writes.py`.
- **Decision**: FIXED — `scope_notes` moved to `cards.py`; `similar.py` and `writes.py` import it from there.
