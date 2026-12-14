"""The write tools on a synthetic collection."""

from __future__ import annotations

import dataclasses
import random
import shutil
import string

import pytest

# anki.collection must be imported before other anki modules.
from anki.collection import Collection

from anki_bridge import similar
from anki_bridge.cards import cloze_gaps, get_notes, read_note
from anki_bridge.errors import NotFound, ValidationFailed
from anki_bridge.similar import find_similar
from anki_bridge.writes import (
    add_cards,
    add_tags,
    remove_tags,
    suspend,
    unsuspend,
    update_note,
)

WORDS = "Angielski::Słowa"
PROMPT = "<br><small style='color:#888'>Powiedz po angielsku</small>"


@pytest.fixture
def words(col, deck):
    """Both note types and an empty target deck."""
    col.decks.id(WORDS)
    return deck


def word(en="look into", native="zbadać sprawę", **extra) -> dict:
    card = {"native": native, "en": en, "example": "We should check the logs."}
    return card | {"tags": ["slowa"]} | extra


def sentence(en, native, **extra) -> dict:
    return {"native": native, "en": en, "note": "a remark", "tags": ["zwrot"]} | extra


def keyed(en, key, native="Całe zdanie po polsku.", **extra) -> dict:
    return {
        "native": native,
        "en": en,
        "key": {"en": key, "native": "znaczenie frazy"},
        "tags": ["zwrot"],
    } | extra


def only_added(col, settings, card) -> int:
    result = add_cards(col, settings, WORDS, [card])
    assert result["skipped"] == []
    (note_id,) = result["added"]
    return note_id


def ids_of(skipped: dict) -> list[int]:
    return [match["id"] for match in skipped["similar_to"]]


def basic_fields(front: str, back: str, audio: str) -> dict:
    return {"Front": front, "Back": back, "Audio": audio, "Nagranie": ""}


WORD = {
    "native": "zbadać",
    "en": "look into",
    "example": "I will look into it.",
    "tags": ["slowa"],
}
KEY = {
    "native": "Przyjrzę się temu.",
    "en": "I will look into it.",
    "key": {"en": "look into", "native": "przyjrzeć się"},
    "tags": ["zwrot"],
}
MISTAKE = {
    "native": "Jestem tu od poniedziałku.",
    "en": "I have been here since Monday.",
    "wrong": "I am here since Monday.",
    "tags": ["zwrot"],
}
NOTE = {
    "native": "To zależy od ciebie.",
    "en": "It is up to you.",
    "note": "instead of: it depends from you",
    "tags": ["zwrot"],
}
CLOZE = {"cloze": "She is good {{c1::at}} chess.", "hint": "dobra w", "tags": ["zwrot"]}

MISTAKE_BACK = (
    "<b>I have been here since Monday.</b><br><br>"
    "<span style='color:#a33'>Nie: <s>I am here since Monday.</s></span>"
)
WORD_BACK = "<b>look into</b><br><br><i>I will look into it.</i>"
KEY_BACK = (
    "<b>I will look into it.</b><br><br><small><b>look into</b> = przyjrzeć się</small>"
)


