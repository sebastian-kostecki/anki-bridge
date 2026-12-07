---
date: 2026-12-07T12:33:55+01:00
researcher: Claude (Claude Code)
git_commit: 4154b38
branch: m2-mcp-readonly
repository: anki-bridge
topic: "Gap between mcp/ and phase 2 of the plan, per tool and config key"
tags: [research, codebase, mcp, phrases, stats, cards, collection, config]
status: complete
last_updated: 2026-12-07
last_updated_by: Claude (Claude Code)
---

# Research: gap between `mcp/` and phase 2

## Research Question

Compare `mcp/` with phase 2 of `context/2026-12-04-anki-bridge-plan.md` ("the plan") and the scope in `change.md`: per tool and config key, what exists, what is missing, what differs.

Paths below are relative to `mcp/anki_bridge/` unless they start with `mcp/`, `context/` or a root file name.

## Summary

The skeleton of phase 2 is in place: server, `/health`, OAuth allowlist, sync wrapper, six tools. The 84 existing tests pass with `anki` 26.09.5 and `fastmcp` 4.2.7. They test the older behaviour, so several of them will have to change.

All the starting points given for this research are confirmed. Five further gaps were not among them:

1. `daily_phrases` returns Polish sentences in `why`, the plan wants `failed` / `fresh` / `passive`.
2. `note_type` is configured but not used, so `daily_phrases` takes candidates of any note type.
3. Cloze notes are not just unsupported: with a phrase tag they are returned by `daily_phrases` with `en` and `pl` swapped.
4. `week_stats.hard` follows a different rule than the plan, and `HARD_LAPSES` does not exist.
5. `wrong` is not extracted anywhere.

For the re-download rule, changing `_is_pristine` alone is not enough: after a desktop schema change the library asks for `FULL_SYNC`, while the code only downloads on `FULL_DOWNLOAD` (`collection.py:115`).

## Detailed Findings

### Tools

| Tool | State | Missing or different |
|------|-------|----------------------|
| `search_notes` | differs | returns a list; the plan wants `{total, notes}` |
| `get_notes` | matches | nothing found |
| `daily_phrases` | partial | passive group, note type filter, key phrase, semicolons, `why` values |
| `week_stats` | partial | `ratings`, `minutes`, young/mature retention, `prev_week.minutes`, `wrong`, `hard` rule |
| `today_status` | missing | whole tool |
| `find_similar` | matches its contract | cloze sentences are not matched (see below) |
| `sync_now` | matches | nothing found |

#### `search_notes`

- `server.py:68` returns `list[dict]`; the client sees `{"result": [...]}` (`mcp/tests/test_server.py:157`).
- `total` is `len(note_ids)` before the slice at `cards.py:174`.
- The per-note keys match the plan. `limit` is 1–100, default 20.
- For a cloze note, `front`/`back` are the first two fields (`cards.py:131`), i.e. the sentence with markers and the hint. The plan does not say what they should be.

#### `daily_phrases`

| Rule (plan, "`daily_phrases` rules") | State |
|--------------------------------------|-------|
| 1. basic note type only, phrase tag, parent deck, not new or suspended | note type filter missing (`phrases.py:60`) |
| 2. groups failed, fresh, passive | passive missing; `prop:ivl<21` hardcoded (`phrases.py:77`) |
| 3. `PASSIVE_N` places, fill-up, 5/8 swap that keeps passive items | only the 5/8 swap exists (`phrases.py:93`), unaware of groups |
| 4. `en`/`pl` from "Reading cards", no commas or semicolons in `en` | key phrase and cloze missing; commas handled, semicolons not (`phrases.py:44`) |
| 5. `exclude` and duplicate dropping | matches (`phrases.py:110`, `cards.py:123`) |
| 6. `why` = `failed` / `fresh` / `passive` | `pomyłka w ostatnim tygodniu` / `świeża karta` (`phrases.py:31`) |

Observed on synthetic input:

- `make sure; ensure` and `It rained; we left.` come back unchanged from `without_commas`.
- A cloze note `I depend {{c1::on}} you.` with hint `zależę od ciebie` and tag `zwrot` is returned as `en` = the hint, `pl` = the raw sentence with markers.

`preview.py:39` counts "fresh" as everything that is not failed, so it needs the third group too.

#### Reading cards (`cards.py`)

| Plan | State |
|------|-------|
| key phrase `<small><b>…</b> = …</small>` gives `en` and `pl` | missing: `english_phrase` (`cards.py:93`) returns the first bold text, i.e. the whole sentence |
| otherwise first bold text; first front line without prompt and bracketed hint | exists (`cards.py:93`, `cards.py:109`) |
| cloze: `en` = audio text field, `pl` = hint field | missing |
| `wrong` = struck-through text, left out when absent | missing |
| one module used by `daily_phrases` and `week_stats` | each builds `en`/`pl` itself (`phrases.py:86`, `stats.py:49`) |

**Hazard:** `find_similar` calls `english_phrase` (`similar.py:63`). If that function starts preferring the key phrase, `find_similar` silently stops comparing the sentence. The plan's `add_cards` input section needs both: `find_similar` on the sentence, and a separate key-phrase match. Keep the two readings as separate functions.

