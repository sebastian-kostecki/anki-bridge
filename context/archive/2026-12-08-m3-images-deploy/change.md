---
change_id: m3-images-deploy
title: CI, GHCR images and deploy scripts for anki-bridge (phase 3)
status: archived
created: 2026-12-08
updated: 2026-12-08
archived_at: 2026-12-08T11:14:44Z
---

## Notes

w bridge: faza 3 z context/2026-12-04-anki-bridge-plan.md (CI i obrazy w GHCR, scripts/deploy.sh, scripts/dump-collection.sh, docker-compose.override.example.yml, utwardzenie logowania). Wdrożenie na VPS (fazy A–B w infra) to osobny krok po scaleniu. Pytaj po polsku.

## Deviations from the plan

- The repository uses the SHA-256 object format, so a full commit SHA is 64 hex characters, not 40. `deploy.sh` reads the expected length from the repository instead of the plan's fixed 40; `smoke.sh` also checks that a SHA of the wrong length is refused. CI sets `GIT_DEFAULT_HASH=sha256`, because `actions/checkout` otherwise creates a SHA-1 repository and cannot fetch any commit.
- `dump-collection.sh` runs its container as root and chowns the output to the invoking user: the sync server writes `collection.anki2` with mode 600, so the plan's "run as the invoking user, no chown" cannot read it.