@pytest.mark.parametrize(
    ("card", "fields", "read"),
    [
        pytest.param(
            WORD,
            basic_fields(
                "zbadać" + PROMPT, WORD_BACK, "look into. I will look into it."
            ),
            {"en": "look into", "pl": "zbadać"},
            id="word",
        ),
        pytest.param(
            WORD | {"note": "informal"},
            basic_fields(
                "zbadać" + PROMPT,
                WORD_BACK + "<br><small>informal</small>",
                "look into. I will look into it.",
            ),
            {"en": "look into", "pl": "zbadać"},
            id="word and note",
        ),
        pytest.param(
            KEY,
            basic_fields(
                "Przyjrzę się temu." + PROMPT, KEY_BACK, "I will look into it."
            ),
            {"en": "look into", "pl": "przyjrzeć się"},
            id="key",
        ),
        pytest.param(
            KEY | {"note": "zamiast: check it"},
            basic_fields(
                "Przyjrzę się temu." + PROMPT,
                KEY_BACK + "<br><small>zamiast: check it</small>",
                "I will look into it.",
            ),
            {"en": "look into", "pl": "przyjrzeć się"},
            id="key and note",
        ),
        pytest.param(
            MISTAKE | {"rule": "present perfect with since"},
            basic_fields(
                "Jestem tu od poniedziałku." + PROMPT,
                MISTAKE_BACK + "<br><small>present perfect with since</small>",
                "I have been here since Monday.",
            ),
            {
                "en": "I have been here since Monday.",
                "pl": "Jestem tu od poniedziałku.",
                "wrong": "I am here since Monday.",
            },
            id="mistake with rule",
        ),
        pytest.param(
            MISTAKE,
            basic_fields(
                "Jestem tu od poniedziałku." + PROMPT,
                MISTAKE_BACK,
                "I have been here since Monday.",
            ),
            {
                "en": "I have been here since Monday.",
                "pl": "Jestem tu od poniedziałku.",
                "wrong": "I am here since Monday.",
            },
            id="mistake without rule",
        ),
        pytest.param(
            NOTE,
            basic_fields(
                "To zależy od ciebie." + PROMPT,
                "<b>It is up to you.</b><br><br>"
                "<small>instead of: it depends from you</small>",
                "It is up to you.",
            ),
            {"en": "It is up to you.", "pl": "To zależy od ciebie."},
            id="note",
        ),
        pytest.param(
            WORD | {"hint": "użyj: look"},
            basic_fields(
                "zbadać"
                + PROMPT
                + "<br><span style='color:#888;font-size:0.7em'>(użyj: look)</span>",
                WORD_BACK,
                "look into. I will look into it.",
            ),
            {"en": "look into", "pl": "zbadać"},
            id="hint",
        ),
        pytest.param(
            CLOZE,
            {
                "Tekst": "She is good {{c1::at}} chess.",
                "Podpowiedz": "dobra w",
                "Audio": "She is good at chess.",
                "Nagranie": "",
            },
            {"en": "She is good at chess.", "pl": "dobra w"},
            id="cloze",
        ),
    ],
)
def test_round_trip(col, words, settings, card, fields, read):
    note_id = only_added(col, settings, card)

    note = col.get_note(note_id)
    assert dict(note.items()) == fields
    assert read_note(note, settings) == read
    assert note.tags == card["tags"]
    assert [col.decks.name(c.did) for c in note.cards()] == [WORDS]
    assert note.note_type()["name"] == (
        "Luka + Audio" if "cloze" in card else "Basic + Audio"
    )


# Markup characters, an entity written out and both kinds of quotes.
ODD = """say "a<b> & 'c' &amp; d\""""


@pytest.mark.parametrize(
    ("card", "read"),
    [
        pytest.param(
            {"native": f"pl {ODD}", "en": f"en {ODD}", "example": ODD},
            {"en": f"en {ODD}", "pl": f"pl {ODD}"},
            id="word",
        ),
        pytest.param(
            {
                "native": ODD,
                "en": ODD,
                "key": {"en": f"en {ODD}", "native": f"pl {ODD}"},
                "note": ODD,
            },
            {"en": f"en {ODD}", "pl": f"pl {ODD}"},
            id="key and note",
        ),
        pytest.param(
            {
                "native": f"pl {ODD}",
                "en": f"en {ODD}",
                "wrong": f"wrong {ODD}",
                "rule": ODD,
            },
            {"en": f"en {ODD}", "pl": f"pl {ODD}", "wrong": f"wrong {ODD}"},
            id="mistake",
        ),
        pytest.param(
            {"native": f"pl {ODD}", "en": f"en {ODD}", "note": ODD, "hint": ODD},
            {"en": f"en {ODD}", "pl": f"pl {ODD}"},
            id="note and hint",
        ),
        pytest.param(
            {"cloze": f"en {ODD} {{{{c1::at}}}} noon", "hint": f"pl {ODD}"},
            {"en": f"en {ODD} at noon", "pl": f"pl {ODD}"},
            id="cloze",
        ),
    ],
)
def test_round_trip_keeps_markup_characters(col, words, settings, card, read):
    note_id = only_added(col, settings, card | {"tags": ["zwrot"]})

    note = col.get_note(note_id)
    assert read_note(note, settings) == read
    for name, value in note.items():
        assert "<b> &" not in value, name
        if value:
            assert "a&lt;b&gt; &amp; " in value, name


@pytest.mark.parametrize(
    ("text", "stored"),
    [
        pytest.param("salt & pepper", "salt &amp; pepper", id="ampersand"),
        pytest.param("1 < 2", "1 &lt; 2", id="less than"),
        pytest.param("an <img tag", "an &lt;img tag", id="unclosed img"),
        pytest.param("a <!-- mark", "a &lt;!-- mark", id="comment"),
    ],
)
def test_cloze_text_is_stored_escaped(col, words, settings, text, stored):
    card = {
        "cloze": f"{text} {{{{c1::at::prep}}}} noon",
        "hint": text,
        "tags": ["zwrot"],
    }

    note_id = only_added(col, settings, card)

    note = col.get_note(note_id)
    assert note["Tekst"] == f"{stored} {{{{c1::at::prep}}}} noon"
    read = {"en": f"{text} at noon", "pl": text}
    assert read_note(note, settings) == read
    # Without the audio text, the sentence comes from the cloze field.
    note["Audio"] = ""
    assert read_note(note, settings) == read
    assert cloze_gaps(col, note.note_type(), "Tekst", note["Tekst"]) == ({1}, {1})


