from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")


def _optional(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


class ConfigError(RuntimeError):
    """Required server configuration is missing; the message is safe to return."""


@dataclass(frozen=True)
class Settings:
    app_env: str
    auth_mode_setting: str
    app_public_url: str
    allow_bypass_in_production: bool
    agora_app_id: str
    agora_customer_id: str
    agora_customer_secret: str
    agora_studio_api_base: str
    agora_studio_debug: bool
    session_jwt_secret: str
    agora_sso_client_id: str
    agora_sso_client_secret: str
    agora_sso_redirect_uri: str
    agora_sso_base_url: str
    agora_sso_open_api_base: str

    @property
    def production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def auth_mode(self) -> str:
        default = "sso" if self.production else "bypass"
        requested = (self.auth_mode_setting or default).lower()
        if (
            requested == "bypass"
            and self.production
            and not self.allow_bypass_in_production
        ):
            return "sso"
        return "bypass" if requested == "bypass" else "sso"

    def require(self, name: str, value: str) -> str:
        if not value:
            raise ConfigError(f"Missing required environment variable: {name}")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings(
        app_env=_optional("APP_ENV", "development"),
        auth_mode_setting=_optional("AUTH_MODE"),
        app_public_url=_optional(
            "APP_PUBLIC_URL", "http://localhost:3000"
        ).rstrip("/"),
        allow_bypass_in_production=_optional(
            "ALLOW_BYPASS_IN_PRODUCTION"
        ).lower()
        == "true",
        agora_app_id=_optional("AGORA_APP_ID"),
        agora_customer_id=_optional("AGORA_CUSTOMER_ID"),
        agora_customer_secret=_optional("AGORA_CUSTOMER_SECRET"),
        agora_studio_api_base=_optional(
            "AGORA_STUDIO_API_BASE", "https://api.agora.io"
        ).rstrip("/"),
        agora_studio_debug=_optional("AGORA_STUDIO_DEBUG").lower() == "true",
        session_jwt_secret=_optional("SESSION_JWT_SECRET"),
        agora_sso_client_id=_optional("AGORA_SSO_CLIENT_ID"),
        agora_sso_client_secret=_optional("AGORA_SSO_CLIENT_SECRET"),
        agora_sso_redirect_uri=_optional("AGORA_SSO_REDIRECT_URI"),
        agora_sso_base_url=_optional(
            "AGORA_SSO_BASE_URL", "https://sso2.agora.io"
        ).rstrip("/"),
        agora_sso_open_api_base=_optional(
            "AGORA_SSO_OPEN_API_BASE",
            "https://sso-open.agora.io/api-docs/v1",
        ).rstrip("/"),
    )
