# anki-bridge: context for Claude Code

Self-hosted Anki sync server (`sync/`) plus an MCP server (`mcp/`) that lets Claude use an Anki collection without desktop Anki running.

**Source of truth:** `context/2026-12-04-anki-bridge-plan.md` (phases, MCP tool contracts, collection model, hard rules). Read it before changing code; work phase by phase.

## Hard rules

- **This repo is public.** No personal data, ever: no collection files or real cards, no hostnames, IPs, subnets, schedules or other details of a real deployment, no secrets. Test fixtures are synthetic collections built in code. Describe deployment generically ("the server", "the reverse proxy").
- No delete tools; suspend only. The server never uploads a full sync. It downloads one only into its working copy when that copy holds nothing unsynced, and not when the server's collection is empty (the library then asks for a full upload); otherwise it fails with `full_sync_required` and does nothing else.
- MCP tools never touch note types, templates or deck options.
- The `anki` version is pinned once, in `docker-compose.yml` (`x-anki-version`), for both images and the tests. Never pin it anywhere else.
- Transport-agnostic core: logic lives in plain modules (`phrases`, `stats`, `similar`, `cards`, `collection`, ...); `server.py` is a thin MCP adapter. Results identify notes by Anki note id.
- Config, not hardcoding: hosts, allowed GitHub ids, note type, field, deck and tag names come from env or `config.yaml`.
- Never print, log or return secrets (sync password, OAuth secrets, ElevenLabs key).
- Docs and comments in English. LF line endings (`.gitattributes`).

## Commands

```bash
scripts/test.sh [pytest args]     # tests with the pinned anki version; needs uv
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build   # local stack
scripts/hash-password.py          # prints the SYNC_USER1 line for .env (password from a prompt)
scripts/smoke.sh [--build]        # starts the production compose from its images and checks it (needs Docker)
scripts/deploy.sh <sha>           # deploys one commit on the server (repo files + images from that SHA); rollback = the previous SHA
scripts/dump-collection.sh <dir>  # consistent copy of the sync server's data into <dir>; stops anki-sync for a few seconds
scripts/restore-collection.sh <dir>  # restores a dump into the sync server's volume; moves old folders aside; stops anki-sync and anki-mcp while it runs
```

CI (`.github/workflows/ci.yml`) runs the tests, a secret scan and the smoke test on every push and pull request; images are pushed to GHCR only from `main` and `v*` tags, and only the images the smoke test just passed.

Copy `.env.example` to `.env` and `config.example.yaml` to `config.yaml` for local runs; both copies are git-ignored.

## Layout

- `sync/`: sync server image (`python -m anki.syncserver`, non-root).
- `mcp/anki_bridge/`: FastMCP app (`server.py`), GitHub OAuth allowlist (`auth.py`), config, collection wrapper (lock, sync, full-sync guard), tool logic modules.
- `mcp/tests/`: pytest on synthetic collections.
- `context/`: 10xDevs workflow. `changes/<change-id>/` for in-flight work (research, plan, reviews), `archive/` when done, `foundation/` for living docs. Everything here is committed, so the public-repo rules apply to it too. Paths are relative to this repo, also when Claude runs from a parent directory.

## Git

- One branch per change, named after the change id; merge to `main` after review.
- Commit subject in the imperative ("Add ...", "Fix ..."), body as short bullets on what and why.