#### `week_stats`

| Field | State |
|-------|-------|
| `reviews`, `per_day`, `avg`, `retention`, `added` | match (`stats.py:58`) |
| `ratings:{again, hard, good, easy}` | missing; `ease` is already selected (`stats.py:73`) |
| `minutes`, `prev_week.minutes` | missing; needs `revlog.time` (milliseconds) in the query |
| `retention_young`, `retention_mature` | missing; needs `revlog.lastIvl` in the query |
| `hard` | differs, see below; no `wrong` |
| `failed_this_week` | matches except `wrong`; cloze notes read wrongly |
| `minutes_per_day`, `mature`, `by_deck`, `by_note_type` | absent, as intended (phase 6) |

For a real review answer in a synthetic collection, `revlog` held `lastIvl` = 30 (interval before), `ivl` = 33 (after), `type` = 1. So `lastIvl >= MATURE_IVL` is the young/mature split the plan describes.

`hard` today (`stats.py:97`) against plan rule 6:

| | Code | Plan |
|-|------|------|
| Which notes | reviewed in the range | any in the parent deck |
| Threshold | lapses > 0, summed over the reviewed cards | a card with at least `HARD_LAPSES` lapses |
| Suspended | included | excluded |

`en` in `week_stats` keeps commas (`mcp/tests/test_stats.py`). The no-separator rule is written under `daily_phrases` only, so this is not a gap.

#### `today_status`

No code for it in `server.py` or `stats.py`. Phase 2 needs `date`, `queue`, `overdue`, `done`, `new_waiting`, `last_review`; `studied` and `forecast` are phase 6, so the `days` input has no effect yet.

Building blocks checked:

- `col.sched.deck_due_tree(parent_deck_id)` returns `new_count`, `learn_count`, `review_count`. With a limit of 1 new card a day and 3 new cards it reported 1, so deck limits apply. Calling it on a synced copy did not mark the copy as changed.
- `scope_cards` (`cards.py:143`) gives the cards in scope, filtered decks included.
- `stats.py:28` holds the rollover arithmetic; there is no "today's Anki day" helper yet.
- Not checked: whether cards buried yesterday are already unburied in these counts and searches on a new day before any study session. Needs a test.

#### `find_similar`

Contract `[{id, front, back, score}]` matches. Extras: `native` input, at most 20 results, default threshold from `similarity_threshold`. For a cloze note it compares the hint field as English: searching `I depend on you.` did not find the cloze note holding that sentence. Phase 2 does not require it, but phase 6 duplicate checking does.

#### `get_notes`, `sync_now`

Both match. Neither needs work for phase 2.

### Config keys

| Key (plan) | In `config.py` | Used | Needed |
|------------|----------------|------|--------|
| `PARENT_DECK` | yes | yes | – |
| `NOTE_TYPE` (name from the code; the plan gives only the value) | yes | **no** | filter in `daily_phrases` |
| `FIELD_FRONT`, `FIELD_BACK` | yes | yes | – |
| `FIELD_AUDIO_TEXT` | yes | no | cloze `en` (phase 2) |
| `FIELD_AUDIO_FILE` | yes | no | phase 6 |
| `CLOZE_NOTE_TYPE`, `CLOZE_FIELD_TEXT`, `CLOZE_FIELD_HINT` | **no** | – | phase 2 |
| `PHRASE_TAGS` | yes | yes | – |
| `HARD_LAPSES` (3) | **no** | – | phase 2 |
| `MATURE_IVL` (21) | **no** | hardcoded | phase 2 |
| `ACTIVE_TAG` (`aktywne`) | **no** | – | phase 2 |
| `PASSIVE_N` (2, `0` = off) | **no** | – | phase 2 |
| `FRONT_PROMPT`, `WRONG_LABEL` | **no** | – | writing cards (phase 6); reading as specified does not need them |
| `MAX_AUDIO_PER_CALL` | no | – | phase 6 |
| `SIMILARITY_THRESHOLD` (not in the plan) | yes | yes | – |

A new model key has to be added in `config.py` (`_MODEL_KEYS` at line 17, the `Settings` field, integer conversion), `config.example.yaml` and the `anki-mcp` environment list in `docker-compose.yml` (lines 62–71). Without the last one the variable does not reach the container. `_read_yaml` rejects unknown keys (`config.py:84`).

Server settings (`SYNC_URL`, sync login, `MCP_*`, GitHub, allowlists, `TZ`) cover phase 2; nothing missing.

### Re-download of the working copy

Today: download only when `FULL_DOWNLOAD` **and** `_is_pristine` (never synced, no notes, no cards) (`collection.py:39`, `collection.py:115`). The plan (Decisions table, global constraints) wants: download whenever the copy is empty, or the last sync back succeeded and nothing changed since.

What the library reported in each situation:

