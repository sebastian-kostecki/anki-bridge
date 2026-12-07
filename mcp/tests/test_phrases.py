import datetime as dt
from dataclasses import replace

import pytest

from anki_bridge.errors import NotFound, ValidationFailed
from anki_bridge.phrases import (
    WHY_FAILED,
    WHY_FRESH,
    WHY_PASSIVE,
    Phrase,
    daily_phrases,
    is_expression,
    left_out,
    select,
    skipped_by_note_type,
)

TODAY = dt.date(2026, 1, 15)


def ens(result):
    return [item["en"] for item in result]


def test_only_phrase_cards_in_the_parent_deck_that_are_active(col, deck, settings):
    wanted = deck.add("look into")
    deck.add("also wanted", deck="Angielski", tags=("kolokacja", "other"))
    deck.add("no phrase tag", tags=("gramatyka",))
    deck.add("other deck", deck="Niemiecki")
    deck.add("still new", state="new")
    deck.add("suspended one", state="suspended")

    result = daily_phrases(col, settings, TODAY)

    assert sorted(ens(result)) == ["also wanted", "look into"]
    assert {item["id"] for item in result} >= {wanted}


def test_failed_first_then_fresh_then_passive(col, deck, settings):
    for index in range(3):
        deck.add(f"fresh phrase {index}", ivl=20)
    failed = deck.add("failed but mature", ivl=200)
    fail_then_pass(deck, failed)
    passed = deck.add("passed and mature", ivl=21)
    deck.review(passed, days_ago=2, ease=3)
    old = deck.add("failed long ago", ivl=200)
    deck.review(old, days_ago=10, ease=1)

    result = daily_phrases(col, settings, TODAY)

    assert result[0] == {
        "id": failed,
        "en": "failed but mature",
        "pl": "znaczenie",
        "why": WHY_FAILED,
    }
    assert whys(result[1:]) == [WHY_FRESH] * 3 + [WHY_PASSIVE] * 2
    assert sorted(ens(result[4:])) == ["failed long ago", "passed and mature"]


def test_five_of_eight_are_multiword(col, deck, settings):
    for index in range(8):
        deck.add(f"single{index}", ivl=100)
    for index in range(8):
        deck.add(f"two words {index}", ivl=100)

    result = daily_phrases(col, settings, TODAY)

    assert len(result) == 8
    assert sum(is_expression(en) for en in ens(result)) >= 5


def test_single_words_fill_up_when_multiword_ones_run_out():
    pool = pool_of(*[("word", WHY_PASSIVE)] * 10, ("two words", WHY_PASSIVE))

    assert chosen_ids(pool, 8) == [0, 1, 2, 3, 4, 5, 6, 10]


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("give up", True),
        ("to give up", True),
        ("to postpone", False),
        ("a deadline", False),
        ("investigate / look into", False),
        ("look into / investigate", True),
        ("go down – went down – gone down", True),
        ("The thing is...", True),
        ("The thing is…", True),
        ("I take out the rubbish.", False),
        ('How can I put it?', False),
        ('He said "stop it."', False),
    ],
)
def test_is_expression(phrase, expected):
    assert is_expression(phrase) is expected


def test_sentence_cards_are_left_out_unless_they_have_a_key_phrase(
    col, deck, settings
):
    deck.add("After lunch, we left.")
    deck.add("How can I put it?", ivl=100)
    deck.add(
        "unused",
        back="<b>I finally gave up.</b><br><small><b>give up</b> = rzucić</small>",
    )
    deck.add("The thing is...")

    assert sorted(ens(daily_phrases(col, settings, TODAY))) == [
        "The thing is...",
        "give up",
    ]


def test_en_has_no_commas_or_example_and_pl_has_no_hint(col, deck, settings):
    deck.add(
        "unused",
        front=(
            "<div>upewnić&nbsp;się (użyj: make sure)<br>"
            "<small style='color:#888'>Powiedz po angielsku</small></div>"
        ),
        back="<b>make sure, ensure</b><br><br><i>Make sure it works.</i>",
    )

    (item,) = daily_phrases(col, settings, TODAY)

    assert item["en"] == "make sure / ensure"
    assert item["pl"] == "upewnić się"


def test_exclude_ignores_case_punctuation_and_leading_to(col, deck, settings):
    deck.add("to give up")
    deck.add("make sure, ensure")
    deck.add("look into")

    result = daily_phrases(
        col, settings, TODAY, exclude=["Give up.", "make sure / ensure"]
    )

    assert ens(result) == ["look into"]


