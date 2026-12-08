import dataclasses

import pytest

from anki_bridge.cards import (
    english_phrase,
    get_notes,
    html_to_text,
    native_meaning,
    normalize_phrase,
    read_note,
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


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("To give up.", "give up"),
        ("be in charge", "in charge"),
        ("to be in charge", "in charge"),
        ("be", "be"),
        ("to be", "be"),
        ("beat the odds", "beat the odds"),
    ],
)
def test_normalize_phrase(phrase, expected):
    assert normalize_phrase(phrase) == expected


def test_search_notes_strips_html_and_orders_newest_first(col, deck, settings):
    first = deck.add("look into", ivl=12, lapses=2)
    second = deck.add("give up")

    result = search_notes(col, settings, "deck:Angielski")

    assert result["total"] == 2
    assert [item["id"] for item in result["notes"]] == [second, first]
    assert result["notes"][1] == {
        "id": first,
        "front": "znaczenie\nPowiedz",
        "back": "look into\nExample.\nx",
        "tags": ["zwrot"],
        "deck": "Angielski::Słowa",
        "interval": 12,
        "lapses": 2,
    }
    limited = search_notes(col, settings, "deck:Angielski", limit=1)
    assert (limited["total"], len(limited["notes"])) == (2, 1)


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


PROMPT = "<br><small style='color:#888'>Powiedz</small>"


@pytest.mark.parametrize(
    ("back", "expected"),
    [
        pytest.param(
            "<b>look into</b><br><br><i>I will look into it.</i><br><small>n</small>",
            {"en": "look into", "pl": "zbadać"},
            id="word",
        ),
        pytest.param(
            "<b>I will look into it.</b><br><br>"
            "<small><b>look into</b> = przyjrzeć się</small>",
            {"en": "look into", "pl": "przyjrzeć się"},
            id="key phrase",
        ),
        pytest.param(
            "<b>I have been here.</b><br><br><span style='color:#a33'>Nie: "
            "<s>I am <i>here</i> since Monday.</s></span><br><small>rule</small>",
            {
                "en": "I have been here.",
                "pl": "zbadać",
                "wrong": "I am here since Monday.",
            },
            id="mistake",
        ),
        pytest.param(
            "<b>It is up to you.</b><br><br><small>was: it depends from you</small>",
            {"en": "It is up to you.", "pl": "zbadać"},
            id="note",
        ),
        pytest.param(
            "<b>It is up to you.</b><br><small><b>up to</b> is informal</small>",
            {"en": "It is up to you.", "pl": "zbadać"},
            id="small with bold only",
        ),
        pytest.param(
            "<b>It is up to you.</b><br><small>up to = zależy od</small>",
            {"en": "It is up to you.", "pl": "zbadać"},
            id="small with equals only",
        ),
        pytest.param(
            "<del>I am agree.</del><br>I agree.",
            {"en": "I agree.", "pl": "zbadać", "wrong": "I am agree."},
            id="mistake without bold",
        ),
    ],
)
def test_read_note_basic(col, deck, settings, back, expected):
    note_id = deck.add("-", front="zbadać" + PROMPT, back=back)

    assert read_note(col.get_note(note_id), settings) == expected


@pytest.mark.parametrize(
    ("audio", "expected"),
    [
        ("<div>I depend on you.</div>", "I depend on you."),
        ("", "I depend on you, at work."),
    ],
)
def test_read_note_cloze(col, deck, settings, audio, expected):
    note_id = deck.add_cloze(
        "I <b>depend</b> {{c1::on}} you, {{c2::at::prep}} work.",
        "zależę <i>od</i> ciebie",
        audio=audio,
    )

    assert read_note(col.get_note(note_id), settings) == {
        "en": expected,
        "pl": "zależę od ciebie",
    }


@pytest.mark.parametrize("note_id", [0, -1, 2**63])
def test_get_notes_rejects_impossible_ids(col, note_id):
    with pytest.raises(ValidationFailed, match="note id"):
        get_notes(col, [note_id])


@pytest.mark.parametrize("key", ["cloze_field_text", "cloze_field_hint"])
def test_a_misconfigured_cloze_field_is_named(col, deck, settings, key):
    note_id = deck.add_cloze("I am {{c1::here}}.")
    wrong = dataclasses.replace(settings, **{key: "Missing"})

    with pytest.raises(NotFound, match="Missing"):
        read_note(col.get_note(note_id), wrong)
