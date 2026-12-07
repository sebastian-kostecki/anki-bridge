import pytest

from anki_bridge.config import load_settings, missing_server_settings


def test_defaults_and_empty_variables(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    settings = load_settings({"PARENT_DECK": "", "SYNC_URL": ""})

    assert settings.parent_deck == "Angielski"
    assert settings.sync_url == "http://anki-sync:8080/"
    assert "zwrot" in settings.phrase_tags


def test_environment_wins_over_yaml(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("parent_deck: Spanish\nphrase_tags: [one, two]\n")

    settings = load_settings(
        {"CONFIG_FILE": str(path), "PARENT_DECK": "French", "SYNC_URL": "http://x:1"}
    )

    assert settings.parent_deck == "French"
    assert settings.phrase_tags == ("one", "two")
    assert settings.sync_url == "http://x:1/"


def test_yaml_cannot_hold_secrets(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("sync_password: nope\n")

    with pytest.raises(ValueError, match="unknown settings"):
        load_settings({"CONFIG_FILE": str(path)})


def test_secrets_are_not_in_the_repr():
    settings = load_settings(
        {"ANKI_SYNC_PASSWORD": "s3cret-one", "GITHUB_CLIENT_SECRET": "s3cret-two"}
    )

    assert "s3cret" not in repr(settings)


def test_missing_server_settings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    assert missing_server_settings(load_settings({"ALLOWED_GITHUB_LOGINS": " , "})) == [
        "ANKI_SYNC_USER",
        "ANKI_SYNC_PASSWORD",
        "MCP_BASE_URL",
        "GITHUB_CLIENT_ID",
        "GITHUB_CLIENT_SECRET",
        "ALLOWED_GITHUB_LOGINS",
        "TZ",
    ]


def test_phase_2_model_keys_have_defaults(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    settings = load_settings({})

    assert settings.cloze_note_type == "Luka + Audio"
    assert settings.cloze_field_text == "Tekst"
    assert settings.cloze_field_hint == "Podpowiedz"
    assert settings.active_tag == "aktywne"
    assert (settings.hard_lapses, settings.mature_ivl, settings.passive_n) == (3, 21, 4)
    assert (settings.fresh_n, settings.failed_n, settings.fresh_min_ivl) == (2, 2, 7)


def test_phase_2_model_keys_come_from_yaml_and_environment(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("cloze_note_type: Gap\nhard_lapses: 5\nmature_ivl: 30\n")

    settings = load_settings(
        {
            "CONFIG_FILE": str(path),
            "CLOZE_FIELD_TEXT": "Text",
            "CLOZE_FIELD_HINT": "Hint",
            "ACTIVE_TAG": "used",
            "MATURE_IVL": "14",
            "PASSIVE_N": "0",
        }
    )

    assert settings.cloze_note_type == "Gap"
    assert (settings.cloze_field_text, settings.cloze_field_hint) == ("Text", "Hint")
    assert settings.active_tag == "used"
    assert (settings.hard_lapses, settings.mature_ivl, settings.passive_n) == (5, 14, 0)


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("HARD_LAPSES", "0"),
        ("MATURE_IVL", "0"),
        ("PASSIVE_N", "-1"),
        ("FRESH_N", "-1"),
        ("FAILED_N", "-1"),
        ("FRESH_MIN_IVL", "-1"),
    ],
)
def test_numbers_out_of_range_stop_the_start(monkeypatch, tmp_path, variable, value):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ValueError, match=variable):
        load_settings({variable: value})


def test_places_per_group_come_from_yaml_and_environment(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("fresh_n: 3\nfailed_n: 1\n")

    settings = load_settings(
        {"CONFIG_FILE": str(path), "FAILED_N": "0", "FRESH_MIN_IVL": "0"}
    )

    assert (settings.fresh_n, settings.failed_n, settings.fresh_min_ivl) == (3, 0, 0)


@pytest.mark.parametrize(
    "env",
    [{"FRESH_MIN_IVL": "21"}, {"MATURE_IVL": "7"}],
)
def test_fresh_min_ivl_must_be_below_mature_ivl(monkeypatch, tmp_path, env):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ValueError, match="FRESH_MIN_IVL"):
        load_settings(env)
