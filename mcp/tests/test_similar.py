import pytest

from anki_bridge.errors import ValidationFailed
from anki_bridge.similar import find_similar


@pytest.fixture
def notes(deck):
    return {
        "sure": deck.add("make sure", "upewnić się"),
        "into": deck.add("look into, investigate", "zbadać", state="suspended"),
        "new": deck.add("give up", "poddać się", state="new", tags=()),
        "other": deck.add("make sure", "upewnić się", deck="Niemiecki"),
    }


def ids(matches):
    return [match["id"] for match in matches]


def test_exact_match_ignores_case_and_punctuation(col, settings, notes):
    (match,) = find_similar(col, settings, "To make sure!")

    assert match["id"] == notes["sure"]
    assert match["score"] == 100
    assert match["back"].startswith("make sure")


def test_threshold_decides(col, settings, notes):
    # "make sure that" scores about 78 against "make sure".
    assert find_similar(col, settings, "make sure that") == []
    assert ids(find_similar(col, settings, "make sure that", threshold=75)) == [
        notes["sure"]
    ]


def test_new_suspended_and_single_alternatives_count(col, settings, notes):
    assert ids(find_similar(col, settings, "investigate")) == [notes["into"]]
    assert ids(find_similar(col, settings, "give up")) == [notes["new"]]


def test_a_sentence_is_not_split_at_its_commas(col, deck, settings):
    note_id = deck.add("After lunch, we left.")

    assert find_similar(col, settings, "we left") == []
    assert ids(find_similar(col, settings, "After lunch we left")) == [note_id]


def test_a_close_native_meaning_also_matches(col, settings, notes):
    assert find_similar(col, settings, "ascertain") == []
    matches = find_similar(col, settings, "ascertain", native="upewnić się")
    assert ids(matches) == [notes["sure"]]


def test_invalid_input(col, settings, notes):
    with pytest.raises(ValidationFailed):
        find_similar(col, settings, " ?! ")
    with pytest.raises(ValidationFailed):
        find_similar(col, settings, "x", threshold=101)