def test_round_trip_of_a_given_audio_text(col, words, settings):
    basic = only_added(col, settings, WORD | {"audio": "Look into it."})
    cloze = only_added(
        col,
        settings,
        {
            "cloze": "He arrived {{c1::on}} Friday.",
            "hint": "w piątek",
            "audio": "He arrived on Friday morning.",
            "tags": ["zwrot"],
        },
    )

    assert col.get_note(basic)["Audio"] == "Look into it."
    assert read_note(col.get_note(basic), settings)["en"] == "look into"
    assert col.get_note(cloze)["Audio"] == "He arrived on Friday morning."
    assert read_note(col.get_note(cloze), settings) == {
        "en": "He arrived on Friday morning.",
        "pl": "w piątek",
    }


def test_a_word_card_audio_text_has_no_double_full_stop(col, words, settings):
    note_id = only_added(
        col, settings, word("Never mind.", example="Never mind, I found it.")
    )

    assert col.get_note(note_id)["Audio"] == "Never mind. Never mind, I found it."


def test_a_similar_sentence_is_skipped(col, words, settings):
    known = words.add("I will call you tomorrow.", pl="Zadzwonię jutro.")
    again = sentence("I will call you tomorrow!", "Odezwę się nazajutrz rano.")
    other = sentence("The train was late again.", "Pociąg znów się spóźnił.")

    result = add_cards(col, settings, WORDS, [again, other])

    (skipped,) = result["skipped"]
    assert skipped["card"] == again
    assert ids_of(skipped) == [known]
    assert skipped["similar_to"][0]["score"] >= 85
    (added,) = result["added"]
    assert read_note(col.get_note(added), settings)["en"] == "The train was late again."


def test_a_cloze_is_compared_without_its_markers(col, words, settings):
    known = words.add("She is good at chess.", pl="Dobrze gra w szachy.")
    # With the markers in, the two would be too far apart.
    strict = dataclasses.replace(settings, similarity_threshold=100.0)

    result = add_cards(col, strict, WORDS, [CLOZE])

    assert result["added"] == []
    assert ids_of(result["skipped"][0]) == [known]


KEY_SENTENCE = (
    "<b>We must make sure everything works before the release.</b><br><br>"
    "<small><b>make sure</b> = upewnić się</small>"
)
WORD_CARD = "<b>make sure</b><br><br><i>Make sure it is off.</i>"
NEW_SENTENCE = "Could you lock the door at night, please?"


@pytest.mark.parametrize(
    ("existing", "card"),
    [
        pytest.param(
            KEY_SENTENCE, keyed(NEW_SENTENCE, "Make sure"), id="key against key"
        ),
        pytest.param(
            KEY_SENTENCE,
            keyed(NEW_SENTENCE, "to make sure."),
            id="key written differently",
        ),
        pytest.param(
            WORD_CARD, keyed(NEW_SENTENCE, "make sure"), id="key against word card"
        ),
        pytest.param(
            KEY_SENTENCE,
            word("make sure", "dopilnować"),
            id="word card against key",
        ),
    ],
)
def test_a_known_key_phrase_is_skipped(col, words, settings, existing, card):
    known = words.add(
        "-", front="upewnij się" + PROMPT, back=existing, deck="Angielski::Rozmowy"
    )
    # The sentences are unalike: only the phrase can tell.
    assert find_similar(col, settings, card["en"], card["native"]) == []

    result = add_cards(col, settings, WORDS, [card])

    assert result["added"] == []
    (skipped,) = result["skipped"]
    assert skipped["card"] == card
    assert ids_of(skipped) == [known]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            keyed("Fill in this form before noon.", "fill in", "Wypełnij to."),
            keyed("My neighbour can cover for me.", "Fill in", "Zastąpi mnie."),
            id="same key phrase",
        ),
        pytest.param(
            word("look into", "zbadać"),
            keyed("Our team will check that soon.", "look into", "Sprawdzimy."),
            id="key after word card",
        ),
        pytest.param(
            keyed("Our team will check that soon.", "look into", "Sprawdzimy."),
            word("look into", "zbadać"),
            id="word card after key",
        ),
        pytest.param(
            sentence("I will call you tomorrow.", "Zadzwonię jutro."),
            sentence("I will call you tomorrow!", "Odezwę się nazajutrz rano."),
            id="similar sentence",
        ),
    ],
)
def test_a_card_is_compared_with_earlier_ones_of_the_call(
    col, words, settings, first, second
):
    result = add_cards(col, settings, WORDS, [first, second])

    (added,) = result["added"]
    (skipped,) = result["skipped"]
    assert skipped["card"] == second
    assert ids_of(skipped) == [added]
    assert col.note_count() == 1


