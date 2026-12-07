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
