import datetime as dt

import pytest

from anki_bridge.errors import NotFound, ValidationFailed
from anki_bridge.stats import today_status, week_stats


def at(day: dt.date, hour: int = 12) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour))


def anki_today() -> dt.date:
    """Today with the default rollover at 4 a.m."""
    return (dt.datetime.now() - dt.timedelta(hours=4)).date()


def set_card(col, note_id: int, **values) -> int:
    card = col.get_note(note_id).cards()[0]
    for name, value in values.items():
        setattr(card, name, value)
    col.update_card(card)
    return card.id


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
    assert result["prev_week"] == {"reviews": 1, "minutes": 0, "retention": 1.0}
    assert result["added"] == 2  # both created today
    assert result["hard"] == [
        {"id": hard, "en": "look into", "pl": "zbadać", "lapses": 4}
    ]
    assert result["failed_this_week"] == [
        {"id": hard, "en": "look into", "pl": "zbadać"}
    ]


def test_ratings_minutes_and_retention_by_maturity(col, deck, settings):
    day = dt.date.today()
    note = deck.add("look into")
    # last_ivl is the interval before the answer; MATURE_IVL is 21.
    deck.review(note, when=at(day), ease=1, seconds=50, last_ivl=20)
    deck.review(note, when=at(day, 13), ease=3, seconds=50, last_ivl=20)
    deck.review(note, when=at(day, 14), ease=2, seconds=50, last_ivl=21)
    deck.review(note, when=at(day, 15), ease=4, seconds=20, kind=0)  # learning
    before = day - dt.timedelta(days=1)
    deck.review(note, when=at(before), ease=3, seconds=100, last_ivl=30)

    result = week_stats(col, settings, day, day)

    assert result["ratings"] == {"again": 1, "hard": 1, "good": 1, "easy": 1}
    assert result["minutes"] == 3  # 170 seconds
    assert result["retention_young"] == 0.5
    assert result["retention_mature"] == 1.0
    assert result["prev_week"] == {"reviews": 1, "minutes": 2, "retention": 1.0}


def test_hard_notes_whatever_the_range(col, deck, settings):
    at_limit = deck.add("at the limit", "na granicy", lapses=3)
    deck.add("below the limit", lapses=2)
    deck.add("put aside", state="suspended", lapses=9)
    deck.add("elsewhere", deck="Niemiecki", lapses=9)
    # Two cards: the lapses are not added up, and a suspended card does not count.
    two = deck.add_cloze("{{c1::One}} and {{c2::two}}.", "dwa", lapses=4)
    second = col.get_note(two).cards()[1]
    second.lapses, second.queue = 8, -1
    col.update_card(second)
    both = deck.add_cloze("{{c1::Up}} and {{c2::down}}.", "góra", lapses=3)
    second = col.get_note(both).cards()[1]
    second.lapses = 5
    col.update_card(second)
    day = dt.date(2020, 1, 1)  # nothing was answered then

    hard = week_stats(col, settings, day, day)["hard"]

    assert hard == [
        {"id": both, "en": "Up and down.", "pl": "góra", "lapses": 5},
        {"id": two, "en": "One and two.", "pl": "dwa", "lapses": 4},
        {"id": at_limit, "en": "at the limit", "pl": "na granicy", "lapses": 3},
    ]


def test_lists_show_the_mistake_and_read_cloze_notes(col, deck, settings):
    day = dt.date.today()
    mistake = deck.add(
        "",
        "Zależy od pogody.",
        back="<b>It depends on the weather.</b><br><br><s>It depends from.</s>",
        lapses=4,
    )
    cloze = deck.add_cloze("I am good {{c1::at}} it.", "jestem w tym dobry", lapses=3)
    deck.review(mistake, when=at(day), ease=1)
    deck.review(cloze, when=at(day, 13), ease=1)

    result = week_stats(col, settings, day, day)

    wrong = {
        "id": mistake,
        "en": "It depends on the weather.",
        "pl": "Zależy od pogody.",
        "wrong": "It depends from.",
    }
    gap = {"id": cloze, "en": "I am good at it.", "pl": "jestem w tym dobry"}
    assert result["failed_this_week"] == [gap, wrong]
    assert result["hard"] == [wrong | {"lapses": 4}, gap | {"lapses": 3}]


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
    assert (result["retention_young"], result["retention_mature"]) == (None, None)
    assert (result["added"], result["hard"], result["failed_this_week"]) == (0, [], [])
    assert result["minutes_per_day"] == {day.isoformat(): 0}
    assert result["mature"] == {"start": 0, "end": 0}
    assert (result["by_deck"], result["by_note_type"]) == ([], [])