| Situation | Asked for | Copy unchanged since last sync | Today | Plan |
|-----------|-----------|--------------------------------|-------|------|
| new working copy, server has data | `FULL_DOWNLOAD` | yes | download | download |
| schema change on the desktop | `FULL_SYNC` | yes | fail | download |
| same, copy has an unsynced note | `FULL_SYNC` | no | fail | fail |
| synced copy with no cards, then schema change | `FULL_DOWNLOAD` | yes | fail | download |
| local notes, never synced | `FULL_SYNC` | no | fail | fail |
| server collection emptied on the desktop | `FULL_UPLOAD` | yes | fail | **see open question 1** |

A copy with an unsynced note pointed at a brand new sync server also got `FULL_UPLOAD`.

**Detecting "nothing unsynced":** `select mod, ls from col`, unchanged means `mod == ls`. It held after a full download, a reopen, a no-op sync, incoming changes, a successful sync back, read searches and `deck_due_tree`; it broke after adding a note and stayed broken after the refused sync. Counting rows with `usn = -1` is **not** usable: 4 `config` rows carried `usn = -1` right after a full download of a clean copy.

Not checked: the state after a sync interrupted half-way, and writes other than adding a note. Media files are synced separately and `col.mod` was not tested against them; this matters from phase 6 (`record_audio`).

Also to update with the rule: the module docstring and `_FULL_SYNC_MESSAGE` (`collection.py:1`, `collection.py:31`), which tells the user to delete the volume after a schema change.

### Tests

| Plan's phase 2 test list | State |
|--------------------------|-------|
| `daily_phrases` rules, HTML stripping, similarity threshold, auth rejection | exist |
| every back variant, key phrase preferred | word, mistake and no-bold only |
| cloze excluded / read from own fields | missing |
| passive group (5 cases) | missing |
| `week_stats` ratings, `HARD_LAPSES`, minutes, young/mature retention | missing |
| `today_status` | missing |
| `search_notes` total | missing |
| full-sync guard, both branches | refuse branch only |

Existing tests that contradict the new contracts:

- `mcp/tests/test_collection_sync.py:103` and `:139` expect failure where the plan wants a download. `:120` depends on open question 1.
- `mcp/tests/test_server.py:28` lists six tools; `:157` expects the list shape of `search_notes`.
- `test_failed_first_then_fresh_and_mature_cards_are_left_out`: mature cards without `ACTIVE_TAG` now come back as passive.
- `test_week_stats`: asserts the exact `prev_week` and `hard` dictionaries.

Fixtures need (`mcp/tests/conftest.py`): a cloze note type, and `revlog` rows with a chosen answer time and previous interval (both are constants now, line 68 onwards).

### Phase 2 "done when"

| Criterion | State |
|-----------|-------|
| tests pass | 84 pass; new behaviour untested |
| request without a token gets 401 | covered by `mcp/tests/test_server.py:76` |
| `daily_phrases` on a local copy of a real collection is sensible | tool exists (`preview.py`); no record of a run in this repo |
| manual check with MCP Inspector and Claude Code | no record in this repo |

## Code References

- `collection.py:39`, `:103-129` – pristine check and full-sync guard
- `phrases.py:31`, `:44`, `:60-90`, `:93` – `why` values, separators, candidates, 5/8 swap
- `cards.py:93`, `:109`, `:162` – `english_phrase`, `native_meaning`, `search_notes`
- `stats.py:58-121` – `week_stats`
- `similar.py:63` – second caller of `english_phrase`
- `config.py:17-26`, `:51-72` – model keys and `Settings`
- `server.py:67-123` – tool definitions and docstrings (update with the contracts)

## Architecture Insights

- The core/adapter split holds: `server.py` only forwards. Its changes are registering `today_status`, the `search_notes` return type and the docstrings; the logic changes belong in core modules.
- The reading module is the dependency of `daily_phrases`, `week_stats` and the cloze handling. Build it first, then groups and statistics; `today_status` and the re-download rule are independent of it.

## Historical Context (from prior changes)

- `context/changes/m2-mcp-readonly/change.md` says `mcp/` and the plan were not yet in git. Both are committed on this branch now (`c0bfa5d`, `98af6dd`); the scope notes still apply.
- `context/archive/` holds no earlier changes; there is no `context/foundation/lessons.md`.

## Related Research

None.

## Open Questions

1. **`FULL_UPLOAD` on a clean copy** (server collection emptied or replaced by a new one). The plan's wording ("on full sync required … download") would replace the copy with the empty collection. Recommendation: download on `FULL_SYNC` and `FULL_DOWNLOAD` only, and keep failing on `FULL_UPLOAD`; an empty server can mean data loss, and the copy is then a spare. The plan should say so.
2. **Note type filter on a real collection.** Rule 1 drops tagged notes of any other note type. Whether the real collection has such notes is unknown; compare candidate counts with `preview.py` on a copy.
3. **`find_similar` and cloze notes:** fix in phase 2 (cheap once the reading module exists, recommended) or with `add_cards` in phase 6?
4. **`hard` for notes with several cards:** order by the highest card's lapses or by the sum? The plan does not say.
5. **Buried cards on a new day** in `today_status` (see above): settle with a test during implementation.
