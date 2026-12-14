# M5 review fixes (F5, F7, F8, F9) — Plan Brief

> Full plan: `context/changes/m5-review-fixes/plan.md`

## What & Why

The phase 6 implementation review left six observations for later. This change closes the four that affect the safety of the collection and the cost of the paid TTS service:

- F5: writes can drop media references with no way back.
- F7: the default recording selection can stop making progress.
- F8: cloze text can carry raw markup.
- F9: recorded texts have no length limit, and a truncated file is reused.

## Starting Point

`record_audio` is annotated non-destructive, yet with `note_ids` it replaces whatever the audio file field holds. `update_note` can replace a field that held `[sound:]` or `<img>`. The default selection keeps notes without audio text, so `remaining` never reaches 0, and a note ElevenLabs always rejects stays at its head. The 500-character limit applies only to `add_cards` inputs. Cloze text is escaped only when the reader would notice.

## Desired End State

- `record_audio` is marked destructive and replaces only `[sound:el_…]` recordings.
- `update_note` refuses a value that would drop a media reference.
- The default selection holds only notes with audio text, and notes known to fail come last, so repeated calls bring `remaining` to 0.
- Every recorded text is at most 500 characters. A failed write leaves no file behind.
- Cloze text is always escaped and still reads back to the same `en` and `pl`.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) |
| --- | --- | --- |
| `update_note` media loss (F5) | In scope: refuse a value that drops a `[sound:]`/`<img>` reference, compared with Anki's `files_in_str` | Matches the no-delete rule and is small. Removing media on purpose stays a desktop action |
| What `record_audio` may replace | Only whitespace and `[sound:el_…]` (with the optional `-<sha1>` suffix `write_data` adds) | Anything else was not made by this tool, so the note fails before any request |
| Length cap (F9) | 500 on every recorded text. `add_cards` refuses a card whose audio text (`en. example` or `audio`) exceeds it | One limit, and every card `add_cards` writes can be recorded |
| "Failed last" (F7) | Process-local set of notes whose input ElevenLabs rejected (400/422, empty audio), plus over-length notes by length | No write to the collection and no config; forgotten on restart, at the price of one more failed request |
| Over-length notes in the default selection | Kept, sorted last, reported in `failed` and counted in `remaining` | Visible and fixable; `remaining` reaches 0 once the text is shortened |
| Batch stops (401/402/404/unreachable) | Do not mark notes as rejected | They are not about the note, and marking them would reverse the order of the whole tail |
| Cloze escaping (F8) | Always `_html(cloze)` | The same rule as basic cards; the markers contain no `& < >` |
| Deploy timing | Stated only as "the private plan's window" | Public repo: no deployment schedules |

## Scope

**In scope:** the destructive hint and the `el_`-only replacement in `record_audio`; the `update_note` media guard; the 500 cap in recording, `dry_run` and `add_cards`; removing a partial file; the new default selection and its order; always-escaped cloze; docstrings and the bridge plan's contract text; tests for each.

**Out of scope:** F6 (duplicate pool) and F10 (other missing tests); a persistent mark for failed notes; a write killed mid-way (only a raised error is cleaned up); anything outside `mcp/` and the plan docs.

## Architecture / Approach

Everything stays in the transport-agnostic core:

- `audio.record` gains the field check, the cap, the cleanup and an optional `rejected` set it keeps up to date.
- `writes._unrecorded` filters and orders by that set and by length.
- `cards._cloze_card` always escapes.
- `writes.update_note` compares media references before saving.

`server.py` only owns the set for the life of the process (all tool calls run under the working copy lock) and changes one annotation and the docstrings.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Recording safety and limits | Destructive hint, `el_`-only replace, 500 cap (record, `dry_run`, `add_cards`), partial-file cleanup | The `el_` pattern missing the `-<sha1>` form and refusing legitimate re-recordings |
| 2. Default selection | No-text notes out, known-to-fail notes last, consistent `remaining`/`skipped` contract | Marking notes rejected on a batch stop and reordering the whole selection |
| 3. Writer guards | Always-escaped cloze, `update_note` keeps media references | Escaping changing what `cloze_gaps` or the duplicate check sees |
| 4. Release and checks | PR, `/10x-impl-review`, merge, deploy, `dry_run` check, follow-ups ticked | Deploy window; rollback is the previous SHA |

**Prerequisites:** `main` at the archived phase 6 state; `uv` for `scripts/test.sh`; access to the server for the deploy per the private plan.
**Estimated effort:** one evening for phases 1–3 and the PR; deploy and checks on a later evening within the private plan's window.

## Open Risks & Assumptions

- The rejected set is lost on every deploy or restart, so each rejected note fails once more before going last again.
- A caller that read `skipped` from a default call to find notes without text loses that signal; such notes can still be found by search.
- A note whose audio text is over 500 stays in `remaining` until someone shortens it in Anki.

## Success Criteria (Summary)

- A default `record_audio` `dry_run` on the real collection reports `remaining` without notes that lack audio text, and repeated calls can bring it to 0.
- No tool call can replace or drop a media reference it did not make, and no call sends more than 500 characters per note to the paid API.
- `scripts/test.sh` and CI are green, and F5, F7, F8 and F9 are ticked in the archived follow-ups.
