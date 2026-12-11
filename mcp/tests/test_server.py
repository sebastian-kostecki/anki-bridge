"""The MCP adapter and authentication. GitHub itself is never contacted."""

from __future__ import annotations

import asyncio

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.github import GitHubProvider
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from anki_bridge.auth import AllowlistGitHubProvider, build_auth
from anki_bridge.collection import WorkingCopy
from anki_bridge.config import Settings
from anki_bridge.server import create_server

from conftest import SYNC_PASSWORD, SYNC_USER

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
}
WRITE_TOOLS = {
    "add_cards",
    "update_note",
    "suspend",
    "unsuspend",
    "add_tags",
    "remove_tags",
}


def make_server(tmp_path, url: str, password: str = SYNC_PASSWORD) -> FastMCP:
    settings = Settings(
        base_url=BASE_URL,
        github_client_id="synthetic-client-id",
        github_client_secret="synthetic-client-secret",
        allowed_github_ids=(ALLOWED_ID,),
    )
    working = WorkingCopy(tmp_path / "copy", url, SYNC_USER, password)
    auth = build_auth(settings, client_storage=MemoryStore())
    return create_server(settings, working, auth)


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
    assert not tools["today_status"].input_schema.get("properties")
    assert tools["today_status"].annotations.read_only_hint is True
    assert set(tools["update_note"].input_schema["properties"]) == {"id", "fields"}
    for name in TOOLS - WRITE_TOOLS - {"sync_now"}:
        assert tools[name].annotations.read_only_hint is True, name
    for name in WRITE_TOOLS:
        annotations = tools[name].annotations
        assert annotations.read_only_hint is False, name
        assert annotations.destructive_hint is (name == "update_note"), name
        assert annotations.open_world_hint is False, name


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
        (
            "add_cards",
            {
                "deck": "Angielski",
                "cards": [{"native": "dom", "en": "house", "note": "n", "tags": ["t"]}],
            },
            "not_found",
        ),
        ("update_note", {"id": 1, "fields": {"back": "x"}}, "not_found"),
        ("suspend", {"note_ids": []}, "validation_error"),
        ("unsuspend", {"note_ids": [1]}, "not_found"),
        ("add_tags", {"note_ids": [1], "tags": ["two words"]}, "validation_error"),
        ("remove_tags", {"note_ids": [1], "tags": ["a"]}, "not_found"),
    ],
)
def test_errors_start_with_their_code(tmp_path, sync_server, tool, arguments, code):
    with pytest.raises(ToolError, match=f"^{code}: "):
        call(make_server(tmp_path, sync_server), tool, arguments)


def test_sync_failure_is_reported(tmp_path):
    with pytest.raises(ToolError, match="^sync_failed: "):
        call(make_server(tmp_path, "http://127.0.0.1:1/"), "sync_now", {})
