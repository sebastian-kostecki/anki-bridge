"""One-off command: the first media download, outside any tool call.

    python -m anki_bridge.media_sync

Run it once after the working copy volume is created or wiped. It waits for the
lock and for the download without a time limit, so it never meets a connector
timeout; until it has finished, tool calls do not sync media. It prints file
counts only.
"""

from __future__ import annotations

import logging
import sys

from .collection import WorkingCopy
from .config import load_settings, missing_server_settings
from .errors import BridgeError

# The server settings a sync needs; the rest only matters for serving requests.
_REQUIRED = ("ANKI_SYNC_USER", "ANKI_SYNC_PASSWORD")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    if missing := [n for n in missing_server_settings(settings) if n in _REQUIRED]:
        sys.exit(f"ERROR: set {', '.join(missing)} (see .env.example)")
    working_copy = WorkingCopy(
        settings.data_dir,
        settings.sync_url,
        settings.sync_user,
        settings.sync_password,
    )
    try:
        counts = working_copy.first_media_sync()
    except BridgeError as error:
        sys.exit(f"ERROR: {error.code}: {error}")
    print(
        f"media synced: {counts['files']} files in the media folder "
        f"({counts['files_before']} before)"
    )


if __name__ == "__main__":
    main()