def outcome(col, settings, results) -> dict:
    """The results of one or more add_cards calls, with the id of a note added in
    them replaced by its position in added."""
    added = [note_id for result in results for note_id in result["added"]]
    position = {note_id: f"added {index}" for index, note_id in enumerate(added)}
    return {
        "added": [read_note(col.get_note(note_id), settings) for note_id in added],
        "skipped": [
            (
                entry["card"],
                [
                    (position.get(match["id"], match["id"]), match["score"])
                    for match in entry["similar_to"]
                ],
            )
            for result in results
            for entry in result["skipped"]
        ],
    }


def test_a_batch_gives_the_same_result_as_one_by_one(
    col, words, settings, tmp_path, monkeypatch
):
    word_note = words.add("look into", "zbadać")
    key_note = words.add(
        "-", front="upewnij się" + PROMPT, back=KEY_SENTENCE, deck="Angielski::Rozmowy"
    )
    sentence_note = words.add("I will call you tomorrow.", "Zadzwonię jutro.")
    cloze_note = words.add_cloze("I depend {{c1::on}} you.", "zależę od ciebie")
    # More than MAX_MATCHES, with unequal scores and equal ones.
    reports = [
        words.add(f"Please send me the report number {number}.", "raport")
        for number in [*range(100, 112), *range(1, 14)]
    ]

    crowded = sentence("Please send me the report number.", "Czekam na zestawienie.")
    near_miss = sentence("I will see you tomorrow.", "Spotkamy się nazajutrz.")
    batch = [
        sentence("The train was late again.", "Pociąg znów się spóźnił."),
        word("look into", "prześledzić dokładnie"),
        keyed(NEW_SENTENCE, "make sure", "Zamkniesz na noc?"),
        sentence("I will call you tomorrow!", "Odezwę się nazajutrz rano."),
        {"cloze": "I depend {{c1::on}} you.", "hint": "polegam", "tags": ["zwrot"]},
        word("give up", "poddać się", example="Never give up."),
        keyed("My neighbour would not surrender.", "to give up", "Sąsiad walczył."),
        sentence("Could you water the plants on Sunday?", "Podlejesz kwiaty?"),
        sentence("Could you water the plants on Sunday", "Zajmiesz się roślinami?"),
        near_miss,
        crowded,
        {
            "cloze": "The museum opens {{c1::at}} noon.",
            "hint": "otwierają w południe",
            "tags": ["zwrot"],
        },
        sentence("The museum opens at noon!", "Wejście od dwunastej."),
        # Only the native meaning is alike.
        sentence("Ring me at dawn, would you?", "Zadzwonię jutro."),
    ]

    # The scenarios are real: a near miss, and more matches than are returned.
    assert find_similar(col, settings, near_miss["en"], near_miss["native"]) == []
    (close,) = find_similar(
        col, settings, near_miss["en"], near_miss["native"], threshold=75
    )
    assert close["id"] == sentence_note
    with monkeypatch.context() as patch:
        patch.setattr(similar, "MAX_MATCHES", 100)
        found = find_similar(col, settings, crowded["en"], crowded["native"])
    assert len(found) == len(reports) > similar.MAX_MATCHES
    assert len({match["score"] for match in found}) > 1

    col.close()
    shutil.copy(tmp_path / "synthetic.anki2", tmp_path / "copy.anki2")
    col.reopen()
    other = Collection(str(tmp_path / "copy.anki2"))
    try:
        together = outcome(col, settings, [add_cards(col, settings, WORDS, batch)])
        one_by_one = outcome(
            other,
            settings,
            [add_cards(other, settings, WORDS, [card]) for card in batch],
        )
    finally:
        other.close()

    assert together == one_by_one

    assert [read["en"] for read in together["added"]] == [
        "The train was late again.",
        "give up",
        "Could you water the plants on Sunday?",
        "I will see you tomorrow.",
        "The museum opens at noon.",
    ]
    skipped = together["skipped"]
    assert [card for card, _ in skipped] == [
        batch[index] for index in (1, 2, 3, 4, 6, 8, 10, 12, 13)
    ]
    matched = [[note for note, _ in matches] for _, matches in skipped]
    crowd = matched.pop(6)
    assert matched == [
        [word_note],
        [key_note],
        [sentence_note],
        [cloze_note],
        ["added 1"],
        ["added 2"],
        ["added 4"],
        [sentence_note],
    ]
    assert len(crowd) == similar.MAX_MATCHES
    assert crowd == [match["id"] for match in found[: similar.MAX_MATCHES]]


