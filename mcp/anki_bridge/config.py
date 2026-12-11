"""Settings from environment variables and an optional config.yaml.

The collection model can be set in either place; the environment wins. Server
settings, including all secrets, come from the environment only.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# Keys allowed in config.yaml; the environment variable is the upper-case name.
_MODEL_KEYS = (
    "parent_deck",
    "note_type",
    "field_front",
    "field_back",
    "field_audio_text",
    "field_audio_file",
    "front_prompt",
    "wrong_label",
    "phrase_tags",
    "similarity_threshold",
    "cloze_note_type",
    "cloze_field_text",
    "cloze_field_hint",
    "hard_lapses",
    "mature_ivl",
    "active_tag",
    "passive_n",
    "fresh_n",
    "failed_n",
    "fresh_min_ivl",
    "max_audio_per_call",
)

# Integer settings and the smallest value each accepts.
_MINIMUMS = {
    "hard_lapses": 1,
    "mature_ivl": 1,
    "passive_n": 0,
    "fresh_n": 0,
    "failed_n": 0,
    "fresh_min_ivl": 0,
    "max_audio_per_call": 1,
}

DEFAULT_PHRASE_TAGS = (
    "slowa",
    "slowo",
    "zwrot",
    "zwroty",
    "fraza",
    "lacznik",
    "zamiennik",
    "brakowalo",
    "naturalniej",
    "kolokacja",
)

# claude.ai (web, desktop, mobile) and loopback clients such as Claude Code
# and MCP Inspector.
DEFAULT_REDIRECT_URIS = (
    "https://claude.ai/api/mcp/auth_callback",
    "http://localhost:*",
    "http://127.0.0.1:*",
)


@dataclass(frozen=True)
class Settings:
    # Collection model
    parent_deck: str = "Angielski"
    note_type: str = "Basic + Audio"
    field_front: str = "Front"
    field_back: str = "Back"
    field_audio_text: str = "Audio"
    field_audio_file: str = "Nagranie"
    front_prompt: str = "Powiedz po angielsku"
    wrong_label: str = "Nie:"
    phrase_tags: tuple[str, ...] = DEFAULT_PHRASE_TAGS
    similarity_threshold: float = 85.0
    cloze_note_type: str = "Luka + Audio"
    cloze_field_text: str = "Tekst"
    cloze_field_hint: str = "Podpowiedz"
    hard_lapses: int = 3
    mature_ivl: int = 21
    active_tag: str = "aktywne"
    passive_n: int = 4
    fresh_n: int = 2
    failed_n: int = 2
    fresh_min_ivl: int = 7
    max_audio_per_call: int = 30

    # Server
    sync_url: str = "http://anki-sync:8080/"
    sync_user: str = ""
    sync_password: str = field(default="", repr=False)
    data_dir: str = "/data/collection"
    base_url: str = ""
    github_client_id: str = ""
    github_client_secret: str = field(default="", repr=False)
    allowed_github_ids: tuple[str, ...] = ()
    allowed_redirect_uris: tuple[str, ...] = DEFAULT_REDIRECT_URIS
    time_zone: str = ""
    elevenlabs_api_key: str = field(default="", repr=False)  # empty: no audio
    elevenlabs_voice_id: str = ""
    elevenlabs_model: str = "eleven_v4"
    # Kept as written: it is part of the hash in recording file names.
    elevenlabs_speed: str = "1.0"


def _as_list(value) -> tuple[str, ...]:
    items = value.split(",") if isinstance(value, str) else value
    return tuple(str(item).strip() for item in items if str(item).strip())


_GITHUB_ID = re.compile(r"[0-9]+")


def _read_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping of settings")
    if unknown := sorted(set(data) - set(_MODEL_KEYS)):
        raise ValueError(f"{path}: unknown settings: {', '.join(map(str, unknown))}")
    return {key: value for key, value in data.items() if value is not None}


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    # An empty variable counts as unset: Compose passes "" for missing values.
    env = {key: value for key, value in env.items() if value != ""}

    values: dict = {}
    if "CONFIG_FILE" in env:
        values.update(_read_yaml(Path(env["CONFIG_FILE"])))
    elif Path("config.yaml").is_file():
        values.update(_read_yaml(Path("config.yaml")))

    for key in _MODEL_KEYS:
        if key.upper() in env:
            values[key] = env[key.upper()]

    # Logins can be renamed and registered again by someone else; ids cannot.
    # Failing here beats silently ignoring the old variable.
    if "ALLOWED_GITHUB_LOGINS" in env:
        raise ValueError(
            "ALLOWED_GITHUB_LOGINS was replaced by ALLOWED_GITHUB_IDS: set the "
            "numeric GitHub user ids there instead"
        )

    server_variables = {
        "sync_url": "SYNC_URL",
        "sync_user": "ANKI_SYNC_USER",
        "sync_password": "ANKI_SYNC_PASSWORD",
        "data_dir": "MCP_DATA_DIR",
        "base_url": "MCP_BASE_URL",
        "github_client_id": "GITHUB_CLIENT_ID",
        "github_client_secret": "GITHUB_CLIENT_SECRET",
        "allowed_github_ids": "ALLOWED_GITHUB_IDS",
        "allowed_redirect_uris": "ALLOWED_REDIRECT_URIS",
        "time_zone": "TZ",
        "elevenlabs_api_key": "ELEVENLABS_API_KEY",
        "elevenlabs_voice_id": "ELEVENLABS_VOICE_ID",
        "elevenlabs_model": "ELEVENLABS_MODEL",
        "elevenlabs_speed": "ELEVENLABS_SPEED",
    }
    for key, variable in server_variables.items():
        if variable in env:
            values[key] = env[variable]

    for key in ("phrase_tags", "allowed_github_ids", "allowed_redirect_uris"):
        if key in values:
            values[key] = _as_list(values[key])
    ids = values.get("allowed_github_ids", ())
    if any(not _GITHUB_ID.fullmatch(item) for item in ids):
        raise ValueError("ALLOWED_GITHUB_IDS must hold numeric GitHub user ids only")
    if "similarity_threshold" in values:
        values["similarity_threshold"] = float(values["similarity_threshold"])
    for key, minimum in _MINIMUMS.items():
        if key in values:
            values[key] = int(values[key])
            if values[key] < minimum:
                raise ValueError(f"{key.upper()} must be at least {minimum}")
    if "elevenlabs_speed" in values:
        # Checked only: the value stays the exact string.
        try:
            speed = float(values["elevenlabs_speed"])
        except ValueError:
            speed = math.nan
        if not math.isfinite(speed):
            raise ValueError("ELEVENLABS_SPEED must be a number")
    if "sync_url" in values:
        values["sync_url"] = values["sync_url"].rstrip("/") + "/"

    settings = Settings(**values)
    if settings.fresh_min_ivl >= settings.mature_ivl:
        raise ValueError("FRESH_MIN_IVL must be below MATURE_IVL")
    return settings


def missing_server_settings(settings: Settings) -> list[str]:
    """Names of the variables the server cannot start without."""
    required = {
        "ANKI_SYNC_USER": settings.sync_user,
        "ANKI_SYNC_PASSWORD": settings.sync_password,
        "MCP_BASE_URL": settings.base_url,
        "GITHUB_CLIENT_ID": settings.github_client_id,
        "GITHUB_CLIENT_SECRET": settings.github_client_secret,
        "ALLOWED_GITHUB_IDS": settings.allowed_github_ids,
        "TZ": settings.time_zone,
    }
    return [name for name, value in required.items() if not value]
