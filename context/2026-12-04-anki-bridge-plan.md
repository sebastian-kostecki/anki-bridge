# anki-bridge: self-hosted Anki sync + MCP server for Claude

**Date:** 2026-12-04
**Status:** In progress: phase 1 done (2026-12-04), phase 2 done (2026-12-07, `context/archive/2026-12-07-m2-mcp-readonly/`), phase 3 done in the repo (2026-12-08, `context/archive/2026-12-08-m3-images-deploy/`), phase 6 done (merged 2026-12-11, PRs #10 and #11, deployed 2026-12-13, last check 2026-12-14, `context/archive/2026-12-14-m5-write-tools-audio/`), phase 7 done in the repo (2026-12-13, `context/archive/2026-12-13-m5-operations/`), phase 6 review fixes F5, F7, F8 and F9 done (PR #13, merged and deployed, `context/archive/2026-12-14-m5-review-fixes/`), phase 6 review follow-ups F6 and F10 done (PR #14, merged and deployed, `context/archive/2026-12-14-m5-followups-f6-f10/`)
**Where this file lives:** `context/2026-12-04-anki-bridge-plan.md` (public repo); each phase is worked as a change in `context/changes/<change-id>/`

> **For agentic workers:** work phase by phase, in order. Each phase ends with acceptance criteria; do not start the next phase until they pass. Steps use checkbox (`- [ ]`) syntax for tracking. Docs and comments in English.
>
> This repo is **public**. Anything specific to the author's server, backups, monitoring or personal routine lives in a separate private deployment plan, not here. Never add hostnames of private services, internal network details, schedules or personal data to this repo.

---

## Goal

Make an Anki collection available to Claude **without Anki running on a desktop computer**, so the integration can be fully automated:

- a scheduled Claude task can prepare "today's phrases" from the collection,
- after a voice conversation on the phone, Claude adds cards straight to Anki (with duplicate check and ElevenLabs audio), with no file export or import,
- Claude can summarise the reviews of a date range.

## Starting point (the thing we replace)

- Anki desktop with the AnkiConnect add-on, syncing to AnkiWeb; the phone syncs to AnkiWeb.
- Claude reaches Anki through a local stdio MCP server. It only works while the computer is on and Anki is open.
- Cards are added by importing `.txt` files or through AnkiConnect.
- A local script fills an audio field with ElevenLabs recordings through AnkiConnect.

---

## Naming

| Thing | Name |
|-------|------|
| Repo | `anki-bridge` |
| Sync server container | `anki-sync` |
| MCP server container | `anki-mcp` |
| Sync host | `${SYNC_HOST_NAME}` (e.g. `anki.example.com`) |
| MCP host | `${MCP_HOST_NAME}` (e.g. `anki-mcp.example.com`) |
| Internal network | `anki-internal` (MCP ↔ sync only, the reverse proxy does not join) |
| Images | `ghcr.io/<owner>/anki-bridge-sync`, `ghcr.io/<owner>/anki-bridge-mcp` |

---

## Decisions

| Topic | Choice | Why |
|-------|--------|-----|
| Sync backend | Anki's built-in sync server (`python -m anki.syncserver`) instead of AnkiWeb | Data on own server; AnkiWeb has no official API |
| Anki engine in the service | Python package `anki` (same engine as desktop) | Only maintained way to read/write a collection without the GUI |
| MCP framework | FastMCP (Python), Streamable HTTP transport | Remote MCP for a claude.ai custom connector; built-in OAuth providers |
| MCP auth | OAuth via GitHub, allowlist of numeric GitHub user ids from env | Claude connectors cannot pass interactive SSO gateways; no open endpoint, ever |
| Sync auth | `SYNC_USER1=user:password` with `PASSWORDS_HASHED=1` | Anki clients only support the sync server's own login |
| Reverse proxy | Any HTTPS reverse proxy; the production compose ships Traefik labels behind an override file | Deployment-specific details stay outside the repo |
| Images | Built in GitHub Actions, pushed to GHCR (public); the server only pulls | Small servers should not build images |
| Repo layout | One repo, both services, one compose | One place to pin the `anki` version for both services |
| Repo visibility | Public, MIT | Portfolio project; no secrets in code or images |
| Phone client | AnkiDroid (2.16+) | Supports a custom sync server |
| Delete | Not exposed through MCP; only suspend | A wrong tool call must never lose cards |
| Full sync | Never uploaded by the server. Downloaded only into its own disposable working copy, when that copy holds nothing unsynced; never when the server's collection is empty (the library then asks for a full upload); otherwise stop and report | A full upload from the wrong side overwrites a whole collection; a download into the working copy loses nothing, and an unattended client must not wait for a person after every schema change on the desktop |
| Where results go | Returned to Claude; Claude decides where to store them | The service knows nothing about the user's other tools |

---

## Architecture

```text
Phone (AnkiDroid) ──┐
Desktop Anki ───────┤  HTTPS (reverse proxy)
                    ▼
             SYNC_HOST_NAME ──► anki-sync :8080   (SYNC_BASE volume: collection + media)
                                      ▲
                                      │ anki-internal (plain HTTP, no internet)
                                      │
claude.ai connector ──► MCP_HOST_NAME ──► anki-mcp :8000
(chats, phone,                        │  working copy of the collection (disposable volume)
 scheduled tasks)                     │  outbound: GitHub OAuth, ElevenLabs API
                                      ▼
                         results returned to Claude
```

Every MCP operation: take the lock → sync from `anki-sync` → do the work → sync back, only if something changed → release. One operation at a time; the lock is a thread lock plus a file lock in the data directory, so it also holds against a second process on the same volume, and a call that cannot get it in 60 s fails with `busy`. A read that changed nothing does not sync back, so it cannot fail after it succeeded. A failed operation does not sync back, but nothing is rolled back either: what it had already changed stays in the working copy and goes out with the next call's first sync. A recording call also syncs once more in the middle (see "Audio and media"), so what it had written by then may be on the server already. When one of these later syncs fails while the working copy holds a change this call made, the `sync_failed` message says that the change is saved, will sync with the next call and must not be repeated.

Media is synced only by the calls that write it (`add_cards` with `record_audio`, `record_audio` without `dry_run`) and by `sync_now`, and only after a one-off first download has finished on the working copy. Read tools and startup never sync media (see "Audio and media").

---

## Global constraints (hard rules)

- Pin one `anki` package version in one place (`ANKI_VERSION` build arg) and use it for both images. It must match the desktop Anki version. Update server and clients together, never only one side.
- The server **never** uploads a full sync. When a normal sync says a full sync is required, the server downloads the collection again only if the working copy holds nothing unsynced (it is empty, or the last sync back succeeded and nothing changed since), logs the download and goes on. It does not download when the server's collection is empty (the library then asks for a full upload). In every other case the operation fails with `full_sync_required` and the user resolves it from the desktop.
- Note types and card templates are changed **only on the desktop**. MCP tools never touch models, templates or deck options.
- No delete tools. Suspend only.
- Never print, log or return secrets (sync password, OAuth secrets, ElevenLabs key).
- `MAX_SYNC_PAYLOAD_MEGS` stays at 100 or below (many proxies and CDNs reject larger request bodies).
- Containers get `mem_limit` values; defaults 192m for `anki-sync`, 384m for `anki-mcp`.
- Docs and comments in English.
- **Transport-agnostic core:** all logic (`phrases`, `stats`, `similar`, `cards`, `audio`, `collection`) lives in plain Python modules that know nothing about MCP. `server.py` is a thin MCP adapter over them, so a REST adapter for another client (e.g. a future learning app) can be added later without touching the logic. Results identify notes by Anki note id, so other systems can reference cards without copying them.

## Public repo rules

- **No personal data, ever:** no collection files (`*.anki2`, `*.apkg`, `*.colpkg`, media folders), no real cards, no hostnames, IPs, network subnets or schedules of a real deployment. `.gitignore` covers collection files, `.env`, `data/`, `docker-compose.override.yml`. Test fixtures are synthetic collections built in code.
- **Secrets only in `.env` on the server** and in the user's password manager; `.env.example` has placeholders.
- **Secret scanning in CI** (gitleaks or GitHub secret scanning with push protection) and Dependabot for pip, Actions and Docker.
- **License:** MIT.
- **Config, not hardcoding:** host names, allowed GitHub ids, note type and field names, deck names and tag lists come from env or `config.yaml` with defaults.
- **README for strangers:** what it does and why, architecture diagram, MCP tools, quick start with `docker-compose.dev.yml`, security model (OAuth allowlist, no delete, never a full upload), demo screenshots or GIF with synthetic data.

---

## Collection model (configurable, defaults shown)

The defaults match the author's collection; all of them are config values.

- `PARENT_DECK=Angielski`, subdecks for words and sentence cards.
- Note type `Basic + Audio`, fields: `Front` (native language + hint), `Back` (English + note), `Audio` (plain English text for TTS/ElevenLabs), `Nagranie` (`[sound:el_<hash>.mp3]`, empty until recorded). Configured as `FIELD_FRONT`, `FIELD_BACK`, `FIELD_AUDIO_TEXT`, `FIELD_AUDIO_FILE`.
- Cloze note type `Luka + Audio` for a mistake in one small word (a preposition, an article, a verb ending), fields: `Tekst` (the sentence with the word as `{{c1::word}}`), `Podpowiedz` (short native-language meaning), `Audio`, `Nagranie` (the same audio fields as above). Configured as `CLOZE_NOTE_TYPE`, `CLOZE_FIELD_TEXT`, `CLOZE_FIELD_HINT`.
- Front HTML: `<native sentence or meaning><br><small style='color:#888'>{FRONT_PROMPT}</small>`, optionally followed by a hint on a new line in brackets, small and grey, e.g. `<br><span style='color:#888;font-size:0.7em'>(użyj: make sure)</span>`.
- Back HTML, one of five variants:
  - word: `<b>english phrase</b><br><br><i>example sentence</i>`, optionally `<br><small>note</small>`;
  - sentence with a key phrase: `<b>English sentence.</b><br><br><small><b>key phrase</b> = native meaning</small>`;
  - sentence with a key phrase and a note: `<b>English sentence.</b><br><br><small><b>key phrase</b> = native meaning</small><br><small>note</small>`;
  - mistake: `<b>Correct sentence.</b><br><br><span style='color:#a33'>{WRONG_LABEL} <s>wrong sentence</s></span>`, optionally `<br><small>short rule</small>`;
  - sentence with a note: `<b>English sentence.</b><br><br><small>note</small>` (e.g. the learner's own version, or the word it replaces).
- Defaults: `FRONT_PROMPT=Powiedz po angielsku`, `WRONG_LABEL=Nie:`.
- Phrase tags (used by `daily_phrases`): `PHRASE_TAGS=slowa,slowo,zwrot,zwroty,fraza,lacznik,zamiennik,brakowalo,naturalniej,kolokacja`.
- `HARD_LAPSES=3`: a card with at least this many lapses counts as hard in `week_stats`.
- `MATURE_IVL=21`: a card with an interval of at least this many days is mature (passive phrases in `daily_phrases`, young/mature split and mature count in `week_stats`).
- `ACTIVE_TAG=aktywne`: the tag the user gives a phrase once it has been used actively (spoken or written in their own sentence). Notes without it are passive.
- `PASSIVE_N=4`, `FRESH_N=2`, `FAILED_N=2`: places in `daily_phrases` for the passive, fresh and failed groups; `0` turns a group off.
- `FRESH_MIN_IVL=7`: the smallest interval, in days, of a fresh phrase; it must be below `MATURE_IVL`.
- `MAX_AUDIO_PER_CALL=30`: the most notes one call of `record_audio` (or `add_cards`) records, a cost limit for the paid TTS API.

### Reading cards

One module turns a note into `en`, `pl` and `wrong`; `daily_phrases` and `week_stats` use it, and `add_cards` writes the same shapes.

- Basic note type: if the back has a key phrase (`<small><b>key phrase</b> = meaning</small>`), `en` = the key phrase and `pl` = its meaning. Otherwise `en` = the first bold text of the back (without bold text, the first line of the back, leaving out struck-through, small and italic text) and `pl` = the first line of the front without the prompt line and without a bracketed hint. HTML is stripped in both.
- Cloze note type: `en` = the audio text field (the full sentence), `pl` = the hint field. When the audio text field is empty, `en` = the cloze text field without the cloze markers. `find_similar` reads cloze notes the same way.
- `wrong` = the struck-through text on the back, if there is any; otherwise the field is left out.
- ElevenLabs file names: `el_` + first 16 hex chars of `sha1("{voice}|{model}|{speed}|{text}")` + `.mp3`, so recordings made by earlier tools are reused.

---

## MCP tools (contracts)

All tools sync first. All return JSON. Errors are explicit (`full_sync_required`, `sync_failed`, `busy`, `not_found`, `validation_error`). `busy`: another operation still held the collection when the lock timeout passed; nothing was done.

| Tool | Input | Output | Notes |
|------|-------|--------|-------|
| `search_notes` | `query` (Anki search syntax), `limit` (≤100) | `{total, notes:[{id, front, back, tags, deck, interval, lapses}]}`, HTML stripped | Read-only. `total` counts every match, also beyond `limit` |
| `get_notes` | `ids` (≤100) | full fields + tags + card stats | Read-only |
| `daily_phrases` | `date`, `n` (default 8), `exclude` (optional) | `[{id, en, pl, why}]` | Rules below |
| `week_stats` | `from`, `to` | `{reviews, per_day, avg, minutes, minutes_per_day, retention, retention_young, retention_mature, ratings:{again, hard, good, easy}, prev_week:{reviews, minutes, retention}, added, mature:{start, end}, by_deck:[{deck, reviews, retention}], by_note_type:[{note_type, reviews, retention}], hard:[{id, en, pl, wrong, lapses}], failed_this_week:[{id, en, pl, wrong}]}` | Rules below |
| `today_status` | none until phase 6, then `days` (forecast length, default 7, ≤30) | `{date, queue:{new, learning, review}, overdue, done, studied:{reviews, new, minutes}, forecast:{<date>: due}, new_waiting, last_review}` | Read-only. Rules below |
| `find_similar` | `text`, `native` (optional), `threshold` | `[{id, front, back, score}]` | rapidfuzz first; embeddings later if needed. `text` and `native` take at most 500 characters |
| `add_cards` | `deck`, `cards` (1–50, structured, see below), `record_audio` (default true) | `{added:[id], skipped:[{card, similar_to:[{id, score}]}]}`; with `record_audio` also `audio:{recorded, failed, remaining}` and `media` | Formats HTML per the collection model; skips duplicates. Records the first `MAX_AUDIO_PER_CALL` new notes, `remaining` counts the new notes beyond them. Refuses a card whose audio text is over 500 characters, so every card it writes can be recorded. With `record_audio` false, media is not synced |
| `update_note` | `id`, `fields` (front, back, audio text only) | updated note (as `get_notes`) + `audio_outdated` | Values are raw field content; for a cloze note `front` is the cloze text and `back` the hint. The note must still read to `en` and `pl`, and a new cloze text must keep every gap number the old one had, with something in each (at least one gap in any case), and a value must keep every media reference its field had, otherwise nothing is saved. `audio_outdated` is true when the audio text changed, or when front or back changed and no `audio` was passed. The audio file field changes only through `record_audio` |
| `suspend` / `unsuspend` | `note_ids` | counts | All cards of the notes |
| `add_tags` / `remove_tags` | `note_ids`, `tags` | counts | |
| `record_audio` | `note_ids` (≤100) or `query`, not both; `dry_run` (default false) | `{recorded, skipped, failed:[{id, reason}], remaining, media}`; on `dry_run` `characters` and no `media` | ElevenLabs, no interactive review. Default selection: notes of the basic and cloze note types under `PARENT_DECK` with an empty audio file field and an audio text, oldest first; notes whose input was rejected since the server started go behind the others, and over-length notes after them. `query` narrows that selection and never widens it; only `note_ids` re-record a filled field, so the tool is marked destructive. Only `[sound:el_…]` content of the audio file field is ever replaced: a note with anything else there is in `failed` (in `skipped` if it has no audio text), and so is a note whose audio text is over 500 characters, both without a request. At most `MAX_AUDIO_PER_CALL` notes per call; `remaining` counts the selected notes beyond them, so it reaches 0 when everything that can be recorded is, unless more notes are known to fail than one call takes; a caller stops when a call records nothing. `skipped` (no audio text) happens only with `note_ids`. `dry_run` changes and calls nothing, so the caller sees the cost first: the lists are empty, `remaining` counts every selected note, `characters` is what one call without `dry_run` would send to the API (notes that would fail for their field or length do not count) |
| `sync_now` | none | `{status, action, notes, cards, media}` | Diagnostics. Syncs media too, once initialised |

Fields that come in phase 6, not phase 2: `week_stats` `minutes_per_day`, `mature`, `by_deck` and `by_note_type`; `today_status` `forecast` and `studied`, with its `days` input. Callers must accept their absence until then.

### Audio and media

- Settings, from the environment only: `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, `ELEVENLABS_MODEL` (default `eleven_v4`), `ELEVENLABS_SPEED` (default `1.0`; the string as written goes into the file name). `MAX_AUDIO_PER_CALL` is part of the collection model. Without the key or the voice id audio is not configured: `add_cards` with `record_audio` and `record_audio` without `dry_run` fail with `validation_error` before anything is written.
- A recording is the plain text of the audio text field, named as in "Reading cards"; a note without that text is not selected by default and is `skipped` when passed in `note_ids`, and a file that is already in the media folder is reused without an API call. One recording is at most 500 characters of plain text; a longer one fails without a request. Only `[sound:el_…]` content (and whitespace) of the audio file field is ever replaced: a note with anything else there fails without a request, also when it appeared during the recording. When storing a file fails, what the write left under its name is removed. A failure is reported per note and takes nothing back; a failure that every following note would hit too (a rejected key, missing credits or an unknown voice: HTTP 401, 402, 404; or no answer at all: a connection failure or timeout) fails the rest of the batch too. The API key is never logged or returned. A note whose input was rejected (HTTP 400 or 422, or an empty answer) goes behind the others, before the over-length notes, in the default selection until it is recorded; this order is held in memory and is not kept across restarts.
- Order of a recording call: first all audio files are made and stored, with no note changed (the requests are slow). Then the working copy syncs again (for `add_cards` this uploads the new notes), each note is read again, and only its audio file field is set, only if its audio text is still the recorded one; then the call syncs back. A note whose text changed or that was deleted meanwhile is in `failed`. So an edit synced from a device during the recording is not overwritten.
- `media` is `synced`, `skipped_not_initialised`, `timeout` or `failed: <reason>`. Media syncs after the collection, so a failure or timeout (120 s) is reported, not raised: the notes exist, and the files wait for the next media sync.
- The first download is a one-off command, `python -m anki_bridge.media_sync` (`docs/operations.md`), run again after the working copy volume is wiped.
- Guard: no media sync starts while the working copy's media database lists a file that is missing or empty, or cannot be read, because that sync would delete the file on every device. A call that writes media then fails with `sync_failed` before writing anything; `sync_now` reports it in `media`.

### `daily_phrases` rules

1. Candidates are notes of the basic note type with any tag from `PHRASE_TAGS`, in `PARENT_DECK`, not suspended, not new. Cloze notes are never candidates: a gap in one word is not a phrase to use. A note whose `en` is a whole sentence is in no group either; the key phrase of a sentence card is not a sentence, so such a note stays. A note with an empty `en` or `pl` is in no group.
2. Three groups, in priority order:
   - failed: failed at least once in the last 7 days (`rated:7:1`), and the newest answer on any card of the note is not Again;
   - fresh: interval from `FRESH_MIN_IVL` to under `MATURE_IVL` days (7 to 20 with the defaults), not failed in the last 7 days;
   - passive: interval of at least `MATURE_IVL` days, no `ACTIVE_TAG`, not failed in the last 7 days: phrases the user recalls on a card but has not yet used actively. Moving them into active use is what the list is for, so they get the most places (rule 3).

   A note belongs to the first group it matches. A note failed in the last 7 days whose newest answer is still Again is in no group: it is being relearned. All groups are relative to today; `date` only seeds the order inside each group, so one date gives one list for an unchanged collection.
3. Filling the `n` places:
   - group by group in the order passive (`PASSIVE_N`), fresh (`FRESH_N`), failed (`FAILED_N`), until `n` items are chosen (`n=5` with the defaults: 4 passive, 1 fresh);
   - places left after that go to more passive, then more fresh; failed never exceeds `FAILED_N`, and a group with `0` places gets none;
   - then at least `ceil(5n/8)` (5 of 8) are multi-word expressions (two or more words in the first variant, not counting a leading "to" or article) when enough candidates exist: a chosen single word gives way to an unchosen expression of the same group (failed words first, then fresh, then passive), so the count per group never changes;
   - the result is ordered failed, fresh, passive.
4. `en` and `pl` come from "Reading cards" above. `en` contains no list separators: commas and semicolons turn into " / " between variants.
5. A candidate is dropped when its `en` matches a phrase in `exclude` (the caller passes what the user already chose in the last days) or an earlier candidate. Matching ignores case, punctuation, apostrophes and a leading "to", "be" or "to be".
6. `why` = `failed`, `fresh` or `passive`. Fewer than `n` items come back when the groups run out.

### `week_stats` rules

1. Scope: cards in `PARENT_DECK`. Days start at the collection's rollover hour; `from` and `to` are inclusive, cover at most 366 days and lie between the years 2000 and 2999.
2. `reviews`, `per_day`, `avg` (reviews divided by the days in the range), `ratings` (answers per button): every answer in the range. `minutes` and `minutes_per_day` (`{<date>: minutes}`): time spent answering, the sum of the answer times in the review log, rounded to whole minutes. `retention`: share of answers other than Again among answers to review cards. `retention_young` and `retention_mature`: the same, split by the interval the card had before the answer (under / at least `MATURE_IVL` days). Any retention is `null` when there were no answers to review cards. `prev_week`: `reviews`, `minutes` and `retention` for the same number of days just before `from`.
3. `added`: notes created in the range.
4. `mature`: not suspended notes with at least one mature card, counted at the start of `from` and at the end of `to`. A card's interval at a moment is the interval set by its last answer before it, from the review log, so a past range gives the same numbers later. The difference is how much of the vocabulary became long-term in the range.
5. `by_deck` and `by_note_type`: `reviews` and `retention` of the answers in the range, grouped by the card's current deck (full name, e.g. `Parent::Words`) and by note type; most reviews first. They show which source of cards holds and which keeps failing.
6. `hard`: notes with a not suspended card that has at least `HARD_LAPSES` lapses, most lapses first, at most 10. The value of a note (`lapses`) is that of its worst not suspended card.
7. `failed_this_week`: notes answered Again in the range, most failures first, at most 20.
8. `en`, `pl` and `wrong` come from "Reading cards" (cloze notes included).

### `today_status` rules

What the collection says about today, for an unattended check, without the user present.

1. Scope: cards in `PARENT_DECK`, not suspended and not buried (`forecast`, rule 6, and `last_review`, rule 8, are the exceptions). `date` is today's Anki day (it starts at the collection's rollover hour).
2. `queue`: what Anki would show today for `PARENT_DECK`, after today's answers and with the deck limits applied (the scheduler's counts for the deck).
3. `overdue`: review cards due before today.
4. `done`: `true` when `queue.learning` and `queue.review` are 0. New cards do not count: how many to learn a day is the user's setting. Limit: a due card moved to a filtered deck outside `PARENT_DECK` is not in `queue`, so `done` can be `true` while `overdue` counts it.
5. `studied`: today's answers (`reviews`), the cards among them answered for the first time ever (`new`) and the time spent (`minutes`, as in `week_stats`).
6. `forecast`: cards due on each of the next `days` days after today (the `days` input arrives with this field; 1 to 30, default 7; days with nothing due are listed with 0), by the current schedule (no simulation of future answers). It is Anki's own future due count for `PARENT_DECK` without suspended cards, so it counts review and learning cards, buried ones included; new cards are not in it.
7. `new_waiting`: all new cards in scope, i.e. the backlog of cards added but not yet studied. With `queue.new` the caller can tell how many days it lasts at today's limit.
8. `last_review`: time of the newest answer on any card of `PARENT_DECK`, suspended and buried ones included (ISO 8601, UTC), or `null`. The working copy only knows answers that devices have synced, so an old value tells the caller a device has probably not synced and today's numbers may be incomplete.

### `add_cards` input

`deck` is the full name of an existing deck: `PARENT_DECK` or one below it, not a filtered deck. A call takes 1 to 50 cards. Each card is one of:

- basic: `{native, en, hint?, key?: {en, native}, example?, wrong?, rule?, note?, audio?, tags}`, with exactly one of: `example` (+ `note`), a word card; `key` (+ `note`), a sentence with a key phrase; `wrong` (+ `rule`), a mistake card; `note` alone, a sentence with a note. The front is `native`, the prompt line and `hint`.
- cloze: `{cloze, hint, audio?, tags}`, where `cloze` is the sentence with `{{c1::…}}`; uses the cloze note type.

Texts take at most 500 characters; `tags` is a non-empty list of tags without spaces. A card that would not read back as written is refused (e.g. bracketed text in `native` of a card without `key` reads as a hint). The audio text field is `audio` when given, otherwise `en` (word cards: `en`, a full stop and `example`; cloze: the sentence without the markers). The audio text, given or derived, takes at most 500 characters.

The deck, every card, the note types and their fields are checked before the first note is added: on `validation_error` or `not_found` nothing is added.

A card is skipped as a duplicate when `find_similar` finds its sentence or native text (for a cloze card: the sentence without the markers, and the hint), or when its `key.en` (for a word card, its `en`) matches the `en` of any note under `PARENT_DECK` as "Reading cards" gives it, so word cards and key phrases form one pool; matching is as in `daily_phrases` rule 5. Each card is also compared with the ones added earlier in the same call. `similar_to` lists the matching notes (an exact phrase match scores 100).

Audio failures keep the notes: they are added first and recorded afterwards, and `record_audio` records what is left.

---

## Phases

### Phase 0. Preparation (about 15 minutes)

- [ ] AnkiDroid updated to the latest version; find its custom sync server setting.
- [ ] Note the desktop Anki version (Help → About). This is `ANKI_VERSION`.
- [ ] Create the public GitHub repo, MIT license, this file in `context/`.
- [ ] Create a GitHub OAuth App for the MCP server (callback URL decided in phase 2). Keep the client id and secret in a password manager.
- [ ] Generate the sync password; keep it in a password manager.

**Done when:** version noted, repo exists, secrets stored outside the repo.

### Phase 1. Sync server, locally (1 evening)

- [ ] `sync/Dockerfile`: python-slim, `pip install anki==${ANKI_VERSION}`, non-root user, `CMD python -m anki.syncserver`. Base it on the user-contributed Dockerfile in the Anki repo (`docs/syncserver`).
- [ ] `docker-compose.yml` (production shape, no host-specific values) and `docker-compose.dev.yml` (port published on localhost, local volume).
- [ ] `.env.example` with `SYNC_USER1`, `PASSWORDS_HASHED`, `SYNC_BASE=/data`, `SYNC_HOST=0.0.0.0`, `SYNC_PORT=8080`, `MAX_SYNC_PAYLOAD_MEGS=100`.
- [ ] In desktop Anki, create a **separate profile `test`** (never the main profile). Add 5 cards of the configured note type, one with an mp3. Point it at `http://localhost:8080/`.

**Done when:** the `test` profile syncs cards and media both ways, also after `docker compose down && up`.

### Phase 2. MCP server, read-only, locally (1–2 evenings)

- [x] `mcp/` package: FastMCP app, Streamable HTTP on `:8000`, `/health` endpoint.
- [x] Collection wrapper: working copy in a volume, process-wide lock, sync before/after every operation through `anki-internal` (`http://anki-sync:8080/`). Use the sync API of the pinned `anki` version (`sync_login`, `sync_collection` without media); verify the exact calls against that version's pylib. On "full sync required": download again when the working copy holds nothing unsynced (see the global constraints), otherwise raise `full_sync_required` and do nothing else.
- [x] Config loader (env + `config.yaml`) for the collection model above.
- [x] Tools: `search_notes`, `get_notes`, `week_stats`, `daily_phrases`, `today_status`, `find_similar`, `sync_now`; `week_stats` and `today_status` without the fields that come in phase 6.
- [x] OAuth with the GitHub provider; allowlist from `ALLOWED_GITHUB_LOGINS`.
- [x] Tests (pytest) on a synthetic collection built in the test: `daily_phrases` rules, HTML stripping, reading every back variant (key phrase preferred over the bold sentence), cloze notes excluded from `daily_phrases` and read from their own fields in `week_stats`, whole sentences left out of `daily_phrases` (key phrases of sentence cards kept), the group conditions (a failed note whose newest answer is Again left out, fresh from `FRESH_MIN_IVL`, `ACTIVE_TAG` excludes a note from passive), places per group (4/2/2, spare places to passive then fresh, never to failed beyond `FAILED_N`, `n` below the places, a count of 0 turns its group off), the expression swap inside a group, duplicates and `exclude` ignoring a leading "be", `week_stats` ratings, `HARD_LAPSES`, minutes, young/mature retention, `today_status` (queue with deck limits, overdue, `done`, `new_waiting`, `last_review` `null` on an empty collection), `search_notes` total, similarity threshold, full-sync guard (download again only with nothing unsynced, otherwise fail), auth rejection.
- [x] Manual check with MCP Inspector and Claude Code against the local stack.

**Done when:** tests pass; `daily_phrases` on a local copy of a real collection gives a sensible list (the copy never leaves the machine); a request without a token gets 401.

### Phase 3. Images and production compose (1 evening)

- [x] GitHub Actions: tests, then build both images on push to `main` and on tags, push to GHCR with `latest` and the commit SHA.
- [x] `scripts/deploy.sh <tag>`: set `IMAGE_TAG=<tag>` (a commit SHA) in `.env`, pull, `docker compose up -d`, wait for `/health`. Production runs a SHA, never `latest`; rolling back is deploying the previous SHA.
- [x] `scripts/dump-collection.sh`: consistent `sqlite3 .backup` of the collection and a copy of media from the `anki-sync` volume to a target directory given as an argument (never deletes and recreates the target). It comes here, not in phase 7, so a deployment can dump every night before phase 4 puts real data on the server.
- [x] Production compose: no published ports, `mem_limit`, `anki-sync` on `anki-internal` only plus the proxy network, `anki-mcp` on `anki-internal`, the proxy network and an outbound network. Reverse-proxy labels and network names come from `docker-compose.override.yml`, which is git-ignored; `docker-compose.override.example.yml` shows a Traefik example with placeholders.
- [x] Before the endpoint is public: the allowlist matches numeric GitHub user ids (`ALLOWED_GITHUB_IDS`) instead of logins, because a login can be registered again after a rename; client registrations at `/register` expire 30 days after registration (`CLIENT_REGISTRATION_TTL_SECONDS`), and the reverse proxy rate-limits `/register` (`docker-compose.override.example.yml`), since registration needs no authentication.
- [ ] Deployment to a real server follows the private deployment plan.

**Done when:** CI is green, images are public on GHCR, the stack starts from the images with only `.env` and an override file, and a dump from `scripts/dump-collection.sh` opens in Anki.

### Phase 4. Move the real collection (30–45 minutes)

- [ ] Before the move: the deployment runs `scripts/dump-collection.sh` every night, so real data is never on the server without a dump.
- [ ] Desktop: File → Create Backup; also copy the profile folder.
- [ ] Last sync with AnkiWeb on every device.
- [ ] Desktop main profile: set the sync URL to `https://${SYNC_HOST_NAME}/`, log in with the sync user, choose **Upload** on the full-sync prompt.
- [ ] AnkiDroid: same URL and user in the custom sync server setting, choose **Download**.
- [ ] Verify note count, suspended cards, media, and that a review done on the phone shows on the desktop after sync.
- [ ] Keep the AnkiWeb account as a fallback, unsynced, until phase 8 (`v1.0.0`). Never sync a device with it while the own server is in use.

**Done when:** both devices sync daily with the new server for a few days without full-sync prompts.

### Phase 5. Claude connector (about 30 minutes)

- [ ] claude.ai → Settings → Connectors → add custom connector with `https://${MCP_HOST_NAME}/mcp`; log in with GitHub.
- [ ] Test from the phone: "pokaż słowa dnia z Anki".
- [ ] Remove the local stdio Anki MCP server from Claude desktop.

**Done when:** Claude on the phone gets today's phrases with the computer off.

### Phase 6. Write tools and audio (1 evening)

- [x] `add_cards` with structured input (see "`add_cards` input"), `find_similar` and key-phrase duplicate check (skip and report duplicates), HTML formatting per the collection model, read back by the same "Reading cards" module.
- [x] `update_note`, `suspend`/`unsuspend`, `add_tags`/`remove_tags`.
- [x] Turn media sync on, with a guard first: a working copy whose media database lists files that are missing from the media folder must not sync media (it would delete them on the server and on every device). Test that case.
- [x] Decide whether read tools still sync back after the read: today a failed second sync loses an already read result. Decided: a call syncs back only when something changed.
- [x] `record_audio`: ElevenLabs with the file naming above; store mp3 through the collection's media API; `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, model and speed in `.env`. `add_cards` records audio for new cards by default.
- [x] Fields deferred from phase 2: `week_stats` `minutes_per_day`, `mature` (at the start and end of the range, from the review log), `by_deck`, `by_note_type`; `today_status` `forecast` and `studied` (`studied.new` only for first answers).
- [x] Tests for formatting of every card variant of both note types (a card written by `add_cards` reads back to the same `en`, `pl` and `wrong`), duplicate skipping, the `record_audio` limit and `dry_run`, the deferred fields, and the absence of delete operations.
- [x] Deploy these tools only once the deployment's backups and monitoring work: they are the first that change the real collection.

The ticked steps are implemented and tested in the repo. The local manual checks (local stack, a real ElevenLabs key, media at about 3.5 times the real size) passed, and so did the checks on the server and the phone (2026-12-13; the per-call recording limit on 2026-12-14). They are listed in `context/archive/2026-12-14-m5-write-tools-audio/plan.md`.

**Done when:** after a voice conversation on the phone, "dodaj karty do Anki" adds cards, skips a known duplicate, and the new cards play ElevenLabs audio after the next sync.

### Phase 7. Operations

Backups, monitoring and scheduled Claude tasks are deployment-specific and live in the private deployment plan. This repo only provides what they need:

- [x] Restore of a dump made by `scripts/dump-collection.sh` (phase 3) into a throwaway sync server.
- [x] `/health` returns 200 only when the sync server answers; documented expected statuses for uptime checks (`/health` 200, `/mcp` without token 401).
- [x] `docs/operations.md`: backup, restore and upgrade procedure in general terms.

**Done when:** a restore of a dump into a throwaway sync server lets the `test` profile sync from it.

Met by the smoke test, where a new client downloads the restored dump on every push, and by a manual check with a separate desktop profile against a throwaway server.

### Phase 8. Make it showable (1 evening, after 2 weeks of stable use)

- [ ] README per "Public repo rules".
- [ ] Demo: GIF or screenshots of Claude adding cards and returning today's phrases, with synthetic data only.
- [ ] Badges: CI, license, latest image.
- [ ] Release `v1.0.0` with a changelog.
- [ ] Optional: a short write-up (problem, architecture, what was learned about MCP and self-hosting Anki).

**Done when:** a stranger understands the project from the README in 2 minutes and runs the dev stack with one command.

---

## Repo layout (target)

```text
anki-bridge/
├── context/
│   ├── 2026-12-04-anki-bridge-plan.md   ← this file
│   ├── changes/               ← in-flight changes (research, plan, reviews)
│   ├── archive/               ← finished changes
│   └── foundation/            ← living docs (e.g. lessons)
├── docs/
│   └── operations.md
├── sync/Dockerfile
├── mcp/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── anki_bridge/
│   │   ├── server.py          ← FastMCP app, tools, /health
│   │   ├── config.py          ← env + config.yaml
│   │   ├── collection.py      ← working copy, lock, sync, full-sync guard
│   │   ├── phrases.py         ← daily_phrases rules
│   │   ├── stats.py           ← week_stats, today_status
│   │   ├── similar.py         ← find_similar
│   │   ├── cards.py           ← HTML formatting, add/update
│   │   └── audio.py           ← ElevenLabs
│   └── tests/
├── docker-compose.yml
├── docker-compose.dev.yml
├── docker-compose.override.example.yml
├── config.example.yaml
├── .env.example
├── scripts/deploy.sh
├── scripts/dump-collection.sh
├── LICENSE
└── .github/workflows/ci.yml
```

---

## Risks and rollback

| Risk | Mitigation |
|------|------------|
| Full sync overwrites the real collection | Server never uploads a full sync; migration only in phase 4 with backups; schema changes only on desktop |
| Client and server `anki` versions drift | One `ANKI_VERSION`; update the server image in the same week as the desktop |
| Endpoint exposed without auth | OAuth allowlist; uptime check expects 401 without a token |
| Personal data leaks into the public repo | `.gitignore`, synthetic fixtures, secret scanning, deployment details only in the private plan |
| A wrong `record_audio` call records the whole collection with a paid API | `MAX_AUDIO_PER_CALL`, `dry_run` |
| Something goes wrong before `v1.0.0` (phase 8) | Point the devices back to AnkiWeb, restore the desktop backup, full upload to AnkiWeb |

## Open questions

- Keep the old local ElevenLabs script for manual use, or retire it after phase 6?
- Later, optional: a small Rust CLI (`ankictl today`, `ankictl add`) talking to `anki-mcp`.
