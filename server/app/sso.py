from __future__ import annotations

from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from .auth import SessionUser
from .config import get_settings


def build_authorize_url(state: str) -> str:
    settings = get_settings()
    params = urlencode(
        {
            "response_type": "code",
            "client_id": settings.require(
                "AGORA_SSO_CLIENT_ID", settings.agora_sso_client_id
            ),
            "redirect_uri": settings.require(
                "AGORA_SSO_REDIRECT_URI", settings.agora_sso_redirect_uri
            ),
            "scope": "basic_info",
            "state": state,
        }
    )
    return f"{settings.agora_sso_base_url}/api/v0/oauth/authorize?{params}"


def build_logout_url(redirect_uri: str) -> str:
    return (
        f"{get_settings().agora_sso_base_url}/api/v0/logout?"
        f"{urlencode({'redirect_uri': redirect_uri})}"
    )


async def exchange_code_for_token(code: str) -> str:
    settings = get_settings()
    data = {
        "grant_type": "authorization_code",
        "client_id": settings.require(
            "AGORA_SSO_CLIENT_ID", settings.agora_sso_client_id
        ),
        "client_secret": settings.require(
            "AGORA_SSO_CLIENT_SECRET", settings.agora_sso_client_secret
        ),
        "code": code,
        "redirect_uri": settings.require(
            "AGORA_SSO_REDIRECT_URI", settings.agora_sso_redirect_uri
        ),
    }
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            f"{settings.agora_sso_base_url}/api/v0/oauth/token",
            data=data,
        )
    response.raise_for_status()
    payload = response.json()
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("Agora SSO token response did not include an access token.")
    return token


def _pick(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    return ""


def _normalize_customer(data: dict[str, Any]) -> SessionUser:
    customer_id = _pick(
        data,
        "customerId",
        "customer_id",
        "userId",
        "user_id",
        "id",
        "uid",
        "accountId",
        "account_id",
        "email",
        "emailAddress",
        "email_address",
        "loginEmail",
    )
    if not customer_id:
        raise RuntimeError(
            "Agora customer response did not include a stable user identifier."
        )
    email = _pick(
        data, "email", "emailAddress", "email_address", "loginEmail"
    )
    name = _pick(
        data,
        "name",
        "displayName",
        "display_name",
        "nickname",
        "fullName",
        "full_name",
        "username",
    )
    return {
        "id": customer_id,
        "email": email,
        "name": name or email or customer_id,
    }


async def fetch_customer(access_token: str) -> SessionUser:
    settings = get_settings()
    parsed = urlparse(settings.agora_sso_open_api_base)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    candidates = (
        f"{origin}/api/v0/customer/user-auth",
        f"{origin}/api/v0/customer/company/basic-info",
    )
    last_error = "unknown"
    async with httpx.AsyncClient(timeout=20) as client:
        for url in candidates:
            try:
                response = await client.get(
                    url,
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/json",
                    },
                )
                if not response.is_success:
                    last_error = f"{url} returned {response.status_code}"
                    continue
                payload = response.json()
                data = payload.get("data") or payload.get("customer") or payload
                if not isinstance(data, dict):
                    last_error = f"{url} returned an invalid profile"
                    continue
                return _normalize_customer(data)
            except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                last_error = f"{url}: {exc}"
    raise RuntimeError(f"Failed to fetch Agora customer profile: {last_error}")

