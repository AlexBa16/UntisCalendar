"""Configuration, read from environment variables (or a local .env file)."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ConfigError(ValueError):
    """Raised when a setting is missing or invalid."""


def _get(env: Mapping[str, str], name: str, default=None, *, required=False, strip=True):
    value = env.get(name)
    if value is not None and strip:
        value = value.strip()
    if not value:
        if required:
            raise ConfigError(f"Missing required setting {name}")
        return default
    return value


def _int(env: Mapping[str, str], name: str, default: Optional[int]) -> Optional[int]:
    raw = _get(env, name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from None


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = _get(env, name)
    if raw is None:
        return default
    low = raw.lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


def _choice(env: Mapping[str, str], name: str, default: str, choices: tuple[str, ...]) -> str:
    value = (_get(env, name) or default).lower()
    if value not in choices:
        raise ConfigError(f"{name} must be one of {', '.join(choices)}, got {value!r}")
    return value


USER_CREDENTIAL_KEYS = ("client_id", "client_secret", "refresh_token")


def is_user_credentials(info: Mapping) -> bool:
    """True for a personal Google login (``authorized_user``), False for a service account key."""
    return info.get("type") == "authorized_user" or ("refresh_token" in info and "private_key" not in info)


def _parse_json(raw: str, name: str) -> dict:
    if not raw.startswith("{"):
        # Allow the JSON to be stored base64-encoded.
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except Exception:
            raise ConfigError(f"{name} is neither JSON nor base64-encoded JSON") from None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{name} is not valid JSON: {exc}") from None


def _google_credentials(env: Mapping[str, str]) -> dict:
    """Either a saved personal login (python -m untis_gcal_sync.login) or a service account key."""
    info = None
    for name in ("GOOGLE_CREDENTIALS_JSON", "GOOGLE_SERVICE_ACCOUNT_JSON"):
        raw = _get(env, name)
        if raw:
            info = _parse_json(raw, name)
            break
    else:
        for name in ("GOOGLE_CREDENTIALS_FILE", "GOOGLE_SERVICE_ACCOUNT_FILE", "GOOGLE_APPLICATION_CREDENTIALS"):
            path = _get(env, name)
            if path:
                try:
                    raw = Path(path).expanduser().read_text().strip()
                except OSError as exc:
                    raise ConfigError(f"Cannot read Google credentials file {path}: {exc}") from None
                info = _parse_json(raw, name)
                break
    if info is None:
        raise ConfigError(
            "Missing Google credentials: run 'python -m untis_gcal_sync.login' and set GOOGLE_CREDENTIALS_FILE "
            "(path to the saved login) or GOOGLE_CREDENTIALS_JSON (its contents). A service account key works too."
        )
    if not isinstance(info, dict):
        raise ConfigError("Google credentials must be a JSON object")
    if is_user_credentials(info):
        missing = [k for k in USER_CREDENTIAL_KEYS if not info.get(k)]
        if missing:
            raise ConfigError(f"Google login is missing {', '.join(missing)}; run 'python -m untis_gcal_sync.login' again")
    return info


def _split_server(server: str, school: Optional[str]) -> tuple[str, Optional[str]]:
    """Accept either a bare host or a full WebUntis URL copied from the browser."""
    if "://" not in server:
        server = "https://" + server
    parts = urlsplit(server)
    host = parts.hostname or ""
    if not school:
        # Old UI, e.g. https://nessa.webuntis.com/WebUntis/?school=abc#/basic/login
        query = parts.query or (parts.fragment.split("?", 1)[1] if "?" in parts.fragment else "")
        school = (parse_qs(query).get("school") or [None])[0]
    if not school and host.endswith(".webuntis.com"):
        # New UI, e.g. https://myschool.webuntis.com/timetable/my-student: schools with their own
        # subdomain usually use it as their login name. A wrong guess fails at login with a hint.
        school = host.split(".", 1)[0]
    return host + (f":{parts.port}" if parts.port else ""), school


@dataclass(frozen=True)
class Config:
    untis_server: str
    untis_school: str
    untis_username: str
    untis_password: str = field(repr=False)  # keep secrets out of logs and tracebacks
    calendar_id: str
    google_credentials: dict = field(repr=False)
    timezone: str = "Europe/Berlin"
    days_past: int = 7
    days_ahead: int = 28
    merge_lessons: bool = True
    merge_max_gap_minutes: int = 10
    combine_parallel: bool = True
    one_event_per_day: bool = False
    day_event_title: str = "School"
    cancelled_mode: str = "mark"  # "mark" or "delete"
    subject_style: str = "long"  # "long" or "short"
    reminder_minutes: Optional[int] = None
    element_type: Optional[int] = None
    element_id: Optional[int] = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Config":
        server, school = _split_server(
            _get(env, "UNTIS_SERVER", required=True), _get(env, "UNTIS_SCHOOL")
        )
        if not school:
            raise ConfigError("Missing required setting UNTIS_SCHOOL")

        timezone = _get(env, "TIMEZONE", "Europe/Berlin")
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ConfigError(f"Unknown TIMEZONE {timezone!r} (use e.g. Europe/Berlin)") from None

        element_type = _int(env, "UNTIS_ELEMENT_TYPE", None)
        element_id = _int(env, "UNTIS_ELEMENT_ID", None)
        if (element_type is None) != (element_id is None):
            raise ConfigError("Set both UNTIS_ELEMENT_TYPE and UNTIS_ELEMENT_ID, or neither")

        cfg = cls(
            untis_server=server,
            untis_school=school,
            untis_username=_get(env, "UNTIS_USERNAME", required=True),
            untis_password=_get(env, "UNTIS_PASSWORD", required=True, strip=False),
            calendar_id=_get(env, "GOOGLE_CALENDAR_ID", required=True),
            google_credentials=_google_credentials(env),
            timezone=timezone,
            days_past=_int(env, "DAYS_PAST", 7),
            days_ahead=_int(env, "DAYS_AHEAD", 28),
            merge_lessons=_bool(env, "MERGE_LESSONS", True),
            merge_max_gap_minutes=_int(env, "MERGE_MAX_GAP_MINUTES", 10),
            combine_parallel=_bool(env, "COMBINE_PARALLEL_LESSONS", True),
            one_event_per_day=_bool(env, "ONE_EVENT_PER_DAY", False),
            day_event_title=_get(env, "DAY_EVENT_TITLE", "School"),
            cancelled_mode=_choice(env, "CANCELLED_LESSONS", "mark", ("mark", "delete")),
            subject_style=_choice(env, "SUBJECT_STYLE", "long", ("long", "short")),
            reminder_minutes=_int(env, "REMINDER_MINUTES", None),
            element_type=element_type,
            element_id=element_id,
        )
        if cfg.days_past < 0 or cfg.days_ahead < 0:
            raise ConfigError("DAYS_PAST and DAYS_AHEAD must not be negative")
        return cfg


def load_env_file(path: str | os.PathLike, env: dict = os.environ) -> bool:
    """Minimal .env loader (KEY=value per line). Existing variables win."""
    p = Path(path)
    if not p.is_file():
        return False
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        env.setdefault(key, value)
    return True