def test_the_date_fixes_the_order(col, deck, settings):
    for index in range(30):
        deck.add(f"some phrase {index}")

    first = daily_phrases(col, settings, TODAY)

    assert daily_phrases(col, settings, TODAY) == first
    assert daily_phrases(col, settings, TODAY + dt.timedelta(days=1)) != first


def test_duplicate_phrases_appear_once(col, deck, settings):
    deck.add("look into")
    deck.add("Look into.")

    assert len(daily_phrases(col, settings, TODAY)) == 1


def test_invalid_input_and_missing_deck(col, deck, settings):
    with pytest.raises(NotFound):
        daily_phrases(col, settings, TODAY)
    deck.add("look into")
    with pytest.raises(ValidationFailed):
        daily_phrases(col, settings, TODAY, n=0)


def test_only_the_basic_note_type_is_a_candidate(col, deck, settings):
    deck.add("look into")
    deck.add("another type", note_type="Basic")
    failed = deck.add_cloze("I {{c1::gave up}}.", audio="I gave up.")
    deck.review(failed, ease=1)

    assert ens(daily_phrases(col, settings, TODAY)) == ["look into"]


def test_a_missing_note_type_is_an_error(col, deck, settings):
    deck.add("look into")

    with pytest.raises(NotFound):
        daily_phrases(col, replace(settings, note_type="No such type"), TODAY)


def test_en_and_pl_come_from_the_key_phrase(col, deck, settings):
    failed = deck.add(
        "unused",
        back=(
            "<b>I finally gave up.</b><br>"
            "<small><b>give up</b> = poddać się</small>"
        ),
    )
    fail_then_pass(deck, failed)

    (item,) = daily_phrases(col, settings, TODAY)

    assert item == {"id": failed, "en": "give up", "pl": "poddać się", "why": "failed"}


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("make sure; ensure", "make sure / ensure"),
        ("make sure, ensure;", "make sure / ensure"),
    ],
)
def test_en_has_no_list_separators(col, deck, settings, phrase, expected):
    deck.add(phrase)

    assert ens(daily_phrases(col, settings, TODAY)) == [expected]


def whys(result):
    return [item["why"] for item in result]


def fail_then_pass(deck, note_id):
    deck.review(note_id, days_ago=2, ease=1)
    deck.review(note_id, days_ago=1, ease=3)


def add_failed(deck, count):
    for index in range(count):
        fail_then_pass(deck, deck.add(f"failed phrase {index}"))


def add_fresh(deck, count):
    for index in range(count):
        deck.add(f"young phrase {index}")


def add_passive(deck, count):
    for index in range(count):
        deck.add(f"mature phrase {index}", ivl=100)


def test_the_active_tag_takes_a_mature_note_off_the_list(col, deck, settings):
    deck.add("not used yet", ivl=30)
    deck.add("already used", ivl=30, tags=("zwrot", "aktywne"))
    deck.add("used but young", ivl=29, tags=("zwrot", "aktywne"))

    result = daily_phrases(col, replace(settings, mature_ivl=30), TODAY)

    assert [(item["en"], item["why"]) for item in result] == [
        ("used but young", WHY_FRESH),
        ("not used yet", WHY_PASSIVE),
    ]


def test_a_failed_note_counts_only_once_answered_again_right(col, deck, settings):
    # Mature and young intervals: neither may slip into another group.
    for ivl in (3, 10, 100):
        still_failing = deck.add(f"still failing {ivl}", ivl=ivl)
        deck.review(still_failing, days_ago=3, ease=3)
        deck.review(still_failing, days_ago=2, ease=1)
    recovered = deck.add("recovered since", ivl=1)
    fail_then_pass(deck, recovered)
    # A manual reschedule is not an answer.
    rescheduled = deck.add("only rescheduled", ivl=10)
    deck.review(rescheduled, days_ago=2, ease=1)
    deck.review(rescheduled, days_ago=1, ease=0, kind=4)

    result = daily_phrases(col, settings, TODAY)

    assert [(item["en"], item["why"]) for item in result] == [
        ("recovered since", WHY_FAILED)
    ]


def test_fresh_starts_at_fresh_min_ivl(col, deck, settings):
    deck.add("old enough", ivl=7)
    deck.add("too young", ivl=6)

    assert ens(daily_phrases(col, settings, TODAY)) == ["old enough"]
    lower = replace(settings, fresh_min_ivl=6)
    assert len(daily_phrases(col, lower, TODAY)) == 2


@pytest.mark.parametrize(
    ("n", "failed", "fresh", "passive"),
    [(8, 2, 2, 4), (5, 0, 1, 4), (7, 1, 2, 4), (1, 0, 0, 1), (12, 2, 2, 8)],
)
def test_places_per_group(col, deck, settings, n, failed, fresh, passive):
    add_failed(deck, 10)
    add_fresh(deck, 10)
    add_passive(deck, 10)

    result = daily_phrases(col, settings, TODAY, n=n)

    expected = [WHY_FAILED] * failed + [WHY_FRESH] * fresh + [WHY_PASSIVE] * passive
    assert whys(result) == expected


