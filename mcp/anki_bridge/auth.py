"""GitHub OAuth with an allowlist of numeric GitHub user ids.

FastMCP's GitHubProvider accepts any GitHub account. The allowlist is checked
on every request against the token's `sub` claim (the numeric user id), so any
other account gets 401. Logins are not used: a renamed login can be registered
again by someone else.

Client registrations at /register expire after CLIENT_REGISTRATION_TTL_SECONDS
without use. GitHubProvider does not expose that setting, so it is set on the
OAuthProxy's private attribute; the guard in __init__ fails loudly if FastMCP
stops having it.
"""

from __future__ import annotations

import logging

from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.github import GitHubProvider

from .config import Settings

logger = logging.getLogger(__name__)

CLIENT_REGISTRATION_TTL_SECONDS = 30 * 24 * 3600


class AllowlistGitHubProvider(GitHubProvider):
    def __init__(self, *, allowed_ids: tuple[str, ...], **kwargs) -> None:
        if not allowed_ids:
            raise ValueError("the allowlist of GitHub user ids is empty")
        super().__init__(**kwargs)
        if not hasattr(self, "_client_registration_ttl_seconds"):
            raise RuntimeError(
                "this FastMCP has no client_registration_ttl_seconds attribute; "
                "auth.py must be updated for it"
            )
        self._client_registration_ttl_seconds = CLIENT_REGISTRATION_TTL_SECONDS
        self._allowed_ids = frozenset(allowed_ids)

    async def load_access_token(self, token: str) -> AccessToken | None:
        access = await super().load_access_token(token)
        if access is None:
            return None
        user_id = (access.claims or {}).get("sub")
        if not isinstance(user_id, str) or user_id not in self._allowed_ids:
            logger.warning("rejected a GitHub account that is not on the allowlist")
            return None
        return access


def build_auth(settings: Settings, **overrides) -> AllowlistGitHubProvider:
    return AllowlistGitHubProvider(
        allowed_ids=settings.allowed_github_ids,
        client_id=settings.github_client_id,
        client_secret=settings.github_client_secret,
        base_url=settings.base_url,
        # Only the public profile (id and login) is needed; the default "user"
        # scope can also write to the profile.
        required_scopes=["read:user"],
        allowed_client_redirect_uris=list(settings.allowed_redirect_uris),
        # Spares GitHub's API two calls on every request.
        cache_ttl_seconds=300,
        **overrides,
    )
