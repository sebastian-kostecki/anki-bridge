"""GitHub OAuth with an allowlist of logins.

FastMCP's GitHubProvider accepts any GitHub account. The allowlist is checked
on every request, so any other login gets 401.
"""

from __future__ import annotations

import logging

from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.github import GitHubProvider

from .config import Settings

logger = logging.getLogger(__name__)


class AllowlistGitHubProvider(GitHubProvider):
    def __init__(self, *, allowed_logins: tuple[str, ...], **kwargs) -> None:
        if not allowed_logins:
            raise ValueError("the allowlist of GitHub logins is empty")
        super().__init__(**kwargs)
        # GitHub logins are case-insensitive.
        self._allowed_logins = frozenset(login.casefold() for login in allowed_logins)

    async def load_access_token(self, token: str) -> AccessToken | None:
        access = await super().load_access_token(token)
        if access is None:
            return None
        login = (access.claims or {}).get("login")
        if not isinstance(login, str) or login.casefold() not in self._allowed_logins:
            logger.warning("rejected a GitHub login that is not on the allowlist")
            return None
        return access


def build_auth(settings: Settings, **overrides) -> AllowlistGitHubProvider:
    return AllowlistGitHubProvider(
        allowed_logins=settings.allowed_github_logins,
        client_id=settings.github_client_id,
        client_secret=settings.github_client_secret,
        base_url=settings.base_url,
        # Only the login name is needed; the default "user" scope can also
        # write to the profile.
        required_scopes=["read:user"],
        allowed_client_redirect_uris=list(settings.allowed_redirect_uris),
        # Spares GitHub's API two calls on every request.
        cache_ttl_seconds=300,
        **overrides,
    )
