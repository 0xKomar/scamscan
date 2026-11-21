from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

_TRUE = {"1", "true", "yes", "on"}


class ConfigError(Exception):
    pass


def _get(env: Mapping[str, str], name: str) -> Optional[str]:
    value = env.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def _get_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    value = _get(env, name)
    if value is None:
        return default
    return value.lower() in _TRUE


@dataclass(frozen=True)
class Settings:
    x_api_key: str
    x_api_secret: str
    x_access_token: str
    x_access_token_secret: str
    bot_user_id: str
    expand_users: bool = False
    expand_media: bool = True
    max_mention_pages: int = 5
    storage_backend: str = "sqlite"
    sqlite_path: str = "data/bot.db"
    supabase_url: Optional[str] = None
    supabase_secret_key: Optional[str] = None
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: Optional[str] = None
    email_to: Tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        missing: list[str] = []

        def required(name: str) -> Optional[str]:
            value = _get(env, name)
            if value is None:
                missing.append(name)
            return value

        api_key = required("X_API_KEY")
        api_secret = required("X_API_SECRET")
        access_token = required("X_ACCESS_TOKEN")
        access_token_secret = required("X_ACCESS_TOKEN_SECRET")

        bot_user_id = _get(env, "X_BOT_USER_ID")
        if bot_user_id is None and access_token:
            prefix = access_token.split("-", 1)[0]
            if prefix.isdigit():
                bot_user_id = prefix
        if bot_user_id is None:
            missing.append("X_BOT_USER_ID")

        smtp_user = required("SMTP_USER")
        smtp_password = required("SMTP_PASSWORD")
        email_to_raw = _get(env, "EMAIL_TO")
        email_to = tuple(
            item.strip() for item in email_to_raw.split(",") if item.strip()
        ) if email_to_raw else ()
        if not email_to:
            missing.append("EMAIL_TO")

        backend = (_get(env, "STORAGE_BACKEND") or "sqlite").lower()
        supabase_url = _get(env, "SUPABASE_URL")
        supabase_key = _get(env, "SUPABASE_SECRET_KEY")
        if backend not in ("sqlite", "supabase"):
            raise ConfigError(
                f"STORAGE_BACKEND must be 'sqlite' or 'supabase', got {backend!r}"
            )
        if backend == "supabase":
            if supabase_url is None:
                missing.append("SUPABASE_URL")
            if supabase_key is None:
                missing.append("SUPABASE_SECRET_KEY")

        if missing:
            raise ConfigError(
                "Missing required environment variables: " + ", ".join(missing)
            )

        raw_pages = _get(env, "X_MAX_MENTION_PAGES")
        try:
            max_pages = int(raw_pages) if raw_pages is not None else 5
        except ValueError:
            raise ConfigError(f"X_MAX_MENTION_PAGES must be an integer, got {raw_pages!r}")
        if max_pages < 1:
            raise ConfigError("X_MAX_MENTION_PAGES must be >= 1")

        raw_port = _get(env, "SMTP_PORT")
        try:
            smtp_port = int(raw_port) if raw_port is not None else 465
        except ValueError:
            raise ConfigError(f"SMTP_PORT must be an integer, got {raw_port!r}")

        return cls(
            x_api_key=api_key or "",
            x_api_secret=api_secret or "",
            x_access_token=access_token or "",
            x_access_token_secret=access_token_secret or "",
            bot_user_id=bot_user_id or "",
            expand_users=_get_bool(env, "X_EXPAND_USERS", False),
            expand_media=_get_bool(env, "X_EXPAND_MEDIA", True),
            max_mention_pages=max_pages,
            storage_backend=backend,
            sqlite_path=_get(env, "SQLITE_PATH") or "data/bot.db",
            supabase_url=supabase_url,
            supabase_secret_key=supabase_key,
            smtp_host=_get(env, "SMTP_HOST") or "smtp.gmail.com",
            smtp_port=smtp_port,
            smtp_user=smtp_user or "",
            smtp_password=smtp_password or "",
            email_from=_get(env, "EMAIL_FROM") or smtp_user,
            email_to=email_to,
        )
