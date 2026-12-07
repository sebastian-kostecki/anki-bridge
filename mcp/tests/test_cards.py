import pytest

from anki_bridge.cards import (
    english_phrase,
    get_notes,
    html_to_text,
    native_meaning,
    search_notes,
)
from anki_bridge.errors import NotFound, ValidationFailed


def test_html_to_text():
    html = (
        "<style>b{}</style><div>Ala&nbsp;&amp; <b>kot</b></div>"
        "<br/>two<br>[sound:el_0123.mp3]<span style='color:red'>  three </span>"
    )
    assert html_to_text(html) == "Ala & kot\ntwo\nthree"


def test_word_card_back():
    back = "<b>look into</b><br><br><i>I will look into it.</i><br><small>n</small>"
    assert english_phrase(back) == "look into"


def test_mistake_card_back():
    back = (
        "<b>I have been here.</b><br><br><span style='color:#a33'>Nie: "
        "<s>I am here since Monday.</s></span><br><small>rule</small>"
    )
    assert english_phrase(back) == "I have been here."


def test_commas_are_kept():
    assert english_phrase("<b>After lunch, we left.</b>") == "After lunch, we left."


def test_back_without_bold_uses_the_first_line_that_is_not_a_note():
    assert english_phrase("<small>note</small><br>look into<br>more") == "look into"


@pytest.mark.parametrize(
    ("front", "expected"),
    [
        ("zbadać<br><small>Powiedz</small>", "zbadać"),
        ("zbadać (użyj: look) [formalnie]<br><small>p</small>", "zbadać"),
        ("<div>zbadać</div><div>(użyj: look (into))</div>", "zbadać"),
        ("<small>tylko mały tekst</small>", "tylko mały tekst"),
    ],
)
def test_native_meaning(front, expected):
    assert native_meaning(front) == expected


def test_search_notes_strips_html_and_orders_newest_first(col, deck, settings):
    first = deck.add("look into", ivl=12, lapses=2)
    second = deck.add("give up")

    result = search_notes(col, settings, "deck:Angielski")

    assert [item["id"] for item in result] == [second, first]
    assert result[1] == {
        "id": first,
        "front": "znaczenie\nPowiedz",
        "back": "look into\nExample.\nx",
        "tags": ["zwrot"],
        "deck": "Angielski::Słowa",
        "interval": 12,
        "lapses": 2,
    }
    assert len(search_notes(col, settings, "deck:Angielski", limit=1)) == 1


def test_search_notes_validates_input(col, deck, settings):
    with pytest.raises(ValidationFailed):
        search_notes(col, settings, "deck:Angielski", limit=101)
    with pytest.raises(ValidationFailed):
        search_notes(col, settings, "(")


def test_get_notes_returns_raw_fields_and_card_stats(col, deck):
    note_id = deck.add("look into", ivl=5, lapses=1)

    (note,) = get_notes(col, [note_id])

    assert note["fields"]["Back"].startswith("<b>look into</b>")
    assert note["note_type"] == "Basic + Audio"
    card = note["cards"][0]
    assert (card["state"], card["interval"], card["lapses"]) == ("review", 5, 1)
    assert card["due_in_days"] == 5
    assert card["suspended"] is False


def test_get_notes_reports_missing_ids(col, deck):
    note_id = deck.add("look into")
    with pytest.raises(NotFound, match="12345"):
        get_notes(col, [note_id, 12345])
    with pytest.raises(ValidationFailed):
        get_notes(col, [])
