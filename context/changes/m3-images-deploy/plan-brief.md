# Images, deploy and dump scripts (phase 3) — Plan Brief

> Full plan: `context/changes/m3-images-deploy/plan.md`

## What & Why

Phase 3 of `context/2026-12-04-anki-bridge-plan.md`: images built and smoke-tested in GitHub Actions and published on GHCR, a deploy script that runs one commit SHA, a dump script for nightly backups, an override example for a reverse proxy, and login hardening. Small servers should only pull images, real data must never sit on a server without a dump (phase 4), and the MCP endpoint must be hardened before it is public.

## Starting Point

`docker-compose.yml` already has the production shape (no published ports, memory limits, an internal network, GHCR image names with `IMAGE_TAG`), but no healthchecks. There is no CI, Dependabot or secret scanning. Auth matches GitHub logins, and client registrations never expire.

## Desired End State

Every push to `main` tests the code, builds both images, starts them as a stack, syncs a synthetic collection in, dumps it and opens the dump, and only then publishes the images as `<full sha>` and `latest`. A server deploys with `scripts/deploy.sh <sha>`, which puts repo files and images on the same commit and waits until both containers are healthy. `scripts/dump-collection.sh <dir>` writes a consistent copy of the collection and media. Only allowlisted numeric GitHub ids get in.

## Key Decisions Made

| Decision | Choice | Why (1 sentence) |
| --- | --- | --- |
| What `deploy.sh` does with git | `git checkout --detach <sha>` on the server, then images of the same SHA | Compose and images always come from one commit, and a rollback restores both |
| Image tags | Full 40-char SHA + `latest` on `main`; SHA + tag name on `v*` | Unambiguous, and the same value serves `git checkout` and `IMAGE_TAG` |
| Waiting for health | Compose healthchecks (Python `urllib` on `/health`) + `up --wait` | Docker itself shows the state, which later monitoring can also use |
| Allowlist | `ALLOWED_GITHUB_IDS` (numeric `sub`) replaces logins | A login can be registered again after a rename; an id cannot |
| `/register` | 30-day TTL in code + Traefik rate limit in the override example | Abandoned registrations expire; an active connector renews its registration |
| Testing scripts | Smoke test of the real stack in CI + shellcheck | The "dump opens in Anki" criterion and the healthchecks are checked on every push |
| CI extras | Dependabot (pip, Actions, Docker) + gitleaks; secret scanning on in the repo settings | The plan's public-repo rules; no ruff, no arm64 |
| Dump while running | Stop `anki-sync` for a few seconds, copy, start it again | Measured: the running sync server holds an exclusive lock on its databases |

## Scope

**In scope:** login hardening; healthchecks; `docker-compose.override.example.yml`; `scripts/lib.sh`, `dump-collection.sh`, `smoke.sh` + `smoke_client.py`, `deploy.sh`; `.github/workflows/ci.yml`, `.github/dependabot.yml`; `.env.example`, `CLAUDE.md` and the bridge plan updated; GHCR packages public.

**Out of scope:** deployment to a real server (private plan, after the merge); ruff; arm64; restore and `docs/operations.md` (phase 7); README (phase 8); automatic rollback in `deploy.sh`.

## Architecture / Approach

CI: `test` (pytest) and `secrets` (gitleaks) run in parallel; after both pass, `images` builds both images locally, runs `scripts/smoke.sh` against them (Compose with a throwaway env and project name, a synthetic upload through the published sync port, checks from inside `anki-mcp`, dump, open the dump), then tags and pushes exactly those images to GHCR on push events only. On the server, `deploy.sh <sha>` checks the SHA, does fetch, `checkout --detach`, `IMAGE_TAG` in `.env`, `pull` (restoring the previous state if this fails) and `up --wait`. The dump runs in a throwaway container from the sync image as the invoking user, with the volume mounted read-only at `/src`; it copies each database with its `-wal` to a temp dir and opens the copy normally, because stopping the server does not checkpoint the WAL.

## Phases at a Glance

| Phase | What it delivers | Key risk |
| --- | --- | --- |
| 1. Login hardening | Id allowlist, 30-day registration TTL, tests | TTL set through a private FastMCP attribute (guarded so an upgrade fails loudly) |
| 2. Compose and helpers | Healthchecks, `depends_on` on health, override example, `scripts/lib.sh` | `start_interval` needs a recent Docker Engine |
| 3. Dump and smoke | `dump-collection.sh`, `smoke.sh`, `smoke_client.py` | Fixed container names: the smoke test cannot run next to the dev stack |
| 4. Deploy | `deploy.sh <sha>` with refusals and restore after a failed pull | The script rewrites itself on checkout (body in `main()`) |
| 5. CI and hygiene | Workflow, GHCR push, Dependabot, gitleaks, manual settings | Packages start out private on GHCR and need a manual switch |

**Prerequisites:** Docker with Compose v2 and uv locally; shellcheck; access to the repo settings on GitHub.
**Estimated effort:** about 2–3 sessions across 5 phases; Phase 5 ends after the merge, once CI on `main` is green.

## Open Risks & Assumptions

- The sync server's exclusive lock and file layout were checked with the pinned `anki` version; an upgrade could change them, and the smoke test would show it.
- A connector unused for over 30 days has to be connected again (daily scheduled tasks keep it active).
- `deploy.sh` can only be tested end to end from GHCR after the first push to `main`, so that check is in Phase 5.

## Success Criteria (Summary)

- CI on `main` is green, and both images pull from GHCR anonymously by commit SHA.
- `scripts/deploy.sh <sha>` in a throwaway clone starts a healthy stack from GHCR; a dump opens in Anki.
- Only the allowlisted GitHub id gets past `/mcp`.
