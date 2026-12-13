# Operations

Run every command from the repository root, on the server unless a section says otherwise. Replace names in `<angle brackets>`.

## Backup

```sh
scripts/dump-collection.sh <existing-target-dir>
```

The script writes a consistent copy of every sync user's data. It stops `anki-sync` for the copy and starts it again on exit if it was running. Meanwhile (a few seconds) tool calls cannot sync, and `/health` of `anki-mcp` answers 503.

The layout is the server's: `<dir>/<user>/{collection.anki2,media.db,media/}`. The files belong to the user who ran the script. Keep the directory outside the checkout: it holds your collection.

The target is never wiped, so media files accumulate in a reused one. For a dump that you may restore, use a new, empty directory: a reused one restores media files that the restored `media.db` does not list.

The script prints one line per user and then `dump written to <dir>`. It exits non-zero when it fails: 2 for a missing argument or directory, 1 when there is no user folder, a user's copy failed (a `failed:` line) or `anki-sync` could not be started again. Folders whose name starts with `.` are reserved for restores and are not dumped.

A dump does not contain:

- `.env`: keep a copy separately, and keep it safe, because it holds secrets.
- Sign-ins (the `mcp-auth` volume): without them the connector signs in again.
- The `anki-mcp` working copy: it needs no backup, since it can be downloaded again.

Copying dumps off the server is up to the deployment.

## Restore

Restore a dump to bring the sync server back to the state it had when the dump was taken, after data was lost or damaged. Everything synced since then is replaced. If you want to keep the current state, dump it first: the folders that a restore moves aside are not part of any backup.

The server must have the dump's sync user (the folder name in the dump is the user name in `SYNC_USER1`).

Do not run a restore while a dump, a deploy or another restore is running, including scheduled ones: nothing locks them out, and a dump that ends in the middle of a restore starts `anki-sync` again. Do not restore a dump whose script exited non-zero: it may be incomplete.

```sh
scripts/restore-collection.sh <dump-dir>
```

The script first checks that the dump has at least one user folder, that each holds `collection.anki2` and `media.db`, that neither has a non-empty `-wal` or `-journal` file next to it (a raw copy, not a dump), and that no user or `media` folder is a symbolic link; otherwise it stops nothing and exits non-zero. It then stops `anki-mcp` and `anki-sync`, puts each user folder of the dump into the sync server's volume, and starts again the services that were running or restarting. If `anki-sync` was not, it says that the server stays stopped. An existing folder is not deleted: it is moved aside as `.<user>.before-restore-<UTC time>`. Users that are not in the dump are left alone, and the `anki-mcp` working copy is not touched.

For each user it prints `<user>: restored with <n> media files, previous folder moved to <name>` (or `no previous folder`), and at the end `restored from <dir>`. If a user fails, it prints a `failed:` line and exits non-zero; other users in the dump may already have been restored.

After a failed or interrupted run (for example a reboot), list the volume before you start the server:

```sh
docker compose run --rm -T --no-deps --entrypoint ls anki-sync -A /data
```