def test_a_call_reads_each_note_once(col, words, settings, monkeypatch):
    letters = random.Random(0)

    def phrase() -> str:
        """Random words, so that no two phrases are alike."""
        return " ".join(
            "".join(letters.choices(string.ascii_lowercase, k=8)) for _ in range(3)
        )

    texts = [(phrase(), phrase()) for _ in range(200)]
    existing = [words.add(en, pl) for en, pl in texts]
    cards = [sentence(f"{phrase()}.", phrase()) for _ in range(48)]
    # One duplicate of a note in the collection and one of an earlier card.
    cards += [sentence(*texts[0]), cards[0]]

    reads = []
    get_note = col.get_note

    def counted(note_id):
        reads.append(note_id)
        return get_note(note_id)

    monkeypatch.setattr(col, "get_note", counted)

    result = add_cards(col, settings, WORDS, cards)

    assert len(result["added"]) == 48
    assert len(result["skipped"]) == 2
    assert sorted(reads) == sorted(existing + result["added"])


@pytest.mark.parametrize(
    "target", ["Angielski::Missing", "Missing", "Other", "AngielskiPlus"]
)
def test_a_deck_that_may_not_take_cards_is_refused(col, words, settings, target):
    col.decks.id("Other")
    col.decks.id("AngielskiPlus")
    decks = sorted(d.name for d in col.decks.all_names_and_ids())

    with pytest.raises(ValidationFailed, match="deck"):
        add_cards(col, settings, target, [WORD])

    assert col.note_count() == 0
    assert sorted(d.name for d in col.decks.all_names_and_ids()) == decks


def test_a_filtered_deck_under_the_parent_is_refused(col, words, settings):
    # Its name passes the parent check.
    target = f"{settings.parent_deck}::Cram"
    col.decks.new_filtered(target)

    with pytest.raises(ValidationFailed, match="filtered"):
        add_cards(col, settings, target, [WORD])

    assert col.note_count() == 0


def test_the_parent_deck_itself_takes_cards(col, words, settings):
    result = add_cards(col, settings, "Angielski", [WORD])

    assert len(result["added"]) == 1


BARE = {"native": "dom", "en": "house", "tags": ["slowa"]}


@pytest.mark.parametrize(
    "card",
    [
        pytest.param(BARE, id="no variant"),
        pytest.param(BARE | {"example": "x", "wrong": "y"}, id="example and wrong"),
        pytest.param(BARE | {"rule": "r"}, id="rule without wrong"),
        pytest.param(BARE | {"note": "n", "rule": "r"}, id="note and rule"),
        pytest.param(
            BARE | {"example": "x", "key": {"en": "a", "native": "b"}},
            id="key and example",
        ),
        pytest.param(BARE | {"wrong": "y", "note": "n"}, id="wrong and note"),
        pytest.param(BARE | {"note": " "}, id="empty note"),
        pytest.param(BARE | {"note": "n" * 501}, id="too long"),
        pytest.param({"en": "house", "note": "n", "tags": ["t"]}, id="no native"),
        pytest.param(BARE | {"note": "n", "tags": []}, id="no tags"),
        pytest.param(BARE | {"note": "n", "tags": ["two words"]}, id="spaced tag"),
        pytest.param(CLOZE | {"cloze": "No gap here."}, id="cloze without a gap"),
        pytest.param(CLOZE | {"native": "x"}, id="cloze with a basic key"),
        pytest.param({"cloze": "{{c1::a}} b", "tags": ["t"]}, id="cloze without hint"),
    ],
)
def test_an_invalid_card_refuses_the_whole_call(col, words, settings, card):
    with pytest.raises(ValidationFailed):
        add_cards(col, settings, WORDS, [WORD, card])

    assert col.note_count() == 0


def test_a_word_card_with_a_too_long_audio_text_is_refused(col, words, settings):
    # "look into. " and the example: 501 characters.
    long = word(example="x" * 489 + ".")

    with pytest.raises(ValidationFailed, match=r"cards\[1\]: .*example.*audio"):
        add_cards(col, settings, WORDS, [NOTE, long])
    assert col.note_count() == 0

    note_id = only_added(col, settings, long | {"audio": "Look into it."})
    assert col.get_note(note_id)["Audio"] == "Look into it."


def test_a_word_card_audio_text_of_500_characters_is_taken(col, words, settings):
    note_id = only_added(col, settings, word(example="x" * 488 + "."))

    assert len(col.get_note(note_id)["Audio"]) == 500


def test_the_number_of_cards_per_call_is_limited(col, words, settings):
    with pytest.raises(ValidationFailed, match="50"):
        add_cards(col, settings, WORDS, [WORD] * 51)
    with pytest.raises(ValidationFailed):
        add_cards(col, settings, WORDS, [])

    assert col.note_count() == 0


@pytest.mark.parametrize(
    "change", [{"cloze_note_type": "Missing"}, {"cloze_field_hint": "Missing"}]
)
def test_a_missing_note_type_or_field_adds_nothing(col, words, settings, change):
    wrong = dataclasses.replace(settings, **change)

    with pytest.raises(NotFound, match="Missing"):
        add_cards(col, wrong, WORDS, [WORD, CLOZE])

    assert col.note_count() == 0


