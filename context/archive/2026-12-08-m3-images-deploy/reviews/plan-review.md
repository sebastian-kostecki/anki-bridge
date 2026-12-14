<!-- PLAN-REVIEW-REPORT -->
# Plan Review: Images, deploy and dump scripts (phase 3)

- **Plan**: context/changes/m3-images-deploy/plan.md
- **Mode**: Deep
- **Date**: 2026-12-08
- **Verdict**: REVISE (SOUND after fixes)
- **Findings**: 1 critical, 5 warnings, 2 observations

## Verdicts

| Dimension | Verdict |
|-----------|---------|
| End-State Alignment | FAIL |
| Lean Execution | PASS |
| Architectural Fitness | WARNING |
| Blind Spots | WARNING |
| Plan Completeness | WARNING |

## Grounding

10/10 paths ✓, 5/5 symbols ✓ (`sub` claim and `_client_registration_ttl_seconds` in fastmcp 4.2.7, `x-anki-version`, `missing_server_settings`, `hash-password.py`), brief↔plan ✓, Progress↔Phase ✓ (19/19 rows).

Checked against real behaviour: `docker compose stop anki-sync` does not stop `anki-mcp`; `compose run` ignores `container_name`; the registration TTL is renewed on every token exchange and refresh.

## Findings

### F1 — Dump with immutable=1 skips the WAL and reads stale data

- **Severity**: ❌ CRITICAL
- **Impact**: 🔎 MEDIUM — real tradeoff; pause to reason through it
- **Dimension**: End-State Alignment
- **Location**: Critical Implementation Details (dump); Phase 3 §1, §2
- **Detail**: The plan assumed the WAL is checkpointed on a clean shutdown. Tested with anki 26.09.5: `docker stop` ends the sync server by SIGTERM (exit 143) without closing the collections; `collection.anki2-wal` and `media.db-wal` stay non-empty (WAL with exclusive locking, no `-shm`). Read with `immutable=1`, the collection missed the last note and `media.db` had no tables. The smoke test's `check-dump` would not catch the `media.db` case.
- **Fix A ⭐ Recommended**: Copy each database with its `-wal` to a temp dir in the dump container, open the copy normally, `backup()` into the target; `check-dump` asserts the mp3 has a row in the dumped `media.db`.
  - Strength: Correct after any kind of stop, including a crash or OOM kill; tested (copy gave the full data).
  - Tradeoff: Temporary disk inside the container of the size of the databases.
  - Confidence: HIGH — measured.
  - Blind spot: None significant.
- **Fix B**: Make the sync server checkpoint on stop (`stop_signal: SIGINT` or a wrapper).
  - Strength: Keeps the in-place read.
  - Tradeoff: Still wrong after a crash or OOM kill.
  - Confidence: LOW — shutdown behaviour of the sync server on SIGINT unverified.
  - Blind spot: rslib sync server shutdown path.
- **Decision**: FIXED (Fix A)

### F2 — "Sync volume read-only" in compose run is silently dropped

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Blind Spots
- **Location**: Phase 3 §1
- **Detail**: Tested on Compose v2.39: `docker compose run -v sync-data:/data:ro` is ignored when the service already mounts `sync-data:/data`; one rw mount remains and writes succeed. A different target (`sync-data:/src:ro`) is read-only, and the project prefix is resolved.
- **Fix**: Mount the volume at `/src:ro` and read only from `/src`.
- **Decision**: FIXED

### F3 — CI pushes images without waiting for gitleaks; images job has no uv

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: End-State Alignment
- **Location**: Phase 5 §1
- **Detail**: The end state promises the push only after tests and gitleaks, but `images` needed only `test`. `smoke.sh` needs uv through `ensure_venv`, which only the `test` job set up.
- **Fix**: `images` needs `test` and `secrets` and sets up uv.
- **Decision**: FIXED

### F4 — config.yaml would accept allowed_github_ids, against the config design

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Architectural Fitness
- **Location**: Phase 1 §1, §3; Testing Strategy
- **Detail**: `config.py` takes server settings from the environment only and `_read_yaml` accepts only model keys; neither the login allowlist nor the redirect URIs are read from yaml today.
- **Fix**: Environment only; a yaml key `allowed_github_ids` is refused as unknown.
- **Decision**: FIXED

### F5 — ALLOWED_GITHUB_LOGINS migration loose ends; criterion 1.2 could not pass

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Completeness
- **Location**: Phase 1 §4, Success Criteria 1.2; Migration Notes
- **Detail**: `git grep ALLOWED_GITHUB_LOGINS` always hits this plan and the ticked phase 2 line of the bridge plan. Compose no longer passes the old variable, so in Docker the "replaced by" error never fires (the server reports the new variable as missing). `CLAUDE.md` and the bridge plan's constraints still say "allowed GitHub logins".
- **Fix**: Grep excludes `context/`; Migration Notes corrected; Phase 1 §4 updates the rule in `CLAUDE.md` and the bridge plan.
- **Decision**: FIXED

### F6 — Dump container user and chown unspecified

- **Severity**: ⚠️ WARNING
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Completeness
- **Location**: Phase 3 §1
- **Detail**: The sync image runs as uid 1000; restoring ownership needs root, and writing into a target owned by another uid fails.
- **Fix**: `compose run --user "$(id -u):$(id -g)"`, no chown.
- **Decision**: FIXED

### F7 — Smoke env file is missing ANKI_SYNC_USER and ANKI_SYNC_PASSWORD

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Plan Completeness
- **Location**: Phase 3 §3
- **Detail**: `missing_server_settings` requires both; without them `anki-mcp` does not start and `up --wait` fails. `hash-password.py` reads the password from stdin when it is not a tty.
- **Fix**: Add both variables; pipe the same random password into `hash-password.py`.
- **Decision**: FIXED

### F8 — Push the smoke-tested images instead of rebuilding

- **Severity**: 💡 OBSERVATION
- **Impact**: 🏃 LOW — quick decision; fix is obvious and narrowly scoped
- **Dimension**: Lean Execution
- **Location**: Phase 5 §1
- **Detail**: A second build with `push: true` reuses layers, but the manifest can differ (attestations on push, not on load). Tagging and pushing the loaded images is simpler and publishes exactly what was tested.
- **Fix**: `docker tag` + `docker push` after the smoke test.
- **Decision**: FIXED
