from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_output_dir() -> str:
    if Path("/app").exists() and os.access("/app", os.W_OK):
        return "/app/output"
    return str(Path(__file__).resolve().parent.parent / "output")


DEFAULT_FIRECRAWL_BASE_URL = "https://api.firecrawl.dev/v2"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    dry_run: bool = True
    database_url: str = "postgresql://datazo:datazo_change_me@localhost:5432/datazo_ops"
    test_database_url: str = ""
    output_dir: str = _default_output_dir()

    cache_ttl_days: int = 30
    signals_cache_ttl_days: int = 7

    # Optional HTTP Basic Auth (strongly recommended on VPS)
    basic_auth_user: str = ""
    basic_auth_password: str = ""

    openrouter_api_key: str = ""
    openrouter_model: str = "google/gemini-2.5-flash"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_disable_reasoning: bool = True

    firecrawl_api_key: str = ""
    firecrawl_base_url: str = DEFAULT_FIRECRAWL_BASE_URL
    firecrawl_mode: str = "fallback"
    firecrawl_concurrency: int = 4
    firecrawl_timeout_seconds: float = 25.0

    reoon_api_key: str = ""
    reoon_mode: str = "power"
    bounceban_api_key: str = ""

    # Optional Active Ads enrichment (free tier works without these)
    searchapi_api_key: str = ""
    meta_ad_library_token: str = ""

    google_service_account_file: str = "/app/credentials/google-sa.json"

    @property
    def output_path(self) -> Path:
        p = Path(self.output_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def sa_file_path(self) -> Path:
        return Path(self.google_service_account_file)

    @property
    def basic_auth_enabled(self) -> bool:
        return bool(self.basic_auth_user.strip() and self.basic_auth_password.strip())

    @property
    def firecrawl_normalized_mode(self) -> str:
        mode = self.firecrawl_mode.strip().lower()
        return mode if mode in ("off", "fallback", "always") else "fallback"

    @property
    def firecrawl_is_self_hosted(self) -> bool:
        base = self.firecrawl_base_url.strip().rstrip("/")
        return bool(base) and base != DEFAULT_FIRECRAWL_BASE_URL.rstrip("/")

    @property
    def firecrawl_configured(self) -> bool:
        return bool(self.firecrawl_api_key.strip()) or self.firecrawl_is_self_hosted

    @property
    def firecrawl_enabled(self) -> bool:
        return self.firecrawl_configured and self.firecrawl_normalized_mode != "off"


settings = Settings()


def get_google_sa_email(sa_path: Path | None = None) -> str:
    target = sa_path or settings.sa_file_path
    if not target.is_file():
        return ""
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return str(data.get("client_email", "")).strip()
    except (OSError, json.JSONDecodeError):
        return ""


def get_integrations_status() -> dict[str, Any]:
    sa_path = settings.sa_file_path
    sa_exists = sa_path.is_file()
    sa_email = get_google_sa_email(sa_path) if sa_exists else ""
    return {
        "database": {
            "engine": "postgresql",
            "configured": bool(settings.database_url.strip()),
        },
        "basic_auth": {
            "enabled": settings.basic_auth_enabled,
        },
        "openrouter": {
            "configured": bool(settings.openrouter_api_key.strip()),
            "model": settings.openrouter_model,
            "base_url": settings.openrouter_base_url,
            "disable_reasoning": bool(settings.openrouter_disable_reasoning),
        },
        "firecrawl": {
            "configured": settings.firecrawl_configured,
            "enabled": settings.firecrawl_enabled,
            "mode": settings.firecrawl_normalized_mode,
            "self_hosted": settings.firecrawl_is_self_hosted,
            "base_url": settings.firecrawl_base_url.strip(),
        },
        "reoon": {
            "configured": bool(settings.reoon_api_key.strip()),
            "mode": settings.reoon_mode,
        },
        "bounceban": {
            "configured": bool(settings.bounceban_api_key.strip()),
        },
        "searchapi": {
            "configured": bool(settings.searchapi_api_key.strip()),
        },
        "meta_ad_library": {
            "configured": bool(settings.meta_ad_library_token.strip()),
        },
        "google_sheets": {
            "configured": sa_exists and bool(sa_email),
            "service_account_file": str(sa_path),
            "client_email": sa_email,
        },
    }