@pytest.mark.parametrize(
    ("card", "fields"),
    [
        pytest.param(NOTE, {"back": ""}, id="no english"),
        pytest.param(NOTE, {"front": ""}, id="no native"),
        pytest.param(
            NOTE, {"audio": "New.", "back": "<br>"}, id="one good field, one bad"
        ),
        pytest.param(CLOZE, {"back": ""}, id="cloze without hint"),
        pytest.param(CLOZE, {"front": "", "audio": ""}, id="cloze without sentence"),
    ],
)
def test_an_update_that_stops_a_note_reading_saves_nothing(
    col, words, settings, card, fields
):
    note_id = only_added(col, settings, card)
    before = dict(col.get_note(note_id).items())

    with pytest.raises(ValidationFailed, match="read"):
        update_note(col, settings, note_id, fields)

    assert dict(col.get_note(note_id).items()) == before


def with_recording(col, settings, card) -> int:
    note_id = only_added(col, settings, card)
    note = col.get_note(note_id)
    note["Nagranie"] = "[sound:el_0123.mp3]"
    col.update_note(note)
    return note_id


def test_update_note_leaves_the_audio_file_field_alone(col, words, settings):
    note_id = with_recording(col, settings, NOTE)

    result = update_note(
        col,
        settings,
        note_id,
        {"front": "To twoja decyzja.", "back": "<b>Your call.</b>", "audio": "Call."},
    )

    expected = {
        "Front": "To twoja decyzja.",
        "Back": "<b>Your call.</b>",
        "Audio": "Call.",
        "Nagranie": "[sound:el_0123.mp3]",
    }
    assert dict(col.get_note(note_id).items()) == expected
    (note,) = get_notes(col, [note_id])
    assert result == note | {"audio_outdated": True}

    with pytest.raises(ValidationFailed):
        update_note(col, settings, note_id, {"Nagranie": ""})
    assert col.get_note(note_id)["Nagranie"] == "[sound:el_0123.mp3]"


@pytest.mark.parametrize(
    ("markup", "name"),
    [
        pytest.param('<video src="v.mp4"></video>', "v.mp4", id="video"),
        pytest.param('<img\nsrc="n.png">', "n.png", id="line break before src"),
        pytest.param('<img alt="a>b" src="q.png">', "q.png", id="bracket in alt"),
        pytest.param('<audio><source src="s.mp3"></audio>', "s.mp3", id="source"),
        pytest.param('<object data="o.svg"></object>', "o.svg", id="object"),
        pytest.param("<img src=u.png>", "u.png", id="unquoted"),
    ],
)
def test_an_update_keeps_every_form_of_media_reference(
    col, words, settings, markup, name
):
    note_id = words.add("house", back=f"house {markup}")

    with pytest.raises(ValidationFailed, match=f"back would lose {name}"):
        update_note(col, settings, note_id, {"back": "house"})

    update_note(col, settings, note_id, {"back": f"home {markup}"})
    assert col.get_note(note_id)["Back"] == f"home {markup}"


def test_an_update_may_change_a_latex_formula(col, words, settings):
    note_id = words.add("house", back="[latex]x^2[/latex] [$]y[/$]")

    update_note(col, settings, note_id, {"back": "[latex]x^3[/latex]"})

    assert col.get_note(note_id)["Back"] == "[latex]x^3[/latex]"


def test_a_plain_cloze_keeps_its_gaps(col, words, settings):
    note_id = only_added(col, settings, CLOZE)

    note = col.get_note(note_id)
    assert cloze_gaps(col, note.note_type(), "Tekst", note["Tekst"]) == ({1}, {1})


MEDIA_FRONT = 'dom <img src="b.png">'
MEDIA_BACK = "<b>house</b> [sound:a.mp3]"


@pytest.mark.parametrize(
    ("fields", "lost"),
    [
        pytest.param({"back": "<b>house</b>"}, "back would lose a.mp3", id="sound"),
        pytest.param({"front": "dom"}, "front would lose b.png", id="image"),
        pytest.param(
            {"back": "<b>home</b> [sound:c.mp3]"},
            "back would lose a.mp3",
            id="replaced",
        ),
        pytest.param(
            {"front": "chata " + MEDIA_FRONT, "back": "<b>home</b>"},
            "back would lose a.mp3",
            id="one good field, one bad",
        ),
    ],
)
def test_an_update_that_drops_a_media_reference_saves_nothing(
    col, words, settings, fields, lost
):
    note_id = words.add("house", front=MEDIA_FRONT, back=MEDIA_BACK)
    before = dict(col.get_note(note_id).items())

    with pytest.raises(ValidationFailed, match=lost):
        update_note(col, settings, note_id, fields)

    assert dict(col.get_note(note_id).items()) == before


