# Operations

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