@pytest.mark.parametrize(
    ("passive", "fresh", "expected"),
    [
        # Spare places go to passive first, ...
        (10, 10, (2, 2, 4)),
        # ... then to fresh, ...
        (1, 10, (2, 5, 1)),
        # ... and never to failed; the list is then shorter than n.
        (1, 1, (2, 1, 1)),
    ],
)
def test_spare_places(col, deck, settings, passive, fresh, expected):
    add_failed(deck, 10)
    add_fresh(deck, fresh)
    add_passive(deck, passive)

    result = whys(daily_phrases(col, settings, TODAY))

    assert tuple(result.count(w) for w in (WHY_FAILED, WHY_FRESH, WHY_PASSIVE)) == (
        expected
    )


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("passive_n", [WHY_FAILED] * 2 + [WHY_FRESH] * 6),
        ("fresh_n", [WHY_FAILED] * 2 + [WHY_PASSIVE] * 6),
        ("failed_n", [WHY_FRESH] * 2 + [WHY_PASSIVE] * 6),
    ],
)
def test_a_count_of_zero_turns_the_group_off(col, deck, settings, key, expected):
    add_failed(deck, 10)
    add_fresh(deck, 10)
    add_passive(deck, 10)

    result = daily_phrases(col, replace(settings, **{key: 0}), TODAY)

    assert whys(result) == expected


def test_be_on_track_duplicates_on_track(col, deck, settings):
    deck.add("in charge")
    deck.add("to be in charge", ivl=100)

    assert len(daily_phrases(col, settings, TODAY)) == 1
    assert daily_phrases(col, settings, TODAY, exclude=["be in charge"]) == []


def pool_of(*items):
    return [Phrase(i, en, "pl", why) for i, (en, why) in enumerate(items)]


def chosen_ids(pool, n, passive_n=4, fresh_n=2, failed_n=2):
    chosen = select(
        pool, n, passive_n=passive_n, fresh_n=fresh_n, failed_n=failed_n
    )
    return [p.note_id for p in chosen]


def test_an_expression_takes_the_place_of_a_word_of_its_own_group():
    pool = pool_of(
        ("word", WHY_FAILED),
        ("word", WHY_FAILED),
        ("two words", WHY_FAILED),
        ("word", WHY_FRESH),
        ("word", WHY_FRESH),
        ("two words", WHY_FRESH),
        ("two words", WHY_FRESH),
        *[("word", WHY_PASSIVE)] * 4,
        *[("two words", WHY_PASSIVE)] * 4,
    )

    chosen = select(pool, 8, passive_n=4, fresh_n=2, failed_n=2)

    assert [p.why for p in chosen] == (
        [WHY_FAILED] * 2 + [WHY_FRESH] * 2 + [WHY_PASSIVE] * 4
    )
    # Five swaps are enough: the lower-priority groups give way first.
    assert [p.note_id for p in chosen] == [0, 2, 5, 6, 7, 8, 11, 12]


def test_a_group_without_expressions_keeps_its_words():
    pool = pool_of(
        *[("word", WHY_FAILED)] * 2,
        *[("two words", WHY_FRESH)] * 6,
        *[("word", WHY_PASSIVE)] * 4,
    )

    # Only 2 of 8 are expressions: no place moves to another group.
    assert chosen_ids(pool, 8) == [0, 1, 2, 3, 8, 9, 10, 11]


def test_notes_left_out_by_the_note_type_filter_are_counted(col, deck, settings):
    deck.add("look into")
    deck.add("another type", note_type="Basic")
    deck.add_cloze("I {{c1::gave up}}.")
    deck.add_cloze("We {{c1::carried on}}.")
    deck.add_cloze("{{c1::Never}} studied.", state="new")
    deck.add_cloze("{{c1::Not}} tagged.", tags=("gramatyka",))

    assert skipped_by_note_type(col, settings) == {"Basic": 1, "Luka + Audio": 2}


def test_notes_left_out_as_sentences_or_still_failing_are_counted(
    col, deck, settings
):
    deck.add("look into")
    deck.add("I gave up.")
    deck.add("We carried on.", ivl=100)
    deck.add("Too young to count.", ivl=2)
    deck.review(deck.add("still failing"), ease=1)
    fail_then_pass(deck, deck.add("recovered since"))

    assert left_out(col, settings) == {"sentence": 2, "failed_again": 1}
