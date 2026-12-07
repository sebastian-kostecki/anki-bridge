import datetime as dt

import pytest

from anki_bridge.errors import NotFound, ValidationFailed
from anki_bridge.phrases import (
    WHY_FAILED,
    WHY_FRESH,
    Phrase,
    daily_phrases,
    is_expression,
    select,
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


def test_failed_first_then_fresh_and_mature_cards_are_left_out(col, deck, settings):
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
    assert [item["why"] for item in result[1:]] == [WHY_FRESH] * 3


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

    chosen = select(pool, 8)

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
