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
    deck.review(failed, days_ago=2, ease=1)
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
    assert [item["why"] for item in result[1:]] == [WHY_FRESH] * 3 + [WHY_PASSIVE] * 2
    assert sorted(ens(result[4:])) == ["failed long ago", "passed and mature"]


def test_five_of_eight_are_multiword(col, deck, settings):
    for index in range(8):
        failed = deck.add(f"single{index}")
        deck.review(failed, ease=1)
    for index in range(6):
        deck.add(f"two words {index}")

    result = daily_phrases(col, settings, TODAY)

    assert len(result) == 8
    assert sum(is_expression(en) for en in ens(result)) == 5
    # Priority is kept: the remaining failed single words still come first.
    assert [item["why"] for item in result] == [WHY_FAILED] * 3 + [WHY_FRESH] * 5


def test_single_words_fill_up_when_multiword_ones_run_out():
    pool = [Phrase(i, f"word{i}", "pl", "x") for i in range(10)]
    pool.append(Phrase(99, "two words", "pl", "x"))

    chosen = select(pool, 8, passive_n=2)

    assert len(chosen) == 8
    assert [p.note_id for p in chosen] == [0, 1, 2, 3, 4, 5, 6, 99]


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


def test_sentences_do_not_count_towards_the_five(col, deck, settings):
    for index in range(10):
        failed = deck.add(f"This is sentence number {index}.")
        deck.review(failed, ease=1)
    for index in range(6):
        deck.add(f"fixed phrase {index}")

    result = daily_phrases(col, settings, TODAY)

    assert [is_expression(en) for en in ens(result)] == [False] * 3 + [True] * 5
    assert [item["why"] for item in result] == [WHY_FAILED] * 3 + [WHY_FRESH] * 5


def test_commas_are_dropped_from_sentences(col, deck, settings):
    deck.add("After lunch, we left.")

    (item,) = daily_phrases(col, settings, TODAY)

    assert item["en"] == "After lunch we left."
    assert daily_phrases(col, settings, TODAY, exclude=[item["en"]]) == []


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
    deck.review(failed, ease=1)

    (item,) = daily_phrases(col, settings, TODAY)

    assert item == {"id": failed, "en": "give up", "pl": "poddać się", "why": "failed"}


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("I tried; it failed.", "I tried it failed."),
        ("make sure; ensure", "make sure / ensure"),
        ("make sure, ensure;", "make sure / ensure"),
    ],
)
def test_en_has_no_list_separators(col, deck, settings, phrase, expected):
    deck.add(phrase)

    assert ens(daily_phrases(col, settings, TODAY)) == [expected]


def whys(result):
    return [item["why"] for item in result]


def add_failed(deck, count):
    for index in range(count):
        deck.review(deck.add(f"failed phrase {index}"), ease=1)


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


def test_passive_places_are_kept_when_failed_cards_could_fill_the_list(
    col, deck, settings
):
    add_failed(deck, 10)
    add_passive(deck, 5)

    result = daily_phrases(col, settings, TODAY)

    assert whys(result) == [WHY_FAILED] * 6 + [WHY_PASSIVE] * 2


def test_more_passive_phrases_fill_the_empty_places(col, deck, settings):
    add_failed(deck, 1)
    add_passive(deck, 6)

    result = daily_phrases(col, settings, TODAY, n=5)

    assert whys(result) == [WHY_FAILED] + [WHY_PASSIVE] * 4


def test_passive_comes_first_when_n_is_below_passive_n(col, deck, settings):
    add_failed(deck, 3)
    add_passive(deck, 3)

    assert whys(daily_phrases(col, settings, TODAY, n=1)) == [WHY_PASSIVE]


def test_passive_n_zero_turns_the_group_off(col, deck, settings):
    add_failed(deck, 1)
    add_passive(deck, 5)

    result = daily_phrases(col, replace(settings, passive_n=0), TODAY)

    assert whys(result) == [WHY_FAILED]


def pool_of(*items):
    return [Phrase(i, en, "pl", why) for i, (en, why) in enumerate(items)]


def chosen_ids(pool, n, passive_n=2):
    return [p.note_id for p in select(pool, n, passive_n=passive_n)]


def test_expressions_never_push_passive_phrases_below_passive_n():
    pool = pool_of(
        *[("word", WHY_FAILED)] * 6,
        *[("two words", WHY_FRESH)] * 6,
        *[("word", WHY_PASSIVE)] * 2,
    )

    # Five failed words make room; both passive words stay.
    assert chosen_ids(pool, 8) == [0, 6, 7, 8, 9, 10, 12, 13]


def test_a_passive_word_gives_way_to_a_passive_expression_only():
    pool = pool_of(
        ("two words", WHY_FAILED),
        ("more words", WHY_FAILED),
        ("word", WHY_PASSIVE),
        ("word", WHY_PASSIVE),
        ("two words", WHY_PASSIVE),
    )

    # The second failed expression finds nothing to replace and is skipped.
    assert chosen_ids(pool, 3) == [0, 2, 4]


def test_notes_left_out_by_the_note_type_filter_are_counted(col, deck, settings):
    deck.add("look into")
    deck.add("another type", note_type="Basic")
    deck.add_cloze("I {{c1::gave up}}.")
    deck.add_cloze("We {{c1::carried on}}.")
    deck.add_cloze("{{c1::Never}} studied.", state="new")
    deck.add_cloze("{{c1::Not}} tagged.", tags=("gramatyka",))

    assert skipped_by_note_type(col, settings) == {"Basic": 1, "Luka + Audio": 2}
