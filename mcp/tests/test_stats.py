import datetime as dt

import pytest

from anki_bridge.errors import ValidationFailed
from anki_bridge.stats import week_stats


def at(day: dt.date, hour: int = 12) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour))


def test_week_stats(col, deck, settings):
    today = dt.date.today()
    start, end = today, today + dt.timedelta(days=6)
    hard = deck.add("look into", "zbadać", lapses=4)
    easy = deck.add("give up", "poddać się", lapses=0)
    outside = deck.add("elsewhere", deck="Niemiecki", lapses=9)

    deck.review(hard, when=at(start), ease=1)
    deck.review(hard, when=at(start, 13), ease=3, kind=2)  # relearning
    deck.review(easy, when=at(start), ease=3)
    # Before the 4 a.m. rollover: still the previous Anki day.
    deck.review(easy, when=at(start + dt.timedelta(days=2), 3), ease=4)
    deck.review(easy, when=at(start - dt.timedelta(days=3)), ease=3)  # prev week
    deck.review(easy, when=at(start - dt.timedelta(days=8)), ease=1)  # older
    deck.review(easy, when=at(start), ease=0, kind=4)  # manual change
    deck.review(outside, when=at(start), ease=1)

    result = week_stats(col, settings, start, end)

    assert result["reviews"] == 4
    assert result["per_day"][start.isoformat()] == 3
    assert result["per_day"][(start + dt.timedelta(days=1)).isoformat()] == 1
    assert len(result["per_day"]) == 7
    assert result["avg"] == 0.6
    # Review-type answers: Again, Good, Easy.
    assert result["retention"] == 0.667
    assert result["prev_week"] == {"reviews": 1, "retention": 1.0}
    assert result["added"] == 2  # both created today
    assert result["hard"] == [
        {"id": hard, "en": "look into", "pl": "zbadać", "lapses": 4}
    ]
    assert result["failed_this_week"] == [
        {"id": hard, "en": "look into", "pl": "zbadać"}
    ]


def test_failed_this_week_keeps_the_twenty_worst(col, deck, settings):
    day = dt.date.today()
    once = [deck.add(f"phrase {i}") for i in range(22)]
    for minute, note_id in enumerate(once):
        deck.review(note_id, when=at(day) + dt.timedelta(minutes=minute), ease=1)
    twice = deck.add("After lunch, we left.")
    for hour in (9, 10):
        deck.review(twice, when=at(day, hour), ease=1)

    failed = week_stats(col, settings, day, day)["failed_this_week"]

    assert len(failed) == 20
    assert (failed[0]["id"], failed[0]["en"]) == (twice, "After lunch, we left.")
    # Among equals the most recently failed come first.
    assert [item["id"] for item in failed[1:]] == once[:2:-1]


def test_empty_week(col, deck, settings):
    deck.add("look into")
    day = dt.date(2020, 1, 1)

    result = week_stats(col, settings, day, day)

    assert result["reviews"] == 0
    assert result["retention"] is None
    assert (result["added"], result["hard"], result["failed_this_week"]) == (0, [], [])


def test_invalid_range(col, deck, settings):
    deck.add("look into")
    day = dt.date(2026, 1, 10)
    with pytest.raises(ValidationFailed):
        week_stats(col, settings, day, day - dt.timedelta(days=1))
    with pytest.raises(ValidationFailed):
        week_stats(col, settings, day, day + dt.timedelta(days=366))