Every `<user>` must be there: without it the server serves an empty collection. If one is missing, run the restore again, or rename its `.<user>.before-restore-<UTC time>` back as under [Undoing a restore](#undoing-a-restore).

### Procedure

Keep this order, so that no tool call syncs the old working copy against the restored server.

1. Remove the `anki-mcp` container and the `mcp-data` volume. These are the first commands of the [wipe procedure](#media-sync-refused), and they discard anything the working copy has not synced:

   ```sh
   docker compose rm --stop --force anki-mcp
   docker volume ls --filter label=com.docker.compose.volume=mcp-data  # full volume name
   docker volume rm <full volume name>
   ```

2. Restore. `anki-mcp` is not running, so the script starts only `anki-sync` again:

   ```sh
   scripts/restore-collection.sh <dump-dir>
   ```

3. Download the working copy again, as in [Media](#media), and start `anki-mcp`. `anki-sync` must be running; if it was stopped before the restore, start it first with `docker compose up -d --no-build --wait anki-sync`.

   ```sh
   docker compose run --rm --no-deps anki-mcp python -m anki_bridge.media_sync
   docker compose up -d anki-mcp
   ```

If you skip steps 1 and 3, the first tool call after the restore fails once with `sync_failed` and the next one recovers. What then happens to the working copy's media is untested.

### Your devices afterwards

On a device that synced before the restore, expect the next sync to fail with a message that asks you to run Check Database, and the sync after that to offer a full sync. Desktop Anki shows this sequence; other clients such as AnkiDroid are expected to show it too, each in its own words. Desktop Anki labels the buttons **Download from AnkiWeb** and **Upload to AnkiWeb** also with a self-hosted server.

- Choose **Download** to get the restored state. It discards whatever that device had not synced.
- Choose **Upload** only on the one device whose copy should win. This undoes the restore for everything that device holds.

### Undoing a restore

The folder that was moved aside can be put back. Do step 1 of the procedure above, then stop the sync server and list the volume:

```sh
docker compose stop anki-sync
docker compose run --rm -T --no-deps --entrypoint ls anki-sync -A /data
```

Move the restored folder aside, then rename the old one back. Its write-ahead log files travel with it. If `.<user>.undone-restore` is left from an earlier undo, [remove it](#removing-moved-aside-folders) first: the first command fails while it exists.

```sh
docker compose run --rm -T --no-deps --entrypoint mv anki-sync -T /data/<user> /data/.<user>.undone-restore
docker compose run --rm -T --no-deps --entrypoint mv anki-sync -T /data/.<user>.before-restore-<UTC time> /data/<user>
```

List the volume again and make sure that `<user>` is there: without it the server serves an empty collection. Then start the server and do step 3:

```sh
docker compose up -d --no-build --wait anki-sync
```

Devices that synced since the restore go through the same full sync prompt.

### Removing moved-aside folders

Nothing removes them automatically. Once you are satisfied with the restore, list the volume and remove the folders you no longer need (`.<user>.before-restore-<UTC time>`, or `.<user>.undone-restore` after an undo):

```sh
docker compose run --rm -T --no-deps --entrypoint ls anki-sync -A /data
docker compose run --rm -T --no-deps --entrypoint rm anki-sync -r /data/.<user>.before-restore-<UTC time>
```

A `.<user>.restoring` folder is left over from a failed restore and can be removed the same way. Never remove a folder whose name does not start with `.`: that is a user's live data.

### Checking a backup on a throwaway server

Do this on your own computer, never on the server: the local stack uses the same project, container and volume names as a deployment.

1. In `.env` (copied from `.env.example`), set `SYNC_USER1` to the dump's sync user; `scripts/hash-password.py <user>` prints the line. The password may be a new one.
2. Point `docker compose`, including the calls inside the scripts, at the development files, start only the sync server and restore:

   ```sh
   export COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml
   docker compose up -d --build --wait anki-sync
   scripts/restore-collection.sh <dump-dir>
   ```

3. In desktop Anki, create a separate profile (never use your main one), set `http://127.0.0.1:8080/` (or your `DEV_SYNC_PORT`) as its self-hosted sync server, log in and sync. Choose **Download** if asked.
4. Compare the numbers of notes and cards with what you expect, and check that media plays.

The restored copy is your real data: keep it on this machine, and do not point that profile at any other server. Run `unset COMPOSE_FILE` when you are done.

## Upgrade and rollback

```sh
scripts/deploy.sh <full commit SHA on origin/main>
```

The script needs `.env`, no local changes to tracked files, and a commit that is on `origin/main`, given as the full lowercase SHA of the repository's object format (64 hex characters; 40 in a SHA-1 clone). No branch names or short SHAs.

It checks out the commit, sets `IMAGE_TAG` in `.env`, pulls the images, starts the stack and waits for the healthchecks. On success it prints `deployed <sha>`.

Images exist only for commits that CI pushed: from `main` and `v*` tags, after the smoke test passed. If the pull fails, the script restores the previous checkout and `.env` and exits non-zero.

If the stack does not become healthy, the script does not roll back by itself. It prints `<sha> did not become healthy` and the command with the previous SHA; run that command. A rollback is the same command as a deploy.

### Changing the `anki` version

The version is `x-anki-version` in `docker-compose.yml`, and it must match your clients:

1. [Dump](#backup) into a new, empty directory before you deploy.
2. Deploy, and update the desktop and phone clients together with the server.
3. If you have to roll back across the version change, deploy the previous SHA and then [restore](#restore) the dump from step 1. A SHA from before `scripts/restore-collection.sh` was added does not have the script: take it with `git show <newer SHA>:scripts/restore-collection.sh > scripts/restore-collection.sh`, run it with `sh`, and delete it afterwards. Whether an older server opens a collection written by a newer version is untested.

## Monitoring

Both checks go to `anki-mcp` and need no token. `<MCP_BASE_URL>` is its public URL, the value of `MCP_BASE_URL` in `.env`.

```sh
curl -i "<MCP_BASE_URL>/health"
curl -i -X POST "<MCP_BASE_URL>/mcp"
```

| Request | Expected answer |
| --- | --- |
| `GET /health` | 200 `{"status":"ok"}`; 503 `{"status":"sync_server_unreachable"}` when the sync server does not answer |
| `POST /mcp` without a token | 401 with a `WWW-Authenticate` header that carries `resource_metadata` |

- `/health` waits up to 3 s for the sync server, so the check's timeout must be longer than that.
- `GET` and `HEAD /mcp` answer 405, so they do not test the token check. Use `POST`.
- A few seconds of failure are expected during a dump (503), and during a deploy or a restore (503, or the reverse proxy's own error while `anki-mcp` is down). After a restore, `anki-mcp` stays down until the [procedure](#procedure) has finished.

These are the answers of the server itself. The reverse proxy should pass them through unchanged.

## Media

Tool calls sync media only after a one-off first download has finished on the `anki-mcp` working copy. Run it:

- after the first deployment of a version with media sync,
- again whenever the `mcp-data` volume has been wiped.

With `anki-sync` running:

```sh
docker compose run --rm --no-deps anki-mcp python -m anki_bridge.media_sync
```

This starts a separate container on the same volume, so the download's memory never counts against the running server. The command has no time limit. On success it prints the number of files in the media folder; on failure it prints `ERROR:` with an error code and exits non-zero, and you can run it again.

While it runs it holds the working copy's lock: a tool call that waits longer than the lock timeout (60 s) fails with `busy`, and nothing is done.

### `skipped_not_initialised`

A media outcome of `skipped_not_initialised` (for example in the `media` field of `sync_now`) means the command has not finished on this volume, or the media database has disappeared since. Run the command.

### Media sync refused

The message "Media cannot be synced safely" means the working copy's media database lists files that are missing or empty in its media folder, or the database cannot be read. Syncing such a copy could delete those files on the server and then on every device.

Do not try to repair the media database or the folder. Wipe the working copy volume and download it again:

```sh
docker compose rm --stop --force anki-mcp
docker volume ls --filter label=com.docker.compose.volume=mcp-data  # full volume name
docker volume rm <full volume name>
docker compose run --rm --no-deps anki-mcp python -m anki_bridge.media_sync
docker compose up -d anki-mcp
```

Wiping discards anything the working copy has not synced yet, such as files left behind by a media sync that failed or timed out. Sign-ins are kept: they live in a separate volume.
