"""The MCP adapter and authentication. GitHub itself is never contacted."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

# anki.collection must be imported before other anki modules.
from anki.collection import Collection
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.github import GitHubProvider
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from anki_bridge import server as server_module
from anki_bridge.auth import AllowlistGitHubProvider, build_auth
from anki_bridge.collection import WorkingCopy
from anki_bridge.config import Settings
from anki_bridge.server import create_server

from conftest import SYNC_PASSWORD, SYNC_USER, Deck
from test_audio import FakeTTS
from test_collection_sync import Desktop

BASE_URL = "http://localhost:8000"
ALLOWED_ID = "4242"
HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
TOOLS = {
    "search_notes",
    "get_notes",
    "daily_phrases",
    "week_stats",
    "today_status",
    "find_similar",
    "sync_now",
    "add_cards",
    "update_note",
    "suspend",
    "unsuspend",
    "add_tags",
    "remove_tags",
    "record_audio",
}
WRITE_TOOLS = {
    "add_cards",
    "update_note",
    "suspend",
    "unsuspend",
    "add_tags",
    "remove_tags",
    "record_audio",
}
# The tools that also call the text-to-speech service.
ONLINE_TOOLS = {"add_cards", "record_audio"}
# The tools that replace what was in a field.
OVERWRITING_TOOLS = {"update_note", "record_audio"}


def make_server(
    tmp_path, url: str, password: str = SYNC_PASSWORD, **options
) -> FastMCP:
    settings = Settings(
        base_url=BASE_URL,
        github_client_id="synthetic-client-id",
        github_client_secret="synthetic-client-secret",
        allowed_github_ids=(ALLOWED_ID,),
    )
    working = WorkingCopy(tmp_path / "copy", url, SYNC_USER, password)
    auth = build_auth(settings, client_storage=MemoryStore())
    return create_server(settings, working, auth, **options)


def http(server: FastMCP) -> TestClient:
    app = server.http_app(path="/mcp", stateless_http=True, json_response=True)
    return TestClient(app, base_url=BASE_URL)


@pytest.fixture
def github_says(monkeypatch):
    """Pretend that the parent provider accepted a token with these claims."""

    def set_claims(claims: dict) -> None:
        async def load_access_token(self, token):
            return AccessToken(
                token=token,
                client_id="1",
                scopes=["read:user"],
                claims=claims,
            )

        monkeypatch.setattr(GitHubProvider, "load_access_token", load_access_token)

    return set_claims


@pytest.mark.parametrize(
    "authorization", [None, "Bearer not-a-token", "Basic dXNlcjpwdw=="]
)
def test_requests_without_a_valid_token_get_401(tmp_path, authorization):
    headers = HEADERS | ({"Authorization": authorization} if authorization else {})
    with http(make_server(tmp_path, "http://127.0.0.1:1/")) as client:
        response = client.post("/mcp", json=LIST_TOOLS, headers=headers)

    assert response.status_code == 401
    assert "resource_metadata" in response.headers["www-authenticate"]


@pytest.mark.parametrize(
    ("claims", "status"),
    [
        ({"sub": ALLOWED_ID, "login": "whoever"}, 200),
        ({"sub": "5555", "login": "whoever"}, 401),
        # A renamed-and-reregistered login must not get in on its old id's name.
        ({"sub": "5555", "login": "allowed-user"}, 401),
        ({"login": "allowed-user"}, 401),
        ({"sub": "", "login": "allowed-user"}, 401),
        ({"sub": int(ALLOWED_ID), "login": "allowed-user"}, 401),
        ({}, 401),
    ],
)
def test_only_allowlisted_github_ids_get_in(tmp_path, github_says, claims, status):
    github_says(claims)
    headers = HEADERS | {"Authorization": "Bearer anything"}
    with http(make_server(tmp_path, "http://127.0.0.1:1/")) as client:
        response = client.post("/mcp", json=LIST_TOOLS, headers=headers)

    assert response.status_code == status


def test_an_empty_allowlist_is_refused():
    with pytest.raises(ValueError):
        build_auth(Settings(base_url=BASE_URL, github_client_id="x"))


def test_client_registrations_expire_after_30_days(tmp_path):
    auth = build_auth(
        Settings(
            base_url=BASE_URL,
            github_client_id="x",
            allowed_github_ids=(ALLOWED_ID,),
        ),
        client_storage=MemoryStore(),
    )

    assert auth._client_registration_ttl_seconds == 30 * 24 * 3600


def test_a_fastmcp_without_the_registration_ttl_attribute_is_refused(monkeypatch):
    def init_without_ttl(self, **kwargs):
        pass

    monkeypatch.setattr(GitHubProvider, "__init__", init_without_ttl)

    with pytest.raises(RuntimeError, match="client_registration_ttl_seconds"):
        AllowlistGitHubProvider(
            allowed_ids=(ALLOWED_ID,), client_id="x", client_secret="y", base_url=BASE_URL
        )


@pytest.mark.parametrize(
    ("redirect_uri", "status"),
    [
        ("https://claude.ai/api/mcp/auth_callback", 201),
        ("http://localhost:3118/callback", 201),
        ("http://localhost/callback", 201),
        ("http://127.0.0.1:6274/oauth/callback", 201),
        ("https://evil.example/callback", 400),
        ("https://claude.ai.evil.example/api/mcp/auth_callback", 400),
    ],
)
def test_client_redirect_uris_are_restricted(tmp_path, redirect_uri, status):
    with http(make_server(tmp_path, "http://127.0.0.1:1/")) as client:
        response = client.post(
            "/register", json={"redirect_uris": [redirect_uri], "client_name": "t"}
        )

    assert response.status_code == status


def test_health_needs_no_token_and_follows_the_sync_server(tmp_path, sync_server):
    with http(make_server(tmp_path, sync_server)) as client:
        assert client.get("/health").status_code == 200
    with http(make_server(tmp_path, "http://127.0.0.1:1/")) as client:
        assert client.get("/health").status_code == 503


def call(server: FastMCP, tool: str, arguments: dict):
    async def run():
        async with Client(server) as client:
            return (await client.call_tool(tool, arguments)).structured_content

    return asyncio.run(run())


def list_tools(server: FastMCP):
    async def run():
        async with Client(server) as client:
            return await client.list_tools()

    return asyncio.run(run())


def test_exactly_the_read_and_write_tools_are_exposed(tmp_path):
    tools = {t.name: t for t in list_tools(make_server(tmp_path, "http://x.invalid/"))}

    assert set(tools) == TOOLS
    assert not [n for n in tools if "delete" in n or "remove_note" in n]
    assert set(tools["week_stats"].input_schema["properties"]) == {"from", "to"}
    today_input = tools["today_status"].input_schema["properties"]
    assert set(today_input) == {"days"}
    assert today_input["days"]["default"] == 7
    assert tools["today_status"].annotations.read_only_hint is True
    assert set(tools["update_note"].input_schema["properties"]) == {"id", "fields"}
    for name in TOOLS - WRITE_TOOLS - {"sync_now"}:
        assert tools[name].annotations.read_only_hint is True, name
    for name in WRITE_TOOLS:
        annotations = tools[name].annotations
        assert annotations.read_only_hint is False, name
        assert annotations.destructive_hint is (name in OVERWRITING_TOOLS), name
        assert annotations.open_world_hint is (name in ONLINE_TOOLS), name
    add_cards_input = tools["add_cards"].input_schema["properties"]
    assert add_cards_input["record_audio"]["default"] is True


def test_tools_sync_first(tmp_path, sync_server):
    server = make_server(tmp_path, sync_server)

    assert call(server, "sync_now", {})["status"] == "ok"
    assert call(server, "search_notes", {"query": ""}) == {"total": 0, "notes": []}


@pytest.mark.parametrize(
    ("tool", "arguments", "code"),
    [
        ("get_notes", {"ids": [1]}, "not_found"),
        ("search_notes", {"query": "", "limit": 500}, "validation_error"),
        ("week_stats", {"from": "2026-01-01", "to": "2026-01-07"}, "not_found"),
        ("today_status", {}, "not_found"),
        ("today_status", {"days": 31}, "validation_error"),
        (
            "add_cards",
            {
                "deck": "Angielski",
                "cards": [{"native": "dom", "en": "house", "note": "n", "tags": ["t"]}],
                "record_audio": False,
            },
            "not_found",
        ),
        ("update_note", {"id": 1, "fields": {"back": "x"}}, "not_found"),
        ("suspend", {"note_ids": []}, "validation_error"),
        ("unsuspend", {"note_ids": [1]}, "not_found"),
        ("add_tags", {"note_ids": [1], "tags": ["two words"]}, "validation_error"),
        ("remove_tags", {"note_ids": [1], "tags": ["a"]}, "not_found"),
        ("record_audio", {}, "validation_error"),
        ("record_audio", {"note_ids": [1], "query": ""}, "validation_error"),
        ("record_audio", {"dry_run": True}, "not_found"),
    ],
)
def test_errors_start_with_their_code(tmp_path, sync_server, tool, arguments, code):
    with pytest.raises(ToolError, match=f"^{code}: "):
        call(make_server(tmp_path, sync_server), tool, arguments)


def test_sync_failure_is_reported(tmp_path):
    with pytest.raises(ToolError, match="^sync_failed: "):
        call(make_server(tmp_path, "http://127.0.0.1:1/"), "sync_now", {})


# Audio through MCP, with a fake text-to-speech client.

WORDS = "Angielski::Słowa"
NEW_CARD = {
    "deck": WORDS,
    "cards": [
        {
            "native": "To zależy od ciebie.",
            "en": "It is up to you.",
            "note": "a remark",
            "tags": ["zwrot"],
        }
    ],
}


@pytest.fixture
def library(tmp_path, sync_server):
    """A synced collection with both note types and one note without audio."""
    desktop = Desktop(tmp_path / "desktop", sync_server)
    deck = Deck(desktop.col)
    note_id = deck.add("make sure")
    note = desktop.col.get_note(note_id)
    note["Audio"] = "Make sure."
    desktop.col.update_note(note)
    desktop.col.decks.id(WORDS)
    desktop.sync()
    yield desktop, note_id
    desktop.col.close()


def recordings(server: FastMCP, ids: list[int]) -> list[str]:
    notes = call(server, "get_notes", {"ids": ids})["result"]
    return [note["fields"]["Nagranie"] for note in notes]


@pytest.mark.parametrize(
    ("initialised", "media"),
    [(True, "synced"), (False, "skipped_not_initialised")],
)
def test_add_cards_records_audio_by_default(
    tmp_path, sync_server, library, initialised, media
):
    desktop, _ = library
    if initialised:
        WorkingCopy(
            tmp_path / "copy", sync_server, SYNC_USER, SYNC_PASSWORD
        ).first_media_sync()
    tts = FakeTTS()
    server = make_server(tmp_path, sync_server, tts=tts)

    result = call(server, "add_cards", NEW_CARD)

    (added,) = result["added"]
    assert result["audio"] == {"recorded": [added], "failed": [], "remaining": 0}
    assert result["media"] == media
    assert tts.texts == ["It is up to you."]
    (sound,) = recordings(server, [added])
    name = sound.removeprefix("[sound:").removesuffix("]")
    desktop.sync()
    assert desktop.col.get_note(added)["Nagranie"] == sound
    on_desktop = Path(desktop.col.media.dir()) / name
    assert on_desktop.is_file() is initialised


def test_add_cards_with_record_audio_false_records_nothing(
    tmp_path, sync_server, library
):
    tts = FakeTTS()
    server = make_server(tmp_path, sync_server, tts=tts)

    result = call(server, "add_cards", NEW_CARD | {"record_audio": False})

    assert set(result) == {"added", "skipped"}
    assert recordings(server, result["added"]) == [""]
    assert tts.texts == []


@pytest.mark.parametrize(
    ("tool", "arguments"), [("add_cards", NEW_CARD), ("record_audio", {})]
)
def test_audio_without_a_key_changes_nothing(
    tmp_path, sync_server, library, tool, arguments
):
    _, note_id = library
    server = make_server(tmp_path, sync_server)

    with pytest.raises(ToolError, match="^validation_error: audio is not configured"):
        call(server, tool, arguments)

    assert call(server, "search_notes", {"query": ""})["total"] == 1
    assert recordings(server, [note_id]) == [""]


def test_record_audio_reports_the_media_outcome(tmp_path, sync_server, library):
    _, note_id = library
    server = make_server(tmp_path, sync_server, tts=FakeTTS())

    assert call(server, "record_audio", {}) == {
        "recorded": [note_id],
        "skipped": [],
        "failed": [],
        "remaining": 0,
        "media": "skipped_not_initialised",
    }


def test_record_audio_dry_run_needs_no_key_and_syncs_no_media(
    tmp_path, sync_server, library
):
    _, note_id = library
    server = make_server(tmp_path, sync_server)

    assert call(server, "record_audio", {"dry_run": True}) == {
        "recorded": [],
        "skipped": [],
        "failed": [],
        "remaining": 1,
        "characters": len("Make sure."),
    }
    assert recordings(server, [note_id]) == [""]


def test_the_client_comes_from_the_settings(
    tmp_path, sync_server, library, monkeypatch
):
    tts = FakeTTS()
    monkeypatch.setattr(server_module, "from_settings", lambda settings: tts)

    call(make_server(tmp_path, sync_server), "record_audio", {})

    assert tts.texts == ["Make sure."]


# What other devices do while a recording call waits for the audio.


class MeanwhileTTS(FakeTTS):
    """Does something else once, while the first text is being synthesized."""

    def __init__(self, meanwhile) -> None:
        super().__init__()
        self._meanwhile = meanwhile

    def synthesize(self, text: str) -> bytes:
        if not self.texts:
            self._meanwhile()
        return super().synthesize(text)


def edit_on(desktop: Desktop, note_id: int, field: str, value: str) -> None:
    """Change a field and add a tag on the other device, and sync it."""
    note = desktop.col.get_note(note_id)
    note[field] = value
    note.tags.append("edited")
    desktop.col.update_note(note)
    desktop.sync()


def initialise_media(tmp_path, url: str) -> None:
    WorkingCopy(tmp_path / "copy", url, SYNC_USER, SYNC_PASSWORD).first_media_sync()


def test_an_edit_synced_while_recording_survives(tmp_path, sync_server, library):
    desktop, note_id = library
    initialise_media(tmp_path, sync_server)
    tts = MeanwhileTTS(lambda: edit_on(desktop, note_id, "Back", "<b>fixed</b>"))
    server = make_server(tmp_path, sync_server, tts=tts)

    result = call(server, "record_audio", {})

    assert result["recorded"] == [note_id]
    assert result["failed"] == []
    assert result["media"] == "synced"
    desktop.sync()
    note = desktop.col.get_note(note_id)
    assert note["Back"] == "<b>fixed</b>"
    assert "edited" in note.tags
    name = note["Nagranie"].removeprefix("[sound:").removesuffix("]")
    assert (Path(desktop.col.media.dir()) / name).is_file()


def test_an_audio_text_changed_while_recording_is_not_overwritten(
    tmp_path, sync_server, library
):
    desktop, note_id = library
    tts = MeanwhileTTS(lambda: edit_on(desktop, note_id, "Audio", "Be sure."))
    server = make_server(tmp_path, sync_server, tts=tts)

    result = call(server, "record_audio", {})

    assert result["recorded"] == []
    (failure,) = result["failed"]
    assert failure["id"] == note_id
    assert "audio text changed" in failure["reason"]
    desktop.sync()
    note = desktop.col.get_note(note_id)
    assert (note["Audio"], note["Nagranie"]) == ("Be sure.", "")
    assert "edited" in note.tags

    # A later run records the new text.
    assert call(server, "record_audio", {})["recorded"] == [note_id]
    assert tts.texts == ["Make sure.", "Be sure."]


def test_a_note_deleted_while_recording_is_reported(tmp_path, sync_server, library):
    desktop, note_id = library

    def delete() -> None:
        desktop.col.remove_notes([note_id])
        desktop.sync()

    server = make_server(tmp_path, sync_server, tts=MeanwhileTTS(delete))

    result = call(server, "record_audio", {})

    assert result["recorded"] == []
    (failure,) = result["failed"]
    assert failure["id"] == note_id
    assert "deleted" in failure["reason"]
    assert call(server, "search_notes", {"query": ""})["total"] == 0
    desktop.sync()
    assert desktop.col.note_count() == 0


def test_a_schema_change_synced_while_recording_is_downloaded(
    tmp_path, sync_server, library
):
    desktop, note_id = library
    initialise_media(tmp_path, sync_server)

    def change() -> None:
        desktop.change_schema()
        edit_on(desktop, note_id, "Back", "<b>fixed</b>")

    server = make_server(tmp_path, sync_server, tts=MeanwhileTTS(change))

    result = call(server, "record_audio", {})

    assert result["recorded"] == [note_id]
    assert result["media"] == "synced"
    desktop.sync()
    note = desktop.col.get_note(note_id)
    assert note["Back"] == "<b>fixed</b>"
    name = note["Nagranie"].removeprefix("[sound:").removesuffix("]")
    assert (Path(desktop.col.media.dir()) / name).is_file()


def test_add_cards_keeps_an_edit_synced_while_recording(
    tmp_path, sync_server, library
):
    desktop, note_id = library
    tts = MeanwhileTTS(lambda: edit_on(desktop, note_id, "Back", "<b>fixed</b>"))
    server = make_server(tmp_path, sync_server, tts=tts)

    result = call(server, "add_cards", NEW_CARD)

    (added,) = result["added"]
    assert result["audio"] == {"recorded": [added], "failed": [], "remaining": 0}
    desktop.sync()
    assert desktop.col.get_note(note_id)["Back"] == "<b>fixed</b>"
    assert desktop.col.get_note(added)["Nagranie"].startswith("[sound:el_")


def test_no_note_changes_when_the_sync_before_attaching_fails(
    tmp_path, stoppable_sync_server, library
):
    _, note_id = library
    server = make_server(
        tmp_path,
        stoppable_sync_server.url,
        tts=MeanwhileTTS(stoppable_sync_server.stop),
    )

    with pytest.raises(ToolError, match="^sync_failed: ") as error:
        call(server, "record_audio", {})

    # Nothing in the collection changed, so the call may be repeated.
    assert "saved" not in str(error.value)
    assert "do not repeat" not in str(error.value)
    col = Collection(str(tmp_path / "copy" / "collection.anki2"))
    try:
        assert col.get_note(note_id)["Nagranie"] == ""
        # The audio is kept: a repeat does not pay for it again.
        assert len(list(Path(col.media.dir()).glob("el_*.mp3"))) == 1
    finally:
        col.close()


SAVED = "^sync_failed: .*the change is saved .* do not repeat the operation"


def test_added_cards_are_reported_saved_when_the_sync_before_attaching_fails(
    tmp_path, stoppable_sync_server, library
):
    server = make_server(
        tmp_path,
        stoppable_sync_server.url,
        tts=MeanwhileTTS(stoppable_sync_server.stop),
    )

    with pytest.raises(ToolError, match=SAVED):
        call(server, "add_cards", NEW_CARD)

    col = Collection(str(tmp_path / "copy" / "collection.anki2"))
    try:
        assert col.note_count() == 2
    finally:
        col.close()


def test_a_recording_is_reported_saved_when_the_sync_back_fails(
    tmp_path, stoppable_sync_server, library, monkeypatch
):
    _, note_id = library
    resync = WorkingCopy.resync

    def resync_then_stop(self, col):
        resync(self, col)
        stoppable_sync_server.stop()

    monkeypatch.setattr(WorkingCopy, "resync", resync_then_stop)
    server = make_server(tmp_path, stoppable_sync_server.url, tts=FakeTTS())

    with pytest.raises(ToolError, match=SAVED):
        call(server, "record_audio", {})

    col = Collection(str(tmp_path / "copy" / "collection.anki2"))
    try:
        assert col.get_note(note_id)["Nagranie"].startswith("[sound:el_")
    finally:
        col.close()
