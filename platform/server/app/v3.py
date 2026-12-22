"""Agora Conversational AI v3 access through the agora-agents SDK low-level client."""
from __future__ import annotations

import inspect
import logging
from functools import lru_cache
from typing import Any, Callable, Mapping

from agora_agent import AsyncAgora
from agora_agent.v3 import (
    RawResponse,
    V3ApiError,
    V3ConfigurationError,
    V3ConnectionError,
    V3TimeoutError,
    V3ValidationError,
)
from fastapi.responses import JSONResponse

from .config import ConfigError, get_settings

logger = logging.getLogger(__name__)


# resource -> SDK keyword that carries the path identifier
RESOURCES = {
    "agents": "agent_id",
    "secrets": "name",
    "numbers": "number_id",
    "campaigns": "campaign_id",
    "sessions": "agent_session_id",
}
ACTIONS = {
    "campaigns": {"pause", "resume", "cancel"},
    "sessions": {"stop", "speak", "interrupt", "inject"},
}
# Speak and inject take a JSON body, which the SDK checks before any request.
ACTIONS_WITH_BODY = {"speak", "inject"}
# PATCH needs If-Match; the demo reads the current ETag first (last write wins).
CONDITIONAL_PATCH = {"agents", "numbers", "campaigns"}
# Creates that accept an optional Idempotency-Key header.
IDEMPOTENT_CREATE = {"secrets", "campaigns"}
LIST_QUERY = {
    "agents": {"limit", "cursor", "order"},
    "secrets": {"limit", "cursor", "order"},
    "numbers": {"limit", "cursor", "order"},
    "campaigns": {"limit", "cursor", "order", "status"},
    "sessions": {"limit", "cursor", "status", "channel", "started_after", "started_before"},
}
INT_QUERY = {"limit", "started_after", "started_before"}
# Body keys that would let a browser override SDK routing or conditional headers.
RESERVED_BODY_KEYS = {"appid", "request_options", "if_match", "if_none_match", "idempotency_key"}


