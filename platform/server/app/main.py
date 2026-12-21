from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4


import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .auth import (
    clear_session_cookie,
    consume_oauth_state_cookie,
    get_project_app_id,
    get_session_user,
    set_project_cookie,
    set_oauth_state_cookie,
    set_session_cookie,
    sign_session,
)
from .config import get_settings
from .sso import (
    build_authorize_url,
    build_logout_url,
    exchange_code_for_token,
    fetch_customer,
)
from .studio import studio_api_request, studio_response_succeeded
from .v3 import dispatch, error_response, get_v3_client


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("agora-studio-demo")
app = FastAPI(title="Agora Studio API demo", version="0.1.0")

# A test call needs a full phone number. Only campaign contacts may be SIP usernames.
E164_PATTERN = re.compile(r"\+[1-9][0-9]{1,14}")


def json_response(content: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(content=content, status_code=status)


def error_message(value: Any) -> str:
    if not isinstance(value, dict):
        return "unknown"
    for key in ("error", "message", "detail", "reason"):
        message = value.get(key)
        if isinstance(message, str) and message:
            return message
    return "unknown"


def selected_project_app_id(request: Request) -> str:
    settings = get_settings()
    return get_project_app_id(request) or settings.require(
        "AGORA_APP_ID", settings.agora_app_id
    )


def safe_project(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    project_id = value.get("id")
    name = value.get("name")
    app_id = value.get("vendor_key")
    if not all(isinstance(item, str) and item for item in (project_id, name, app_id)):
        return None
    return {
        "id": project_id,
        "name": name,
        "appId": app_id,
        "status": 0 if value.get("status") == 0 else 1,
        "created": value.get("created")
        if isinstance(value.get("created"), (int, float))
        else None,
    }


def project_list(value: Any) -> list[dict[str, Any]]:
    raw_projects = value.get("projects") if isinstance(value, dict) else None
    if not isinstance(raw_projects, list):
        return []
    return [
        project
        for value in raw_projects
        if (project := safe_project(value)) is not None
    ]


async def fetch_projects() -> tuple[list[dict[str, Any]], JSONResponse | None]:
    result = await studio_api_request("/dev/v1/projects")
    if not studio_response_succeeded(result):
        return [], json_response(
            {
                "error": error_message(result.data)
                if error_message(result.data) != "unknown"
                else "Could not load Agora projects."
            },
            502 if result.ok else result.status,
        )
    return project_list(result.data), None


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/session/me")
async def session_me(request: Request) -> JSONResponse:
    settings = get_settings()
    user = get_session_user(request)
    if not user:
        return json_response(
            {"authenticated": False, "authMode": settings.auth_mode}
        )
    return json_response(
        {
            "authenticated": True,
            "authMode": settings.auth_mode,
            "user": user,
        }
    )


@app.get("/api/projects")
async def list_projects(request: Request) -> JSONResponse:
    if not get_session_user(request):
        return json_response({"error": "Not authenticated."}, 401)
    projects, error = await fetch_projects()
    if error:
        return error
    settings = get_settings()
    current = get_project_app_id(request) or settings.require(
        "AGORA_APP_ID", settings.agora_app_id
    )
    selected = (
        current
        if any(project["appId"] == current for project in projects)
        else (projects[0]["appId"] if projects else "")
    )
    response = json_response({"projects": projects, "selectedAppId": selected})
    if selected and selected != get_project_app_id(request):
        set_project_cookie(response, selected)
    return response


@app.post("/api/projects")
async def create_project(request: Request) -> JSONResponse:
    if not get_session_user(request):
        return json_response({"error": "Not authenticated."}, 401)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = None
    name = (
        body.get("name", "").strip()
        if isinstance(body, dict) and isinstance(body.get("name"), str)
        else ""
    )
    if not name or len(name) > 255:
        return json_response(
            {"error": "Project name must contain 1 to 255 characters."},
            400,
        )
    result = await studio_api_request(
        "/dev/v1/project",
        method="POST",
        body=json.dumps({"name": name, "enable_sign_key": True}),
    )
    if not studio_response_succeeded(result):
        return json_response(
            {
                "error": error_message(result.data)
                if error_message(result.data) != "unknown"
                else "Could not create Agora project."
            },
            502 if result.ok else result.status,
        )
    raw_project = (
        result.data.get("project") if isinstance(result.data, dict) else None
    )
    project = safe_project(raw_project)
    if not project:
        return json_response(
            {"error": "Agora did not return the created project."},
            502,
        )
    response = json_response(
        {"project": project, "selectedAppId": project["appId"]}
    )
    set_project_cookie(response, project["appId"])
    return response


@app.put("/api/projects")
async def select_project(request: Request) -> JSONResponse:
    if not get_session_user(request):
        return json_response({"error": "Not authenticated."}, 401)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = None
    app_id = (
        body.get("appId", "").strip()
        if isinstance(body, dict) and isinstance(body.get("appId"), str)
        else ""
    )
    if not app_id:
        return json_response({"error": "An App ID is required."}, 400)
    projects, error = await fetch_projects()
    if error:
        return error
    if not any(project["appId"] == app_id for project in projects):
        return json_response(
            {"error": "Project does not belong to this Agora customer."},
            404,
        )
    response = json_response({"selectedAppId": app_id})
    set_project_cookie(response, app_id)
    return response


@app.get("/api/auth/agora/start")
async def auth_start(request: Request) -> Response:
    settings = get_settings()
    return_to = request.query_params.get("returnTo") or "/"
    if not return_to.startswith("/") or return_to.startswith("//"):
        return_to = "/"
    if settings.auth_mode == "bypass":
        return RedirectResponse(f"{settings.app_public_url}{return_to}")
    try:
        state = str(uuid4())
        response = RedirectResponse(build_authorize_url(state))
        set_oauth_state_cookie(response, state)
        return response
    except RuntimeError as exc:
        logger.exception("SSO start failed")
        return json_response({"error": str(exc)}, 500)


@app.get("/api/auth/agora/callback")
async def auth_callback(request: Request) -> RedirectResponse:
    settings = get_settings()
    if settings.auth_mode == "bypass":
        return RedirectResponse(f"{settings.app_public_url}/")

    error = request.query_params.get("error")
    code = request.query_params.get("code")
    state = request.query_params.get("state")
    target = f"{settings.app_public_url}/"
    if error:
        return RedirectResponse(f"{target}?authError={quote(error, safe='')}")
    if not code or not state:
        return RedirectResponse(f"{target}?authError=missing_params")

    response = RedirectResponse(target)
    expected_state = consume_oauth_state_cookie(request, response)
    if not expected_state or expected_state != state:
        response.headers["location"] = f"{target}?authError=state_mismatch"
        return response

    try:
        access_token = await exchange_code_for_token(code)
        customer = await fetch_customer(access_token)
        set_session_cookie(response, sign_session(customer))
        return response
    except (httpx.HTTPError, RuntimeError, ValueError):
        logger.exception("SSO callback failed")
        response.headers["location"] = f"{target}?authError=exchange_failed"
        return response


def logout_target() -> str:
    settings = get_settings()
    home = f"{settings.app_public_url}/"
    return (
        home
        if settings.auth_mode == "bypass"
        else build_logout_url(home)
    )


@app.post("/api/auth/agora/logout")
async def auth_logout(request: Request) -> JSONResponse:
    redirect = logout_target()
    response = json_response({"redirect": redirect})
    clear_session_cookie(response)
    return response


@app.get("/api/auth/agora/logout")
async def auth_logout_redirect(request: Request) -> RedirectResponse:
    response = RedirectResponse(logout_target())
    clear_session_cookie(response)
    return response


async def _v3_route(
    request: Request,
    resource: str,
    item_id: str | None = None,
    action: str | None = None,
) -> Response:
    if not get_session_user(request):
        return json_response({"error": "Not authenticated."}, 401)
    try:
        raw = await request.body()
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            return json_response({"error": "Invalid JSON body"}, 400)
        result = await dispatch(
            lambda: selected_project_app_id(request),
            request.method,
            resource,
            item_id,
            action,
            request.query_params,
            body,
            request.headers.get("idempotency-key", "").strip() or None,
        )
        if result.status_code == 204:
            return Response(status_code=204)
        return json_response(result.data, result.status_code)
    except Exception as exc:  # noqa: BLE001 - mapped to the shared error contract
        return error_response(exc)


V3_METHODS = ["GET", "POST", "PATCH", "DELETE", "PUT"]


@app.api_route("/api/v3/{resource}", methods=V3_METHODS)
async def v3_collection(request: Request, resource: str) -> Response:
    return await _v3_route(request, resource)


@app.api_route("/api/v3/{resource}/{item_id}", methods=V3_METHODS)
async def v3_item(request: Request, resource: str, item_id: str) -> Response:
    return await _v3_route(request, resource, item_id)


@app.api_route("/api/v3/{resource}/{item_id}/{action}", methods=V3_METHODS)
async def v3_action(
    request: Request, resource: str, item_id: str, action: str
) -> Response:
    return await _v3_route(request, resource, item_id, action)


@app.post("/api/call")
async def place_call(request: Request) -> JSONResponse:
    user = get_session_user(request)
    if not user:
        return json_response({"error": "Not authenticated."}, 401)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return json_response({"error": "Invalid JSON body"}, 400)
    if not isinstance(body, dict):
        body = {}

    def text(key: str) -> str:
        value = body.get(key)
        return value.strip() if isinstance(value, str) else ""

    phone, agent_id, number_id = text("to"), text("agentId"), text("phoneNumberId")
    if not E164_PATTERN.fullmatch(phone) or not agent_id or not number_id:
        return json_response(
            {
                "error": (
                    "Expected an E.164 to number, a v3 agentId, "
                    "and a registered phoneNumberId."
                )
            },
            400,
        )

    log_fields = {"agentId": agent_id, "phoneNumberId": number_id}
    logger.info(
        "v3_outbound_dial_start %s",
        json.dumps({**log_fields, "userId": user["id"]}),
    )
    try:
        client = get_v3_client(selected_project_app_id(request))
        session = await client.sessions.start(
            agent_id=agent_id,
            transport={
                "type": "telephony",
                "from": number_id,
                "to": phone,
                # The agent hangs up when the caller says goodbye, unless turned off.
                "call_policy": {
                    "end_call": {"on_user_request": body.get("hangUpOnGoodbye") is not False}
                },
            },
            lifecycle={"idle_timeout_ms": 120_000, "max_duration_ms": 300_000},
            labels={"source": "quickstart", "agent_id": agent_id},
        )
    except Exception as exc:  # noqa: BLE001 - mapped to the shared error contract
        logger.error(
            "v3_outbound_dial_failed %s",
            json.dumps({**log_fields, "error": str(exc)}),
        )
        return error_response(exc)

    logger.info(
        "v3_outbound_dial_ok %s",
        json.dumps({**log_fields, "agentSessionId": session.get("agent_session_id")}),
    )
    return json_response(
        {
            "ok": True,
            "agentSessionId": session.get("agent_session_id"),
            "status": session.get("status") or "starting",
        }
    )


@app.get("/api/call")
async def call_method_not_allowed() -> JSONResponse:
    return json_response({"error": "Method not allowed"}, 405)


@app.api_route(
    "/api/{api_path:path}",
    methods=["POST", "PUT", "PATCH", "DELETE"],
)
async def unknown_api_mutation(api_path: str) -> JSONResponse:
    return json_response({"error": "Unknown API endpoint"}, 404)


@app.get("/api/{api_path:path}")
async def unknown_api_get(api_path: str) -> JSONResponse:
    return json_response({"error": "Method not allowed"}, 405)


CLIENT_DIST = Path(__file__).resolve().parents[2] / "client" / "dist"
if (CLIENT_DIST.exists()):
    assets = CLIENT_DIST / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def client_app(path: str) -> FileResponse:
        candidate = CLIENT_DIST / path
        if path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(CLIENT_DIST / "index.html")
