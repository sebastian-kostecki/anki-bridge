<!-- IMPL-REVIEW-REPORT -->
# Implementation Review: M5 review fixes (F5, F7, F8, F9)

- **Plan**: context/changes/m5-review-fixes/plan.md
- **Scope**: Phases 1-3 of 4
- **Reviewed phases**: 1, 2, 3
- **Date**: 2026-12-14
- **Verdict**: NEEDS ATTENTION
- **Findings**: 0 critical, 2 warnings, 5 observations

## Verdicts

| Dimension | Verdict |
|-----------|---------|
| Plan Adherence | PASS |
| Scope Discipline | PASS |
| Safety & Quality | WARNING |
| Architecture | PASS |
| Pattern Consistency | PASS |
| Success Criteria | PASS |

Automated criteria after the phase 3 commit: `scripts/test.sh` 424 passed; the audio, card, writer and server tests 262 passed. Manual steps 1.3, 2.3 and 3.3 are confirmed.

## Findings

### F1 — The update_note media guard misses some references

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/writes.py:181
- **Detail**: `col.media.files_in_str` does not return `<video src=…>`, a tag with a newline instead of a space before `src`, or a tag with `>` in an attribute before `src`. An update that drops such a reference is saved. Reproduced with synthetic notes. The plan's statement that the helper matches Check Media is wrong.
- **Fix A ⭐ Recommended**: Read `src`/`data` of img, audio, video, source and object with `HTMLParser`, union the result with `files_in_str`, and test the three forms.
  - Strength: Closes the gap with a small function in the core.
  - Tradeoff: A second way of reading references to maintain.
  - Confidence: HIGH — the missed forms are reproduced.
  - Blind spot: CSS `url()` references are not covered.
- **Fix B**: Keep the helper and state the limit in the plan's `update_note` row.
  - Strength: No new code.
  - Tradeoff: Such references can still be lost.
  - Confidence: HIGH — text only.
  - Blind spot: How often such markup occurs in a real collection.
- **Decision**: FIXED via Fix A (own reader in `cards.media_references`; it replaces `files_in_str` instead of joining it, which also settles F3)

### F2 — Over-length notes can keep rejected notes from being retried

- **Severity**: ⚠️ WARNING
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/writes.py:310
- **Detail**: Over-length and rejected notes form one group, oldest first. When older over-length notes fill the limit, a rejected note whose text was fixed is not tried again until a restart or an explicit `note_ids`. Persistent 403 or 5xx answers on the oldest notes block the rest in the same way. In both cases `remaining` stays above 0, so a caller that loops until 0 does not end. Both reproduced.
- **Fix**: Order as recordable, rejected, over-length, and say in the docstring and the plan row to stop when a call records nothing.
  - Strength: Over-length notes cost no request, so putting them last blocks nothing.
  - Tradeoff: Changes the plan's two groups to three.
  - Confidence: HIGH — a change to the sort key.
  - Blind spot: Persistent 403 or 5xx answers still hold the head of the order; only the stop rule covers them.
- **Decision**: FIXED

### F3 — update_note refuses to change a LaTeX formula

- **Severity**: 🔍 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/writes.py:185
- **Detail**: `files_in_str` returns generated `latex-<hash>.png` names, so changing a `[latex]` or `[$]` formula is refused with a file name that is not in the field. With LaTeX rendering enabled it also tries to run `latex`.
- **Fix**: Ignore generated `latex-*` names in the comparison.
- **Decision**: FIXED

### F4 — A foreign field on a note without audio text is skipped, not failed

- **Severity**: 🔍 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Adherence
- **Location**: mcp/anki_bridge/audio.py:326
- **Detail**: The empty-text check runs before the field check. No request is made and nothing is overwritten, but the docstring and the plan say any note with other content is in `failed`. The docstring also says over-length notes "failed before", although they go last by length.
- **Fix**: Adjust the two sentences in the `record_audio` docstring.
- **Decision**: FIXED

### F5 — A field holding only `<br>` counts as filled

- **Severity**: 🔍 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/audio.py:54
- **Detail**: Such a field fails with `note_ids` and is left out of the default selection. This follows the plan's "whitespace and `el_` references" rule.
- **Fix**: Treat `<br>` and `&nbsp;` as blank in both places, or accept the strict rule.
- **Decision**: ACCEPTED (strict by the plan's rule)

### F6 — A partly written file can stay behind a 0-byte file

- **Severity**: 🔍 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Safety & Quality
- **Location**: mcp/anki_bridge/audio.py:205
- **Detail**: With an empty file under the target name, `write_data` writes to `el_<hash>-<sha1>.mp3`. A failure there leaves that file; it is not reused. The same empty file makes a second note with the same text paid for again (older behaviour).
- **Fix**: Remove a 0-byte file under the target name before writing.
- **Decision**: ACCEPTED (harmless edge: the file is not reused)

### F7 — Test gaps

- **Severity**: 🔍 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Success Criteria
- **Location**: mcp/tests/test_writes.py, mcp/tests/test_audio.py
- **Detail**: No new test checks the gaps of a cloze without special characters, the oldest-first order inside the known-to-fail group, or media forms beyond `[sound:]` and `<img src=>`.
- **Fix**: Add them together with the fixes for F1 and F2.
- **Decision**: FIXED
