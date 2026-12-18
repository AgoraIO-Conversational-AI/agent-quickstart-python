from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TypedDict

import jwt
from fastapi import Request, Response

from .config import get_settings


SESSION_COOKIE = "pstn_session"
OAUTH_STATE_COOKIE = "pstn_oauth_state"
PROJECT_COOKIE = "pstn_project"
SESSION_MAX_AGE_SECONDS = 60 * 60 * 24
OAUTH_STATE_MAX_AGE_SECONDS = 60 * 10


class SessionUser(TypedDict):
    id: str
    email: str
    name: str


DEV_USER: SessionUser = {
    "id": "dev@local",
    "email": "dev@local",
    "name": "Local Dev",
}


def _session_secret() -> str:
    secret = get_settings().session_jwt_secret
    if len(secret) < 32:
        raise RuntimeError(
            "SESSION_JWT_SECRET must contain at least 32 characters."
        )
    return secret


def _project_secret() -> str:
    settings = get_settings()
    secret = settings.session_jwt_secret or settings.agora_customer_secret
    if not secret:
        raise RuntimeError(
            "SESSION_JWT_SECRET or AGORA_CUSTOMER_SECRET is required "
            "for project selection."
        )
    return secret


def sign_session(user: SessionUser) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": user["id"],
            "email": user["email"],
            "name": user["name"],
            "iat": now,
            "exp": now + timedelta(seconds=SESSION_MAX_AGE_SECONDS),
        },
        _session_secret(),
        algorithm="HS256",
    )


def verify_session(token: str) -> SessionUser | None:
    try:
        payload = jwt.decode(
            token,
            _session_secret(),
            algorithms=["HS256"],
        )
    except (jwt.PyJWTError, RuntimeError):
        return None
    subject = payload.get("sub")
    if not subject:
        return None
    return {
        "id": str(subject),
        "email": str(payload.get("email") or ""),
        "name": str(payload.get("name") or ""),
    }


def get_session_user(request: Request) -> SessionUser | None:
    if get_settings().auth_mode == "bypass":
        return DEV_USER.copy()
    token = request.cookies.get(SESSION_COOKIE)
    return verify_session(token) if token else None


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        secure=get_settings().production,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(PROJECT_COOKIE, path="/")


def sign_project_selection(app_id: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": app_id,
            "scope": "agora-project",
            "iat": now,
            "exp": now + timedelta(seconds=SESSION_MAX_AGE_SECONDS),
        },
        _project_secret(),
        algorithm="HS256",
    )


def get_project_app_id(request: Request) -> str | None:
    token = request.cookies.get(PROJECT_COOKIE)
    if not token:
        return None
    try:
        payload = jwt.decode(
            token,
            _project_secret(),
            algorithms=["HS256"],
        )
    except (jwt.PyJWTError, RuntimeError):
        return None
    subject = payload.get("sub")
    return (
        str(subject)
        if subject and payload.get("scope") == "agora-project"
        else None
    )


def set_project_cookie(response: Response, app_id: str) -> None:
    response.set_cookie(
        PROJECT_COOKIE,
        sign_project_selection(app_id),
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        secure=get_settings().production,
        samesite="lax",
        path="/",
    )


def set_oauth_state_cookie(response: Response, state: str) -> None:
    response.set_cookie(
        OAUTH_STATE_COOKIE,
        state,
        max_age=OAUTH_STATE_MAX_AGE_SECONDS,
        httponly=True,
        secure=get_settings().production,
        samesite="lax",
        path="/",
    )


def consume_oauth_state_cookie(request: Request, response: Response) -> str | None:
    state = request.cookies.get(OAUTH_STATE_COOKIE)
    response.delete_cookie(OAUTH_STATE_COOKIE, path="/")
    return state
