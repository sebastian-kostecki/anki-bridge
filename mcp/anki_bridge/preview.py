"""Print daily_phrases for a COPY of a collection file. No sync, no network.

    python -m anki_bridge.preview /path/to/copy/collection.anki2 [--week] [--today]

--today counts from the real current day, whatever --date says.

Never point this at the collection Anki uses: opening a collection can modify it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path

# anki.collection must be imported before other anki modules.
from anki.collection import Collection

from . import phrases, stats
from .config import load_settings
from .errors import BridgeError


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("collection", type=Path, help="copy of collection.anki2")
    parser.add_argument("--date", type=dt.date.fromisoformat, default=dt.date.today())
    parser.add_argument("--n", type=int, default=8)
    parser.add_argument("--week", action="store_true", help="also print week_stats")
    parser.add_argument("--today", action="store_true", help="also print today_status")
    args = parser.parse_args(argv)
    # Anki would silently create an empty collection for a wrong path.
    if not args.collection.is_file():
        sys.exit(f"No such file: {args.collection}")

    settings = load_settings()
    col = Collection(str(args.collection))
    try:
        pool = phrases.candidates(col, settings, args.date.isoformat())
        groups = Counter(p.why for p in pool)
        expressions = sum(phrases.is_expression(p.en) for p in pool)
        print(
            f"candidates: {len(pool)} (failed: {groups[phrases.WHY_FAILED]}, "
            f"fresh: {groups[phrases.WHY_FRESH]}, "
            f"passive: {groups[phrases.WHY_PASSIVE]}, expressions: {expressions})"
        )
        for name, count in phrases.skipped_by_note_type(col, settings).items():
            print(f"skipped by note type: {count} x {name}")
        out = phrases.left_out(col, settings)
        print(f"left out as sentences: {out['sentence']}")
        print(f"left out as failed, newest answer Again: {out['failed_again']}")
        for item in phrases.daily_phrases(col, settings, args.date, args.n):
            print(f"  {item['en']}  |  {item['pl']}  |  {item['why']}")
        if args.week:
            week = stats.week_stats(
                col, settings, args.date - dt.timedelta(days=6), args.date
            )
            print(json.dumps(week, ensure_ascii=False, indent=2))
        if args.today:
            print(json.dumps(stats.today_status(col, settings), indent=2))
    except BridgeError as error:
        sys.exit(f"{error.code}: {error}")
    finally:
        col.close()


if __name__ == "__main__":
    main()