def test_an_update_of_the_audio_text_keeps_its_media_reference(col, words, settings):
    note_id = words.add("house")
    update_note(col, settings, note_id, {"audio": "House. [sound:a.mp3]"})

    with pytest.raises(ValidationFailed, match="audio would lose a.mp3"):
        update_note(col, settings, note_id, {"audio": "House."})

    assert col.get_note(note_id)["Audio"] == "House. [sound:a.mp3]"


def test_an_update_may_change_the_text_around_media_and_add_more(col, words, settings):
    note_id = words.add("house", front=MEDIA_FRONT, back=MEDIA_BACK)
    front = "<img src='b.png'><br>chata"
    back = "[sound:a.mp3] <b>home</b> <img src=\"c.png\">"

    update_note(col, settings, note_id, {"front": front, "back": back})

    note = col.get_note(note_id)
    assert (note["Front"], note["Back"]) == (front, back)


def test_update_note_of_a_cloze_note_takes_text_and_hint(col, words, settings):
    note_id = with_recording(col, settings, CLOZE)

    update_note(
        col,
        settings,
        note_id,
        {"front": "I rely {{c1::on}} you.", "back": "polegam na"},
    )

    note = col.get_note(note_id)
    assert note["Tekst"] == "I rely {{c1::on}} you."
    assert note["Podpowiedz"] == "polegam na"
    assert note["Audio"] == "She is good at chess."
    assert note["Nagranie"] == "[sound:el_0123.mp3]"


ONE_GAP = "She is good {{c1::at}} chess."
TWO_GAPS = "She is {{c1::good}} at {{c2::chess}}."


@pytest.mark.parametrize(
    ("text", "fields", "missing"),
    [
        pytest.param(ONE_GAP, {"front": "She is good at chess."}, [1], id="no gap"),
        pytest.param(ONE_GAP, {"front": ""}, [1], id="no text, audio kept"),
        pytest.param(ONE_GAP, {"front": "Good {{c1::}} chess."}, [1], id="empty"),
        pytest.param(
            ONE_GAP, {"front": "Good {{c1:: ::prep}} chess."}, [1], id="blank"
        ),
        pytest.param(
            ONE_GAP, {"front": "Good {{c1::<br>&nbsp;}} chess."}, [1], id="blank HTML"
        ),
        pytest.param(ONE_GAP, {"front": "Good {{c0::at}} chess."}, [1], id="c0"),
        pytest.param(
            ONE_GAP, {"front": "Good {{c2::at}} chess."}, [1], id="renumbered"
        ),
        pytest.param(
            ONE_GAP,
            {"front": "Good at chess.", "back": "{{c1::dobra}} w"},
            [1],
            id="gap in the hint only",
        ),
        pytest.param(
            TWO_GAPS, {"front": "She is {{c1::good}} at it."}, [2], id="second dropped"
        ),
        pytest.param(
            TWO_GAPS,
            {"front": "She is {{c1::good}} at {{c2::}}."},
            [2],
            id="second emptied",
        ),
        pytest.param(
            TWO_GAPS,
            {"front": "She is good at chess.", "back": "dobra", "audio": "New."},
            [1, 2],
            id="both dropped",
        ),
    ],
)
def test_an_update_that_loses_a_cloze_gap_saves_nothing(
    col, words, settings, text, fields, missing
):
    note_id = words.add_cloze(text, audio="She is good at chess.")
    before = dict(col.get_note(note_id).items())

    with pytest.raises(ValidationFailed) as refused:
        update_note(col, settings, note_id, fields)

    named = [n for n in (1, 2) if f"{{{{c{n}::...}}}}" in str(refused.value)]
    assert named == missing
    assert dict(col.get_note(note_id).items()) == before
    assert col.note_count() == 1


@pytest.mark.parametrize(
    ("text", "front"),
    [
        pytest.param(ONE_GAP, "I am {{c1::at::prep}} home.", id="reworded"),
        pytest.param(ONE_GAP, TWO_GAPS, id="gap added"),
        pytest.param(TWO_GAPS, "{{c2::Chess}} is {{c1::fun}}.", id="two kept"),
        pytest.param(TWO_GAPS, "It is {{c1,2::fun}}.", id="shared deletion"),
        pytest.param(ONE_GAP, 'This is {{c1::<img src="a.jpg">}}.', id="image"),
    ],
)
def test_an_update_that_keeps_every_cloze_gap_is_saved(
    col, words, settings, text, front
):
    note_id = words.add_cloze(text, audio="She is good at chess.")

    update_note(col, settings, note_id, {"front": front})

    assert col.get_note(note_id)["Tekst"] == front


