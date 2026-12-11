"""week_stats and today_status, limited to the parent deck.

Days follow Anki: they start at the collection's rollover hour in the local
time zone of the process (set TZ).
"""

from __future__ import annotations

import bisect
import datetime as dt
from collections import Counter
from collections.abc import Iterable
from typing import NamedTuple

# anki.collection must be imported before other anki modules.
from anki.collection import Collection, SearchNode
from anki.consts import QUEUE_TYPE_NEW, QUEUE_TYPE_REV, QUEUE_TYPE_SUSPENDED
from anki.utils import ids2str

from . import cards
from .config import Settings
from .errors import ValidationFailed

MAX_DAYS = 366
# Far wider than any review log, and safely inside what date arithmetic can do.
MIN_YEAR, MAX_YEAR = 2000, 2999
MAX_HARD = 10
MAX_FAILED = 20
MAX_FORECAST_DAYS = 30
_REVIEW = 1  # revlog.type of an answer to a review card
_AGAIN = 1  # revlog.ease
_RATINGS = {"again": _AGAIN, "hard": 2, "good": 3, "easy": 4}  # revlog.ease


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


class _Answer(NamedTuple):
    """One revlog row."""

    at: int  # milliseconds
    card_id: int
    ease: int
    kind: int
    millis: int  # time spent answering
    last_ivl: int  # interval before the answer


def _minutes(rows: list[_Answer]) -> int:
    return round(sum(row.millis for row in rows) / 60_000)


def _retention(rows: list[_Answer]) -> float | None:
    """Share of answers other than Again among review cards."""
    answers = [row.ease for row in rows if row.kind == _REVIEW]
    if not answers:
        return None
    return round(sum(ease != _AGAIN for ease in answers) / len(answers), 3)


def _sources(
    col: Collection, card_ids: Iterable[int]
) -> tuple[dict[int, str], dict[int, str]]:
    """Deck name and note type name of each card."""
    deck_of, note_type_of = {}, {}
    for card_id, deck_id, note_type_id in col.db.execute(
        # A card in a filtered deck still belongs to the deck in odid.
        "select c.id, case when c.odid then c.odid else c.did end, n.mid "
        "from cards c join notes n on n.id = c.nid "
        f"where c.id in {ids2str(card_ids)}"
    ):
        deck_of[card_id] = col.decks.name(deck_id)
        note_type_of[card_id] = col.models.get(note_type_id)["name"]
    return deck_of, note_type_of


def _grouped(rows: list[_Answer], key: str, name_of: dict[int, str]) -> list[dict]:
    """Reviews and retention per name of the answered card, most reviews first."""
    groups: dict[str, list[_Answer]] = {}
    for row in rows:
        groups.setdefault(name_of[row.card_id], []).append(row)
    return [
        {key: name, "reviews": len(group), "retention": _retention(group)}
        for name, group in sorted(groups.items(), key=lambda g: (-len(g[1]), g[0]))
    ]


def _mature(
    col: Collection, settings: Settings, card_ids: Iterable[int], moment: int
) -> int:
    """Notes with a not suspended card that was mature at the moment (ms)."""
    return col.db.scalar(
        f"select count(distinct nid) from cards where id in {ids2str(card_ids)} "
        "and queue != ? and "
        # The interval set by the last answer before the moment. A negative one
        # is in seconds (learning), so it never counts.
        "(select ivl from revlog where cid = cards.id and id < ? "
        "and ease between 1 and 4 order by id desc limit 1) >= ?",
        QUEUE_TYPE_SUSPENDED,
        moment,
        settings.mature_ivl,
    )


def _phrase(col: Collection, settings: Settings, note_id: int) -> dict:
    return {"id": note_id, **cards.read_note(col.get_note(note_id), settings)}


def _hard(col: Collection, settings: Settings, card_ids: Iterable[int]) -> list[dict]:
    """The notes with the most lapses on one card, over all time."""
    worst = col.db.all(
        "select nid, max(lapses) from cards "
        f"where id in {ids2str(card_ids)} and queue != ? and lapses >= ? "
        "group by nid order by max(lapses) desc, nid limit ?",
        QUEUE_TYPE_SUSPENDED,
        settings.hard_lapses,
        MAX_HARD,
    )
    return [
        {**_phrase(col, settings, note_id), "lapses": lapses}
        for note_id, lapses in worst
    ]


def _rollover(col: Collection) -> int:
    return int(col.get_config("rollover", 4))


