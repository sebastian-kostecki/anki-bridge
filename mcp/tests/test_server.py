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

from anki_bridge.auth import build_auth
from anki_bridge.collection import WorkingCopy
from anki_bridge.config import Settings
from anki_bridge.server import create_server

from conftest import SYNC_PASSWORD, SYNC_USER

BASE_URL = "http://localhost:8000"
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
}


def make_server(tmp_path, url: str, password: str = SYNC_PASSWORD) -> FastMCP:
    settings = Settings(
        base_url=BASE_URL,
        github_client_id="synthetic-client-id",
        github_client_secret="synthetic-client-secret",
        allowed_github_logins=("Allowed-User",),
    )
    working = WorkingCopy(tmp_path / "copy", url, SYNC_USER, password)
    auth = build_auth(settings, client_storage=MemoryStore())
    return create_server(settings, working, auth)


def http(server: FastMCP) -> TestClient:
    app = server.http_app(path="/mcp", stateless_http=True, json_response=True)
    return TestClient(app, base_url=BASE_URL)


@pytest.fixture
def github_says(monkeypatch):
    """Pretend that the parent provider accepted the token for this login."""

    def set_login(login: str | None) -> None:
        async def load_access_token(self, token):
            return AccessToken(
                token=token,
                client_id="1",
                scopes=["read:user"],
                claims={"login": login},
            )

        monkeypatch.setattr(GitHubProvider, "load_access_token", load_access_token)

    return set_login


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
    ("login", "status"),
    [("allowed-user", 200), ("someone-else", 401), (None, 401), ("", 401)],
)
def test_only_allowlisted_logins_get_in(tmp_path, github_says, login, status):
    github_says(login)
    headers = HEADERS | {"Authorization": "Bearer anything"}
    with http(make_server(tmp_path, "http://127.0.0.1:1/")) as client:
        response = client.post("/mcp", json=LIST_TOOLS, headers=headers)

    assert response.status_code == status


def test_an_empty_allowlist_is_refused():
    with pytest.raises(ValueError):
        build_auth(Settings(base_url=BASE_URL, github_client_id="x"))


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


def test_exactly_the_read_tools_are_exposed(tmp_path):
    tools = {t.name: t for t in list_tools(make_server(tmp_path, "http://x.invalid/"))}

    assert set(tools) == TOOLS
    assert set(tools["week_stats"].input_schema["properties"]) == {"from", "to"}
    assert not tools["today_status"].input_schema.get("properties")
    assert tools["today_status"].annotations.read_only_hint is True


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
    ],
)
def test_errors_start_with_their_code(tmp_path, sync_server, tool, arguments, code):
    with pytest.raises(ToolError, match=f"^{code}: "):
        call(make_server(tmp_path, sync_server), tool, arguments)


def test_sync_failure_is_reported(tmp_path):
    with pytest.raises(ToolError, match="^sync_failed: "):
        call(make_server(tmp_path, "http://127.0.0.1:1/"), "sync_now", {})