def test_minutes_per_day(col, deck, settings):
    first = dt.date.today()
    second, third = first + dt.timedelta(days=1), first + dt.timedelta(days=2)
    note = deck.add("look into")
    outside = deck.add("elsewhere", deck="Niemiecki")
    deck.review(note, when=at(first), seconds=50)
    # Before the rollover: still the first day.
    deck.review(note, when=at(second, 3), seconds=50)
    deck.review(note, when=at(second), ease=0, kind=4, seconds=600)
    deck.review(outside, when=at(second), seconds=600)
    deck.review(note, when=at(third), seconds=40)

    result = week_stats(col, settings, first, third)

    # Each day is rounded on its own: 100, 0 and 40 seconds.
    assert result["minutes_per_day"] == {
        first.isoformat(): 2,
        second.isoformat(): 0,
        third.isoformat(): 1,
    }
    assert result["minutes"] == 2  # 140 seconds


# The range of the mature tests; its start and end are at 4 a.m.
FROM, TO = dt.date(2026, 1, 10), dt.date(2026, 1, 16)


# Answers as (days after FROM, hour, ease, new interval); MATURE_IVL is 21.
@pytest.mark.parametrize(
    "answers, start, end",
    [
        pytest.param([(-1, 12, 3, 21)], 1, 1, id="at-the-limit"),
        pytest.param([(-1, 12, 3, 20)], 0, 0, id="below-the-limit"),
        pytest.param([(-2, 12, 3, 10), (2, 12, 3, 30)], 0, 1, id="became-mature"),
        pytest.param([(-1, 12, 3, 40), (2, 12, 1, 1)], 1, 0, id="forgotten"),
        pytest.param([(0, 3, 3, 21)], 1, 1, id="just-before-the-start"),
        pytest.param([(0, 5, 3, 21)], 0, 1, id="just-after-the-start"),
        pytest.param([(7, 3, 3, 21)], 0, 1, id="just-before-the-end"),
        pytest.param([(7, 5, 3, 21)], 0, 0, id="just-after-the-end"),
        pytest.param([(-3, 12, 3, 5), (-2, 12, 0, 50)], 0, 0, id="set-by-hand"),
        pytest.param([(-3, 12, 3, 50), (-2, 12, 0, 0)], 1, 1, id="reset-by-hand"),
        pytest.param([(-1, 12, 3, -86400)], 0, 0, id="learning-step-in-seconds"),
        pytest.param([], 0, 0, id="never-answered"),
    ],
)
def test_mature_at_the_start_and_the_end_of_the_range(
    col, deck, settings, answers, start, end
):
    # The interval the card has now plays no part.
    note = deck.add("look into", ivl=100)
    for offset, hour, ease, ivl in answers:
        day = FROM + dt.timedelta(days=offset)
        deck.review(
            note, when=at(day, hour), ease=ease, ivl=ivl, kind=1 if ease else 4
        )

    result = week_stats(col, settings, FROM, TO)

    assert result["mature"] == {"start": start, "end": end}


def test_mature_counts_notes_that_are_not_suspended(col, deck, settings):
    before = at(FROM - dt.timedelta(days=1))
    aside = deck.add("put aside", state="suspended")
    outside = deck.add("elsewhere", deck="Niemiecki")
    both = deck.add_cloze("{{c1::One}} and {{c2::two}}.", "dwa")
    second = deck.add_cloze("{{c1::Up}} and {{c2::down}}.", "góra")
    deck.review(aside, when=before, ivl=100)
    deck.review(outside, when=before, ivl=100)
    deck.review(both, when=before, ivl=100, card=0)
    deck.review(both, when=before, ivl=100, card=1)
    deck.review(second, when=before, ivl=5, card=0)
    deck.review(second, when=before, ivl=100, card=1)

    result = week_stats(col, settings, FROM, TO)

    assert result["mature"] == {"start": 2, "end": 2}


