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


def test_a_cloze_note_is_found_by_its_sentence_and_hint(col, deck, settings):
    note_id = deck.add_cloze("I depend {{c1::on}} you.", "zależę od ciebie")

    assert ids(find_similar(col, settings, "I depend on you")) == [note_id]
    matches = find_similar(col, settings, "ascertain", native="zależę od ciebie")
    assert ids(matches) == [note_id]


def test_a_key_phrase_card_is_still_found_by_its_sentence(col, deck, settings):
    back = "<b>I will look into it.</b><br><small><b>look into</b> = zbadać</small>"
    note_id = deck.add("-", back=back)

    assert ids(find_similar(col, settings, "I will look into it")) == [note_id]


def test_semicolons_separate_alternatives(col, deck, settings):
    note_id = deck.add("make sure; ensure")

    assert ids(find_similar(col, settings, "ensure")) == [note_id]


@pytest.mark.parametrize("text, native", [("a/" * 300, None), ("ok", "a/" * 300)])
def test_overlong_input_is_rejected(col, settings, notes, text, native):
    with pytest.raises(ValidationFailed, match="characters"):
        find_similar(col, settings, text, native)
