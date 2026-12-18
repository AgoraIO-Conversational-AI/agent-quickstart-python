from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx

from .config import get_settings


# Hand-rolled Basic-auth client for the Agora console projects API (`/dev/v1/...`),
# which the agora-agents SDK does not cover. Conversational AI calls go through `app.v3`.
logger = logging.getLogger("studio-api")


@dataclass(frozen=True)
class StudioApiResult:
    ok: bool
    status: int
    data: Any


def _authorization() -> str:
    settings = get_settings()
    customer_id = settings.require(
        "AGORA_CUSTOMER_ID", settings.agora_customer_id
    )
    customer_secret = settings.require(
        "AGORA_CUSTOMER_SECRET", settings.agora_customer_secret
    )
    encoded = base64.b64encode(
        f"{customer_id}:{customer_secret}".encode()
    ).decode()
    return f"Basic {encoded}"


def _safe_summary(value: Any) -> Any:
    if isinstance(value, list):
        return {"count": len(value)}
    if not isinstance(value, dict):
        return value[:157] + "..." if isinstance(value, str) and len(value) > 160 else value
    sensitive = (
        "secret",
        "token",
        "password",
        "api_key",
        "authorization",
        "certificate",
        "sign_key",
    )
    summary: dict[str, Any] = {}
    for key, entry in value.items():
        lowered = key.lower()
        if any(part in lowered for part in sensitive):
            summary[key] = "[REDACTED]"
        elif key in {"items", "list"} and isinstance(entry, list):
            summary[f"{key}_count"] = len(entry)
        elif key in {
            "data",
            "code",
            "detail",
            "message",
            "reason",
            "status",
        }:
            summary[key] = _safe_summary(entry)
    return summary or {"fields": list(value)}


async def studio_api_request(
    path: str,
    *,
    method: str = "GET",
    body: str | bytes | None = None,
) -> StudioApiResult:
    settings = get_settings()
    request_id = str(uuid4())
    url = f"{settings.agora_studio_api_base}{path}"
    headers = {
        "Authorization": _authorization(),
        "Accept": "application/json",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"

    if settings.agora_studio_debug or not settings.production:
        logger.info(
            "request %s",
            json.dumps(
                {
                    "requestId": request_id,
                    "method": method.upper(),
                    "url": url,
                }
            ),
        )

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.request(
            method.upper(),
            url,
            headers=headers,
            content=body,
        )

    try:
        data: Any = response.json() if response.content else None
    except ValueError:
        data = {"message": response.text}

    if settings.agora_studio_debug or not settings.production:
        log = logger.info if response.is_success else logger.error
        log(
            "response %s",
            json.dumps(
                {
                    "requestId": request_id,
                    "method": method.upper(),
                    "url": url,
                    "status": response.status_code,
                    "response": _safe_summary(data),
                }
            ),
        )

    return StudioApiResult(
        ok=response.is_success,
        status=response.status_code,
        data=data,
    )


def studio_response_succeeded(result: StudioApiResult) -> bool:
    if not result.ok:
        return False
    if not isinstance(result.data, dict):
        return True
    code = result.data.get("code")
    return not isinstance(code, int) or code == 0