def week_stats(col: Collection, settings: Settings, start: dt.date, end: dt.date) -> dict:
    if start.year < MIN_YEAR or end.year > MAX_YEAR:
        raise ValidationFailed(f"dates must be between {MIN_YEAR} and {MAX_YEAR}")
    days = (end - start).days + 1
    if not 1 <= days <= MAX_DAYS:
        raise ValidationFailed(f"the range must cover 1 to {MAX_DAYS} days")

    note_of = dict(cards.scope_cards(col, settings))
    rollover = _rollover(col)
    starts = _day_starts(start, days, rollover)
    previous_start = _day_starts(start - dt.timedelta(days=days), 0, rollover)[0]

    def answers(since: int, until: int) -> list[_Answer]:
        # Ease 0 marks manual changes and rescheduling, not answers.
        return [
            _Answer(*row)
            for row in col.db.execute(
                "select id, cid, ease, type, time, lastIvl from revlog "
                "where id >= ? and id < ? and ease between 1 and 4",
                since,
                until,
            )
            if row[1] in note_of
        ]

    current = answers(starts[0], starts[-1])
    previous = answers(previous_start, starts[0])

    names = [(start + dt.timedelta(days=i)).isoformat() for i in range(days)]
    by_day: dict[str, list[_Answer]] = {name: [] for name in names}
    for row in current:
        by_day[names[bisect.bisect_right(starts, row.at) - 1]].append(row)
    deck_of, note_type_of = _sources(col, {row.card_id for row in current})

    eases = Counter(row.ease for row in current)
    young = [row for row in current if row.last_ivl < settings.mature_ivl]
    mature = [row for row in current if row.last_ivl >= settings.mature_ivl]

    failures: Counter[int] = Counter()
    last_failed: dict[int, int] = {}
    for answered_at, card_id, ease, *_ in current:
        if ease == _AGAIN:
            note_id = note_of[card_id]
            failures[note_id] += 1
            last_failed[note_id] = max(answered_at, last_failed.get(note_id, 0))
    # Most failures first; among equals, the most recently failed.
    failed = sorted(failures, key=lambda n: (-failures[n], -last_failed[n]))[:MAX_FAILED]

    added = {n for n in note_of.values() if starts[0] <= n < starts[-1]}

    return {
        "reviews": len(current),
        "per_day": {name: len(rows) for name, rows in by_day.items()},
        "avg": round(len(current) / days, 1),
        "minutes": _minutes(current),
        "minutes_per_day": {name: _minutes(rows) for name, rows in by_day.items()},
        "retention": _retention(current),
        "retention_young": _retention(young),
        "retention_mature": _retention(mature),
        "ratings": {name: eases[ease] for name, ease in _RATINGS.items()},
        "prev_week": {
            "reviews": len(previous),
            "minutes": _minutes(previous),
            "retention": _retention(previous),
        },
        "added": len(added),
        "mature": {
            "start": _mature(col, settings, note_of, starts[0]),
            "end": _mature(col, settings, note_of, starts[-1]),
        },
        "by_deck": _grouped(current, "deck", deck_of),
        "by_note_type": _grouped(current, "note_type", note_type_of),
        "hard": _hard(col, settings, note_of),
        "failed_this_week": [_phrase(col, settings, n) for n in failed],
    }


def _studied(col: Collection, scope: str, today: dt.date, rollover: int) -> dict:
    """Today's answers on the cards in scope that are not suspended or buried."""
    since, until = _day_starts(today, 1, rollover)
    # Suspended and buried queues are negative.
    active = f"(select id from cards where id in {scope} and queue >= 0)"
    reviews, millis = col.db.first(
        "select count(), coalesce(sum(time), 0) from revlog "
        f"where cid in {active} and id >= ? and id < ? and ease between 1 and 4",
        since,
        until,
    )
    # Cards whose first answer ever is today; type 4 is rescheduling.
    new = col.db.scalar(
        "select count() from (select min(id) as first from revlog "
        f"where cid in {active} and ease > 0 and type != 4 group by cid) "
        "where first >= ? and first < ?",
        since,
        until,
    )
    return {"reviews": reviews, "new": new, "minutes": round(millis / 60_000)}


def _forecast(
    col: Collection, settings: Settings, today: dt.date, days: int
) -> dict[str, int]:
    """Cards due on each of the next days after today, by the current schedule."""
    search = col.build_search_string(
        SearchNode(deck=settings.parent_deck), "-is:suspended"
    )
    # Keyed by days from today, negative for overdue cards. The days argument
    # does not limit these keys.
    due = col._backend.graphs(search=search, days=days).future_due.future_due
    return {
        (today + dt.timedelta(days=offset)).isoformat(): due.get(offset, 0)
        for offset in range(1, days + 1)
    }


def today_status(col: Collection, settings: Settings, days: int = 7) -> dict:
    """What the collection holds for today, and what falls due in the next days."""
    if not 1 <= days <= MAX_FORECAST_DAYS:
        raise ValidationFailed(f"days must be between 1 and {MAX_FORECAST_DAYS}")
    deck_id = cards.parent_deck_id(col, settings)
    # First: on a new day this unburies yesterday's cards, which the counts
    # below have to include. The change is not one that gets synced.
    tree = col.sched.deck_due_tree(deck_id)
    scope = ids2str(card_id for card_id, _ in cards.scope_cards(col, settings))

    overdue = col.db.scalar(
        f"select count() from cards where id in {scope} and queue = ? "
        # A card in a filtered deck keeps its real due date in odue.
        "and (case when odid then odue else due end) < ?",
        QUEUE_TYPE_REV,
        col.sched.today,
    )
    new_waiting = col.db.scalar(
        f"select count() from cards where id in {scope} and queue = ?",
        QUEUE_TYPE_NEW,
    )
    last = col.db.scalar(
        f"select max(id) from revlog where cid in {scope} and ease between 1 and 4"
    )
    rollover = _rollover(col)
    today = (dt.datetime.now() - dt.timedelta(hours=rollover)).date()

    return {
        "date": today.isoformat(),
        "queue": {
            "new": tree.new_count,
            "learning": tree.learn_count,
            "review": tree.review_count,
        },
        "overdue": overdue,
        "done": tree.learn_count == 0 and tree.review_count == 0,
        "studied": _studied(col, scope, today, rollover),
        "forecast": _forecast(col, settings, today, days),
        "new_waiting": new_waiting,
        "last_review": last
        and dt.datetime.fromtimestamp(last // 1000, dt.timezone.utc).isoformat(),
    }