def test_reviews_by_deck_and_note_type(col, deck, settings):
    day = dt.date.today()
    words = deck.add_cloze("I am good {{c1::at}} it.", "jestem w tym dobry")
    talk = deck.add_cloze(
        "It depends {{c1::on}} you.", "to zależy", deck="Angielski::Rozmowy"
    )
    parent = deck.add("look into", deck="Angielski")
    outside = deck.add("elsewhere", deck="Niemiecki")
    for hour, ease, kind in ((9, 1, 1), (10, 3, 1), (11, 3, 1), (12, 1, 0)):
        deck.review(words, when=at(day, hour), ease=ease, kind=kind)
    for hour in (13, 14):
        deck.review(talk, when=at(day, hour), ease=3)
    deck.review(parent, when=at(day, 15), ease=3, kind=0)
    deck.review(parent, when=at(day, 16), ease=0, kind=4)
    deck.review(parent, when=at(day - dt.timedelta(days=1)), ease=3)
    deck.review(outside, when=at(day), ease=1)
    # A card moved to a filtered deck still counts for its own deck.
    card_id = col.get_note(talk).cards()[0].id
    filtered = col.decks.new_filtered("Cram")
    options = col.decks.get(filtered)
    options["terms"] = [[f"cid:{card_id}", 10, 0]]
    col.decks.save(options)
    col.sched.rebuild_filtered_deck(filtered)
    assert col.get_card(card_id).did == filtered

    result = week_stats(col, settings, day, day)

    assert result["by_deck"] == [
        {"deck": "Angielski::Słowa", "reviews": 4, "retention": 0.667},
        {"deck": "Angielski::Rozmowy", "reviews": 2, "retention": 1.0},
        {"deck": "Angielski", "reviews": 1, "retention": None},
    ]
    assert result["by_note_type"] == [
        {"note_type": "Luka + Audio", "reviews": 6, "retention": 0.8},
        {"note_type": "Basic + Audio", "reviews": 1, "retention": None},
    ]


def test_invalid_range(col, deck, settings):
    deck.add("look into")
    day = dt.date(2026, 1, 10)
    with pytest.raises(ValidationFailed):
        week_stats(col, settings, day, day - dt.timedelta(days=1))
    with pytest.raises(ValidationFailed):
        week_stats(col, settings, day, day + dt.timedelta(days=366))


def test_today_status_counts_the_queue_and_the_backlog(col, deck, settings):
    today = col.sched.today
    for days_late, name in enumerate(("due today", "one late", "two late")):
        set_card(col, deck.add(name), due=today - days_late)
    deck.add("due later")
    set_card(col, deck.add("learning"), type=1, queue=1, due=1)
    for name in ("new a", "new b", "new c"):
        deck.add(name, state="new")
    set_card(col, deck.add("put aside", state="suspended"), due=today - 5)
    set_card(col, deck.add("elsewhere", deck="Niemiecki"), due=today - 5)
    parent = col.decks.id_for_name("Angielski")
    options = col.decks.config_dict_for_deck_id(parent)
    options["new"]["perDay"] = 1
    col.decks.update_config(options)

    result = today_status(col, settings)

    assert result["queue"] == {"new": 1, "learning": 1, "review": 3}
    assert result["overdue"] == 2
    assert result["new_waiting"] == 3
    assert result["done"] is False


def test_new_cards_do_not_keep_today_open(col, deck, settings):
    deck.add("new", state="new")
    deck.add("due later")

    result = today_status(col, settings)

    assert result["done"] is True
    assert result["queue"] == {"new": 1, "learning": 0, "review": 0}


def test_overdue_uses_the_original_due_date_in_a_filtered_deck(col, deck, settings):
    late = set_card(col, deck.add("late"), due=col.sched.today - 2)
    early = set_card(col, deck.add("early"))
    filtered = col.decks.new_filtered("Cram")
    options = col.decks.get(filtered)
    options["terms"] = [[f"cid:{late},{early}", 10, 0]]
    col.decks.save(options)
    col.sched.rebuild_filtered_deck(filtered)

    assert today_status(col, settings)["overdue"] == 1


def test_cards_buried_on_an_earlier_day_count_again(col, deck, settings):
    col.db.execute("update col set crt = crt - 3 * 86400")  # there is a yesterday
    late = set_card(col, deck.add("late"), due=col.sched.today - 1)
    new = set_card(col, deck.add("new", state="new"))
    col.sched.bury_cards([late, new])
    col.set_config("lastUnburied", col.sched.today - 1)
    modified = col.mod

    result = today_status(col, settings)

    assert (result["overdue"], result["new_waiting"]) == (1, 1)
    assert col.mod == modified  # nothing to sync back


def test_last_review_is_the_newest_answer_on_any_card(col, deck, settings):
    studied = deck.add("studied")
    aside = deck.add("put aside", state="suspended")
    outside = deck.add("elsewhere", deck="Niemiecki")
    assert today_status(col, settings)["last_review"] is None

    noon = dt.datetime(2026, 1, 10, 12, 30, tzinfo=dt.timezone.utc)
    deck.review(studied, when=noon - dt.timedelta(days=1))
    deck.review(aside, when=noon)
    deck.review(studied, when=noon + dt.timedelta(days=1), ease=0, kind=4)
    deck.review(outside, when=noon + dt.timedelta(days=2))

    assert today_status(col, settings)["last_review"] == "2026-01-10T12:30:00+00:00"