class RouteError(Exception):
    """A locally decided response with a fixed status and safe message."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class MethodNotAllowed(RouteError):
    def __init__(self) -> None:
        super().__init__(405, "Method not allowed")


class UnsupportedResource(RouteError):
    def __init__(self) -> None:
        super().__init__(404, "Unsupported v3 resource.")


@lru_cache
def get_v3_client(app_id: str) -> AsyncAgora:
    settings = get_settings()
    return AsyncAgora(
        app_id=app_id,
        customer_id=settings.require("AGORA_CUSTOMER_ID", settings.agora_customer_id),
        customer_secret=settings.require(
            "AGORA_CUSTOMER_SECRET", settings.agora_customer_secret
        ),
    )


def _list_kwargs(resource: str, query: Mapping[str, str]) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    for key in LIST_QUERY[resource]:
        if key in query and query[key] != "":
            try:
                kwargs[key] = int(query[key]) if key in INT_QUERY else query[key]
            except ValueError as exc:
                raise RouteError(400, f"Query parameter {key} must be an integer.") from exc
    return kwargs


def _body_kwargs(method: Callable[..., Any], body: Any, id_key: str | None = None) -> dict[str, Any]:
    """Validate a JSON body against the SDK method's keyword-only signature.

    Server-owned keys (project, path id, conditional headers) are never accepted
    from the browser; unknown or missing fields are a 400 instead of a TypeError.
    """
    if not isinstance(body, dict):
        raise RouteError(400, "Invalid JSON body")
    server_owned = RESERVED_BODY_KEYS | ({id_key} if id_key else set())
    params = {
        name: param
        for name, param in inspect.signature(method).parameters.items()
        if name not in server_owned
    }
    rejected = sorted(server_owned.intersection(body)) or sorted(set(body) - set(params))
    if rejected:
        raise RouteError(400, f"Request body must not include: {', '.join(rejected)}.")
    missing = sorted(
        name for name, param in params.items()
        if param.default is inspect.Parameter.empty and name not in body
    )
    if missing:
        raise RouteError(400, f"Request body is missing: {', '.join(missing)}.")
    return body


async def _etag(api: Any, ident: dict[str, Any]) -> str:
    etag = (await api.get(**ident)).etag
    if not etag:
        raise RouteError(502, "Agora did not return an ETag for this resource.")
    return etag


async def dispatch(
    app_id: Callable[[], str],
    method: str,
    resource: str,
    item_id: str | None = None,
    action: str | None = None,
    query: Mapping[str, str] | None = None,
    body: Any = None,
    idempotency_key: str | None = None,
) -> RawResponse[Any]:
    """Map one `/api/v3/...` request onto the SDK and return its parsed body and status.

    `app_id` is resolved only after the route shape is validated, so 404/405
    answers never depend on project configuration. `idempotency_key` applies only
    to creating secrets and campaigns.
    """
    if resource not in RESOURCES or (action and action not in ACTIONS.get(resource, ())):
        raise UnsupportedResource()
    if action:
        allowed = {"POST"}
    elif resource == "sessions":  # sessions start only through /api/call
        allowed = {"GET"}
    elif item_id is None:
        allowed = {"GET", "POST"}
    else:
        allowed = {"GET", "PATCH", "DELETE"}
    if method not in allowed:
        raise MethodNotAllowed()
    api = getattr(get_v3_client(app_id()), resource).with_raw_response
    id_key = RESOURCES[resource]

    if action:
        call = getattr(api, action)
        if action in ACTIONS_WITH_BODY:
            return await call(**{id_key: item_id}, **_body_kwargs(call, body, id_key))
        if action == "interrupt" and body is not None:
            raise RouteError(400, "Interrupt takes no request body.")
        return await call(**{id_key: item_id})
    if item_id is None:
        if method == "GET":
            return await api.list(**_list_kwargs(resource, query or {}))
        kwargs = _body_kwargs(api.create, body)
        if idempotency_key and resource in IDEMPOTENT_CREATE:
            kwargs = {**kwargs, "idempotency_key": idempotency_key}
        return await api.create(**kwargs)

    ident = {id_key: item_id}
    if method == "GET":
        return await api.get(**ident)
    if method == "PATCH":
        kwargs = _body_kwargs(api.update, body, id_key)
        if resource in CONDITIONAL_PATCH:
            kwargs["if_match"] = await _etag(api, ident)
        return await api.update(**ident, **kwargs)
    if resource == "secrets":  # DELETE
        ident["if_match"] = await _etag(api, ident)
    return await api.delete(**ident)


def error_response(exc: Exception) -> JSONResponse:
    """Translate SDK and local errors into the shared quickstart error shape.

    SDK errors are mapped by category: API errors keep the upstream status,
    except a 2xx response that violates the API contract (502); validation is
    400; configuration is a 500 whose message is safe to show; a timeout is 504
    and any other connection failure 502. Anything else is a logged generic 500.
    """
    if isinstance(exc, RouteError):
        return JSONResponse({"error": str(exc)}, status_code=exc.status)
    if isinstance(exc, ConfigError):
        return JSONResponse({"error": str(exc)}, status_code=500)
    if isinstance(exc, V3ApiError):
        upstream_failed = (exc.status_code or 0) >= 400
        if upstream_failed:
            message = exc.detail or exc.reason or "Agora v3 request failed."
        else:
            message = f"Agora returned an invalid response: {exc.violation or exc}"
        return JSONResponse(
            {
                "error": message,
                "reason": exc.reason,
                "requestId": exc.request_id,
                "details": exc.body,
            },
            status_code=exc.status_code if upstream_failed else 502,
        )
    if isinstance(exc, V3ValidationError):
        return JSONResponse({"error": str(exc)}, status_code=400)
    if isinstance(exc, V3ConfigurationError):
        return JSONResponse({"error": str(exc)}, status_code=500)
    if isinstance(exc, V3TimeoutError):
        return JSONResponse({"error": "The Agora v3 API timed out."}, status_code=504)
    if isinstance(exc, V3ConnectionError):
        logger.warning("v3_connection_error %s", exc.__cause__ or exc)
        return JSONResponse({"error": "Could not reach the Agora v3 API."}, status_code=502)
    logger.error("v3_unexpected_error", exc_info=exc)
    return JSONResponse({"error": "Internal server error."}, status_code=500)