def test_a_cloze_note_without_a_gap_can_be_updated_and_repaired(col, words, settings):
    broken = "She is good at chess."
    note_id = words.add_cloze(broken, audio=broken)

    update_note(col, settings, note_id, {"back": "dobra w"})
    update_note(col, settings, note_id, {"front": broken, "audio": "Good at chess."})
    with pytest.raises(ValidationFailed, match=r"\{\{c1::"):
        update_note(col, settings, note_id, {"front": "Good at chess."})
    assert col.get_note(note_id)["Tekst"] == broken

    update_note(col, settings, note_id, {"front": ONE_GAP})

    note = col.get_note(note_id)
    assert dict(note.items()) == {
        "Tekst": ONE_GAP,
        "Podpowiedz": "dobra w",
        "Audio": "Good at chess.",
        "Nagranie": "",
    }
    (card,) = note.cards()
    assert "[...]" in card.question()


@pytest.mark.parametrize(
    ("card", "fields", "outdated"),
    [
        pytest.param(NOTE, {"audio": "It is your call."}, True, id="audio"),
        pytest.param(NOTE, {"back": "<b>Your call.</b>"}, True, id="back"),
        pytest.param(NOTE, {"front": "Twoja decyzja."}, True, id="front"),
        pytest.param(CLOZE, {"front": "I am {{c1::at}} home."}, True, id="cloze text"),
        pytest.param(
            NOTE,
            {"back": "<b>Your call.</b>", "audio": "It is up to you."},
            False,
            id="back with the audio confirmed",
        ),
        pytest.param(
            NOTE,
            {
                "front": "To zależy od ciebie." + PROMPT,
                "back": "<b>It is up to you.</b><br><br>"
                "<small>instead of: it depends from you</small>",
                "audio": "It is up to you.",
            },
            False,
            id="nothing changes",
        ),
        pytest.param(
            CLOZE,
            {"front": "She is good {{c1::at}} chess."},
            False,
            id="same cloze text",
        ),
    ],
)
def test_update_note_says_when_the_audio_is_outdated(
    col, words, settings, card, fields, outdated
):
    note_id = only_added(col, settings, card)

    result = update_note(col, settings, note_id, fields)

    assert result["audio_outdated"] is outdated


def test_suspend_and_unsuspend_count_the_cards_they_change(col, words, settings):
    suspended = words.add("one", state="suspended")
    active = words.add("two")
    two_gaps = words.add_cloze("{{c1::I}} am {{c2::here}}.", state="new")
    ids = [suspended, active, two_gaps]

    def queues() -> list[bool]:
        return [c.queue == -1 for i in ids for c in col.get_note(i).cards()]

    assert suspend(col, ids) == {"notes": 3, "cards_changed": 3}
    assert queues() == [True, True, True, True]
    assert suspend(col, ids) == {"notes": 3, "cards_changed": 0}
    assert unsuspend(col, ids) == {"notes": 3, "cards_changed": 4}
    assert queues() == [False, False, False, False]
    assert unsuspend(col, ids) == {"notes": 3, "cards_changed": 0}


def test_tag_changes_count_the_notes_they_change(col, words, settings):
    plain = words.add("one")
    active = words.add("two", tags=("zwrot", "aktywne"))
    ids = [plain, active]

    assert add_tags(col, ids, ["aktywne"]) == {"notes_changed": 1}
    assert add_tags(col, ids, ["aktywne"]) == {"notes_changed": 0}
    assert sorted(col.get_note(plain).tags) == ["aktywne", "zwrot"]
    assert remove_tags(col, ids, ["aktywne"]) == {"notes_changed": 2}
    assert remove_tags(col, ids, ["aktywne"]) == {"notes_changed": 0}
    assert col.get_note(active).tags == ["zwrot"]
    assert col.note_count() == 2


@pytest.mark.parametrize(
    "operation",
    [
        pytest.param(lambda col, ids: suspend(col, ids), id="suspend"),
        pytest.param(lambda col, ids: add_tags(col, ids, ["new"]), id="add_tags"),
        pytest.param(
            lambda col, ids: remove_tags(col, ids, ["zwrot"]), id="remove_tags"
        ),
    ],
)
def test_an_unknown_note_id_changes_nothing(col, words, operation):
    note_id = words.add("one")

    with pytest.raises(NotFound, match="12345"):
        operation(col, [note_id, 12345])

    note = col.get_note(note_id)
    assert note.tags == ["zwrot"]
    assert note.cards()[0].queue != -1


def test_unsuspend_and_update_note_refuse_unknown_ids(col, words, settings):
    note_id = words.add("one", state="suspended")

    with pytest.raises(NotFound, match="12345"):
        unsuspend(col, [note_id, 12345])
    with pytest.raises(NotFound, match="12345"):
        update_note(col, settings, 12345, {"back": "<b>x</b>"})
    with pytest.raises(ValidationFailed):
        suspend(col, [])
    with pytest.raises(ValidationFailed):
        add_tags(col, [note_id], ["two words"])

    assert col.get_note(note_id).cards()[0].queue == -1