@pytest.mark.parametrize("rollover", [0, 23])
def test_today_starts_at_the_rollover_hour(col, deck, settings, rollover):
    deck.add("look into")
    col.set_config("rollover", rollover)
    # With a late rollover most of the calendar day still belongs to yesterday.
    expected = (dt.datetime.now() - dt.timedelta(hours=rollover)).date()

    assert today_status(col, settings)["date"] == expected.isoformat()


def test_today_status_without_the_parent_deck(col, settings):
    with pytest.raises(NotFound):
        today_status(col, settings)


def test_studied_today(col, deck, settings):
    today = anki_today()
    earlier = at(today - dt.timedelta(days=1))
    first_time = deck.add("first time")
    reset = deck.add("reset before")
    rescheduled = deck.add("rescheduled before")
    set_by_hand = deck.add("set by hand before")
    known = deck.add("known")
    only_reset = deck.add("only reset today")
    yesterday = deck.add("yesterday")
    aside = deck.add("put aside", state="suspended")
    buried = deck.add("buried")
    outside = deck.add("elsewhere", deck="Niemiecki")
    assert today_status(col, settings)["studied"] == {
        "reviews": 0,
        "new": 0,
        "minutes": 0,
    }

    deck.review(first_time, when=at(today), ease=1, kind=0, seconds=50)
    deck.review(first_time, when=at(today, 13), kind=0, seconds=50)
    # Rescheduling rows are not answers, so these cards are still new today.
    deck.review(reset, when=earlier, ease=0, kind=4)
    deck.review(rescheduled, when=earlier, ease=0, kind=5)
    deck.review(set_by_hand, when=earlier, ease=3, kind=4)
    for note in (reset, rescheduled, set_by_hand):
        deck.review(note, when=at(today), seconds=40)
    deck.review(known, when=at(today - dt.timedelta(days=3)), kind=0)
    deck.review(known, when=at(today), seconds=40)
    deck.review(only_reset, when=at(today), ease=0, kind=4, seconds=600)
    # Before the rollover: the previous Anki day.
    deck.review(yesterday, when=at(today, 3), seconds=600)
    deck.review(aside, when=at(today), seconds=600)
    deck.review(buried, when=at(today), seconds=600)
    col.sched.bury_cards([col.get_note(buried).cards()[0].id])
    deck.review(outside, when=at(today), seconds=600)

    result = today_status(col, settings)

    # 260 seconds in 6 answers.
    assert result["studied"] == {"reviews": 6, "new": 4, "minutes": 4}


def forecast(first: dt.date, days: int, due: dict[int, int]) -> dict[str, int]:
    """The expected forecast, with due keyed by days after first."""
    return {
        (first + dt.timedelta(days=offset)).isoformat(): due.get(offset, 0)
        for offset in range(1, days + 1)
    }


def test_forecast(col, deck, settings):
    today = col.sched.today
    # A review card is due its interval after today.
    deck.add("in three days", ivl=3)
    deck.add("also in three days", ivl=3, deck="Angielski")
    deck.add("in five days", ivl=5)
    deck.add("in ten days", ivl=10)
    deck.add("in thirty days", ivl=30)
    deck.add("today", ivl=0)
    set_card(col, deck.add("late"), due=today - 3)
    deck.add("new", state="new")
    deck.add("put aside", state="suspended", ivl=3)
    deck.add("elsewhere", deck="Niemiecki", ivl=3)
    day = anki_today()

    result = today_status(col, settings)

    assert result["forecast"] == forecast(day, 7, {3: 2, 5: 1})
    assert list(result["forecast"]) == sorted(result["forecast"])
    assert today_status(col, settings, 1)["forecast"] == forecast(day, 1, {})
    assert today_status(col, settings, 3)["forecast"] == forecast(day, 3, {3: 2})
    assert today_status(col, settings, 30)["forecast"] == forecast(
        day, 30, {3: 2, 5: 1, 10: 1, 30: 1}
    )


@pytest.mark.parametrize("days", [-1, 0, 31])
def test_today_status_rejects_days_out_of_bounds(col, deck, settings, days):
    deck.add("look into")
    with pytest.raises(ValidationFailed, match="days"):
        today_status(col, settings, days)


@pytest.mark.parametrize(
    "start, end",
    [
        (dt.date(1, 1, 1), dt.date(1, 1, 7)),
        (dt.date(9999, 12, 25), dt.date(9999, 12, 31)),
    ],
)
def test_week_stats_rejects_extreme_dates(col, deck, settings, start, end):
    deck.add("look into")
    with pytest.raises(ValidationFailed, match="dates"):
        week_stats(col, settings, start, end)
