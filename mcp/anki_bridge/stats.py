"""The week_stats summary, limited to the parent deck.

Days follow Anki: they start at the collection's rollover hour in the local
time zone of the process (set TZ).
"""

from __future__ import annotations

import bisect
import datetime as dt
from collections import Counter

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from anki.utils import ids2str

from . import cards
from .config import Settings
from .errors import ValidationFailed

MAX_DAYS = 366
MAX_HARD = 10
MAX_FAILED = 20
_REVIEW = 1  # revlog.type of an answer to a review card
_AGAIN = 1  # revlog.ease


def _day_starts(first: dt.date, days: int, rollover: int) -> list[int]:
    """Start of each day, plus the end of the last one, in milliseconds."""
    return [
        int(
            dt.datetime.combine(
                first + dt.timedelta(days=offset), dt.time(rollover)
            ).timestamp()
            * 1000
        )
        for offset in range(days + 1)
    ]


def _retention(rows: list) -> float | None:
    """Share of answers other than Again among review cards."""
    answers = [ease for _, _, ease, kind in rows if kind == _REVIEW]
    if not answers:
        return None
    return round(sum(ease != _AGAIN for ease in answers) / len(answers), 3)


def _phrase(col: Collection, settings: Settings, note_id: int) -> dict:
    front, back = cards.front_and_back(col.get_note(note_id), settings)
    return {
        "id": note_id,
        "en": cards.english_phrase(back),
        "pl": cards.native_meaning(front),
    }


def week_stats(col: Collection, settings: Settings, start: dt.date, end: dt.date) -> dict:
    days = (end - start).days + 1
    if not 1 <= days <= MAX_DAYS:
        raise ValidationFailed(f"the range must cover 1 to {MAX_DAYS} days")

    note_of = dict(cards.scope_cards(col, settings))
    rollover = int(col.get_config("rollover", 4))
    starts = _day_starts(start, days, rollover)
    previous_start = _day_starts(start - dt.timedelta(days=days), 0, rollover)[0]

    def answers(since: int, until: int) -> list:
        # Ease 0 marks manual changes and rescheduling, not answers.
        return [
            row
            for row in col.db.execute(
                "select id, cid, ease, type from revlog "
                "where id >= ? and id < ? and ease between 1 and 4",
                since,
                until,
            )
            if row[1] in note_of
        ]

    current = answers(starts[0], starts[-1])
    previous = answers(previous_start, starts[0])

    per_day = {(start + dt.timedelta(days=i)).isoformat(): 0 for i in range(days)}
    names = list(per_day)
    for answered_at, *_ in current:
        per_day[names[bisect.bisect_right(starts, answered_at) - 1]] += 1

    reviewed = {card_id for _, card_id, _, _ in current}
    lapses: Counter[int] = Counter()
    if reviewed:
        for note_id, count in col.db.execute(
            f"select nid, lapses from cards where id in {ids2str(reviewed)}"
        ):
            lapses[note_id] += count
    hard = sorted(
        (note_id for note_id in lapses if lapses[note_id] > 0),
        key=lambda note_id: (-lapses[note_id], note_id),
    )[:MAX_HARD]

    failures: Counter[int] = Counter()
    last_failed: dict[int, int] = {}
    for answered_at, card_id, ease, _ in current:
        if ease == _AGAIN:
            note_id = note_of[card_id]
            failures[note_id] += 1
            last_failed[note_id] = max(answered_at, last_failed.get(note_id, 0))
    # Most failures first; among equals, the most recently failed.
    failed = sorted(failures, key=lambda n: (-failures[n], -last_failed[n]))[:MAX_FAILED]

    added = {n for n in note_of.values() if starts[0] <= n < starts[-1]}

    return {
        "reviews": len(current),
        "per_day": per_day,
        "avg": round(len(current) / days, 1),
        "retention": _retention(current),
        "prev_week": {"reviews": len(previous), "retention": _retention(previous)},
        "added": len(added),
        "hard": [{**_phrase(col, settings, n), "lapses": lapses[n]} for n in hard],
        "failed_this_week": [_phrase(col, settings, n) for n in failed],
    }
