import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from agora_agent import AsyncAgora, Area

from app import v3
from app.config import get_settings
from app.main import app, safe_project
from app.studio import StudioApiResult, studio_api_request


client = TestClient(app)


def setup_module() -> None:
    get_settings.cache_clear()


def test_health() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_bypass_session() -> None:
    response = client.get("/api/session/me")
    assert response.status_code == 200
    assert response.json()["authenticated"] is True
    assert response.json()["user"]["id"] == "dev@local"


def test_safe_project_omits_app_certificate() -> None:
    project = safe_project(
        {
            "id": "project-id",
            "name": "Moveo customer",
            "vendor_key": "app-id",
            "sign_key": "server-only-certificate",
            "recording_server": "server-only",
            "status": 1,
            "created": 1_700_000_000,
        }
    )
    assert project == {
        "id": "project-id",
        "name": "Moveo customer",
        "appId": "app-id",
        "status": 1,
        "created": 1_700_000_000,
    }
    assert "server-only" not in str(project)


def test_project_list_and_create_keep_certificate_server_side(
    monkeypatch,
) -> None:
    monkeypatch.setenv("AGORA_APP_ID", "app-id")
    monkeypatch.setenv(
        "AGORA_CUSTOMER_SECRET",
        "cookie-secret-that-is-at-least-32-characters",
    )
    get_settings.cache_clear()
    captured: dict[str, object] = {}

    async def fake_studio_request(path, *, method="GET", body=None):
        captured["path"] = path
        captured["method"] = method
        captured["body"] = body
        project = {
            "id": "project-id",
            "name": "Moveo customer",
            "vendor_key": "app-id",
            "sign_key": "server-only-certificate",
            "status": 1,
            "created": 1_700_000_000,
        }
        return StudioApiResult(
            ok=True,
            status=201 if method == "POST" else 200,
            data={"project": project}
            if method == "POST"
            else {"projects": [project]},
        )

    monkeypatch.setattr("app.main.studio_api_request", fake_studio_request)

    listed = client.get("/api/projects")
    assert listed.status_code == 200
    assert listed.json()["selectedAppId"] == "app-id"
    assert "sign_key" not in listed.text
    assert "server-only-certificate" not in listed.text
    assert "pstn_project=" in listed.headers["set-cookie"]

    created = client.post("/api/projects", json={"name": "Moveo customer"})
    assert created.status_code == 200
    assert created.json()["selectedAppId"] == "app-id"
    assert "sign_key" not in created.text
    assert "server-only-certificate" not in created.text
    assert captured["path"] == "/dev/v1/project"
    assert captured["method"] == "POST"
    assert json.loads(str(captured["body"])) == {
        "name": "Moveo customer",
        "enable_sign_key": True,
    }
    get_settings.cache_clear()


@pytest.mark.parametrize(
    ("method", "path", "status", "error"),
    (
        ("GET", "/api/call", 405, "Method not allowed"),
        ("PUT", "/api/v3/agents", 405, "Method not allowed"),
        ("POST", "/api/v3/sessions", 405, "Method not allowed"),
        ("DELETE", "/api/v3/sessions/s1", 405, "Method not allowed"),
        ("GET", "/api/v3/campaigns/c1/pause", 405, "Method not allowed"),
        ("GET", "/api/v3/credentials", 404, "Unsupported v3 resource."),
        ("POST", "/api/v3/campaigns/c1/explode", 404, "Unsupported v3 resource."),
        ("GET", "/api/not-real", 405, "Method not allowed"),
        ("POST", "/api/not-real", 404, "Unknown API endpoint"),
    ),
)
def test_shared_route_method_contract(
    method: str,
    path: str,
    status: int,
    error: str,
) -> None:
    response = client.request(method, path)
    assert response.status_code == status
    assert response.json() == {"error": error}


def test_logout_supports_post_and_get() -> None:
    post = client.post("/api/auth/agora/logout")
    get = client.get("/api/auth/agora/logout", follow_redirects=False)
    assert post.status_code == 200
    assert get.status_code == 307


@pytest.mark.asyncio
async def test_studio_request_sends_basic_authorization(monkeypatch) -> None:
    monkeypatch.setenv("AGORA_CUSTOMER_ID", "customer")
    monkeypatch.setenv("AGORA_CUSTOMER_SECRET", "secret")
    get_settings.cache_clear()
    captured: dict[str, str] = {}

    async def fake_request(self, method, url, *, headers, content):
        captured["authorization"] = headers["Authorization"]
        return httpx.Response(200, json={"code": 0})

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    await studio_api_request("/dev/v1/projects")
    expected = base64.b64encode(b"customer:secret").decode()
    assert captured["authorization"] == f"Basic {expected}"
    get_settings.cache_clear()


AGENT_ID = "11111111-1111-4111-8111-111111111111"
NUMBER_ID = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def upstream(monkeypatch):
    """Route the SDK through an httpx mock transport and record each request."""
    monkeypatch.setenv("AGORA_APP_ID", "app-id")
    monkeypatch.delenv("AGORA_AGENTS_V3_BASE_URL", raising=False)
    get_settings.cache_clear()
    calls: list[httpx.Request] = []
    responses: dict[tuple[str, str], httpx.Response] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        key = (request.method, request.url.path)
        return responses.get(key) or httpx.Response(200, json={"ok": True})

    def fake_client(app_id: str) -> AsyncAgora:
        return AsyncAgora(
            area=Area.US,
            app_id=app_id,
            customer_id="customer",
            customer_secret="secret",
            httpx_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(v3, "get_v3_client", fake_client)
    monkeypatch.setattr("app.main.get_v3_client", fake_client)
    yield calls, responses
    get_settings.cache_clear()


PROJECT = "/conversational-ai/v1/projects/app-id"


def test_v3_list_passes_allowed_query_with_basic_auth(upstream) -> None:
    calls, responses = upstream
    page = {"data": {"count": 0, "list": []}, "has_more": False, "next_cursor": None}
    responses[("GET", f"{PROJECT}/sessions")] = httpx.Response(200, json=page)
    response = client.get(
        "/api/v3/sessions?limit=5&status=running,stopped&started_after=10&order=create_ts.asc&bogus=1"
    )
    assert response.status_code == 200
    assert response.json() == page
    sent = calls[0]
    assert sent.url.params["limit"] == "5"
    assert sent.url.params["status"] == "running,stopped"
    assert sent.url.params["started_after"] == "10"
    assert "bogus" not in sent.url.params
    # GA list-sessions has no `order` query parameter.
    assert "order" not in sent.url.params
    expected = base64.b64encode(b"customer:secret").decode()
    assert sent.headers["authorization"] == f"Basic {expected}"


def test_v3_patch_reads_etag_then_sends_if_match(upstream) -> None:
    calls, responses = upstream
    path = f"{PROJECT}/agents/{AGENT_ID}"
    responses[("GET", path)] = httpx.Response(
        200, json={"agent_id": AGENT_ID}, headers={"ETag": '"v1"'}
    )
    response = client.patch(f"/api/v3/agents/{AGENT_ID}", json={"agent_name": "New"})
    assert response.status_code == 200
    assert [c.method for c in calls] == ["GET", "PATCH"]
    assert calls[1].headers["if-match"] == '"v1"'
    assert json.loads(calls[1].content) == {"agent_name": "New"}


def test_v3_secret_name_allowed_only_on_create(upstream) -> None:
    calls, responses = upstream
    path = f"{PROJECT}/secrets"
    payload = {"name": "prod", "secrets": {"llm": "test-key"}}
    responses[("POST", path)] = httpx.Response(201, json={"name": "prod", "keys": ["llm"]})
    response = client.post("/api/v3/secrets", json=payload)
    assert response.status_code == 200
    assert response.json() == {"name": "prod", "keys": ["llm"]}
    assert json.loads(calls[0].content) == payload
    assert client.patch("/api/v3/secrets/other", json=payload).status_code == 400
    assert len(calls) == 1


@pytest.mark.parametrize("host", ["agents.api.agora.io", "jp.agents.api.agora.io"])
def test_platform_origin_retrieves_session_by_id(upstream, monkeypatch, host) -> None:
    calls, responses = upstream
    monkeypatch.setenv("AGORA_AGENTS_V3_BASE_URL", f"https://{host}")
    path = "/v1/projects/app-id/sessions/sess-1"
    session = {
        "agent_session_id": "sess-1",
        "agent_name": "support",
        "agent_id": AGENT_ID,
        "status": "running",
        "create_ts": 1,
        "start_ts": 2,
        "stop_ts": None,
        "failure": None,
    }
    responses[("GET", path)] = httpx.Response(200, json=session)
    response = client.get("/api/v3/sessions/sess-1")
    assert response.json() == session
    assert str(calls[0].url) == f"https://{host}{path}"


def test_v3_secret_delete_uses_set_etag(upstream) -> None:
    calls, responses = upstream
    responses[("GET", f"{PROJECT}/secrets/prod")] = httpx.Response(
        200, json={"name": "prod", "keys": []}, headers={"ETag": '"s1"'}
    )
    response = client.delete("/api/v3/secrets/prod")
    assert response.status_code == 200
    assert calls[1].method == "DELETE"
    assert calls[1].headers["if-match"] == '"s1"'


def test_v3_campaign_action_and_session_stop(upstream) -> None:
    calls, _ = upstream
    assert client.post("/api/v3/campaigns/c1/pause").status_code == 200
    assert client.post("/api/v3/sessions/s1/stop").status_code == 200
    assert calls[0].url.path == f"{PROJECT}/campaigns/c1:pause"
    assert calls[1].url.path == f"{PROJECT}/sessions/s1:stop"


def test_v3_body_cannot_override_project_or_preconditions(upstream) -> None:
    calls, _ = upstream
    response = client.post(
        "/api/v3/agents", json={"agent_name": "x", "appid": "someone-else"}
    )
    assert response.status_code == 400
    assert calls == []


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/api/v3/agents?limit=ten", None),
        ("post", "/api/v3/agents", {"agent_name": "x", "unknown_field": 1}),
        ("post", "/api/v3/agents", {"instructions": "missing agent_name"}),
    ],
)
def test_v3_rejects_malformed_input_locally(upstream, method, path, body) -> None:
    calls, _ = upstream
    kwargs = {} if body is None else {"json": body}
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code == 400
    assert calls == []


def test_v3_missing_etag_is_bad_gateway(upstream) -> None:
    calls, responses = upstream
    responses[("GET", f"{PROJECT}/agents/{AGENT_ID}")] = httpx.Response(
        200, json={"agent_id": AGENT_ID}
    )
    response = client.patch(f"/api/v3/agents/{AGENT_ID}", json={"agent_name": "New"})
    assert response.status_code == 502
    assert [c.method for c in calls] == ["GET"]


@pytest.mark.parametrize(
    ("failure", "status"),
    [(httpx.ConnectError("refused"), 502), (httpx.ReadTimeout("slow"), 504)],
)
def test_v3_transport_failures(monkeypatch, failure, status) -> None:
    monkeypatch.setenv("AGORA_APP_ID", "app-id")
    get_settings.cache_clear()

    def handler(request: httpx.Request) -> httpx.Response:
        raise failure

    def fake_client(app_id: str) -> AsyncAgora:
        return AsyncAgora(
            area=Area.US, app_id=app_id, customer_id="customer", customer_secret="secret",
            httpx_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(v3, "get_v3_client", fake_client)
    response = client.get("/api/v3/agents")
    assert response.status_code == status
    get_settings.cache_clear()


def test_v3_sdk_validation_error_is_bad_request(upstream) -> None:
    calls, _ = upstream
    response = client.post("/api/v3/secrets", json={"name": "bad-name", "secrets": {"k": "v"}})
    assert response.status_code == 400
    assert calls == []


def test_v3_contract_violation_is_bad_gateway(upstream) -> None:
    _, responses = upstream
    responses[("GET", f"{PROJECT}/agents/{AGENT_ID}")] = httpx.Response(
        200, content=b"<html>", headers={"Agora-Request-Id": "req-2"}
    )
    response = client.get(f"/api/v3/agents/{AGENT_ID}")
    assert response.status_code == 502
    assert response.json()["requestId"] == "req-2"
    assert "invalid response" in response.json()["error"]


def test_v3_upstream_error_shape(upstream) -> None:
    _, responses = upstream
    responses[("GET", f"{PROJECT}/agents/missing")] = httpx.Response(
        404,
        json={"detail": "Agent not found", "reason": "NOT_FOUND"},
        headers={"Agora-Request-Id": "req-1"},
    )
    response = client.get("/api/v3/agents/missing")
    assert response.status_code == 404
    assert response.json() == {
        "error": "Agent not found",
        "reason": "NOT_FOUND",
        "requestId": "req-1",
        "details": {"detail": "Agent not found", "reason": "NOT_FOUND"},
    }


def test_call_starts_telephony_session(upstream) -> None:
    calls, responses = upstream
    responses[("POST", f"{PROJECT}/sessions")] = httpx.Response(
        201,
        json={
            "agent_session_id": "sess-1",
            "agent_id": AGENT_ID,
            "status": "starting",
            "create_ts": 1,
            "start_ts": None,
            "stop_ts": None,
            "labels": {"source": "quickstart", "agent_id": AGENT_ID},
            "failure": None,
        },
    )
    response = client.post(
        "/api/call",
        json={"to": "+15555550123", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "agentSessionId": "sess-1", "status": "starting"}
    sent = json.loads(calls[0].content)
    assert calls[0].headers["authorization"].startswith("Basic ")
    assert sent["labels"] == {"source": "quickstart", "agent_id": AGENT_ID}
    assert sent["agent_id"] == AGENT_ID
    assert sent["transport"] == {"type": "telephony", "from": NUMBER_ID, "to": "+15555550123"}
    assert sent["lifecycle"] == {"idle_timeout_ms": 120000, "max_duration_ms": 300000}


@pytest.mark.parametrize(
    "body",
    (
        {"to": "15555550123", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
        {"to": "+05555550123", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
        {"to": "+1555555012345678", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
        {"to": "+1 555 555 0123", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
        {"to": "+15555550123", "agentId": "", "phoneNumberId": NUMBER_ID},
        {"to": "+15555550123", "agentId": AGENT_ID, "phoneNumberId": 7},
    ),
)
def test_call_validation(body) -> None:
    response = client.post("/api/call", json=body)
    assert response.status_code == 400
    assert "E.164" in response.json()["error"]


def test_call_defaults_missing_status_to_lowercase_starting(upstream) -> None:
    _, responses = upstream
    responses[("POST", f"{PROJECT}/sessions")] = httpx.Response(
        201, json={"agent_session_id": "sess-2", "create_ts": 1}
    )
    response = client.post(
        "/api/call",
        json={"to": "+15555550123", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
    )
    assert response.json()["status"] == "starting"


def test_session_status_is_normalized_to_lowercase(upstream) -> None:
    _, responses = upstream
    responses[("GET", f"{PROJECT}/sessions/sess-1")] = httpx.Response(
        200, json={"agent_session_id": "sess-1", "status": "STOPPED", "create_ts": 1}
    )
    assert client.get("/api/v3/sessions/sess-1").json()["status"] == "stopped"


def test_v3_session_stop_returns_stopping_session(upstream) -> None:
    calls, responses = upstream
    stopping = {
        "agent_session_id": "s1", "status": "stopping", "create_ts": 1,
        "start_ts": 2, "stop_ts": None, "failure": None,
    }
    responses[("POST", f"{PROJECT}/sessions/s1:stop")] = httpx.Response(200, json=stopping)
    response = client.post("/api/v3/sessions/s1/stop")
    assert response.status_code == 200
    assert response.json() == stopping
    assert calls[0].content == b""


def test_v3_session_stop_conflict_keeps_upstream_409(upstream) -> None:
    _, responses = upstream
    responses[("POST", f"{PROJECT}/sessions/s1:stop")] = httpx.Response(
        409,
        json={"detail": "The session has already ended.", "reason": "TaskNotRunning"},
        headers={"Agora-Request-Id": "req-409"},
    )
    response = client.post("/api/v3/sessions/s1/stop")
    assert response.status_code == 409
    assert response.json()["reason"] == "TaskNotRunning"
    assert response.json()["requestId"] == "req-409"


RECEIPT = {"agent_session_id": "s1", "channel": "ch", "start_ts": 1}


def test_v3_session_speak_inject_interrupt(upstream) -> None:
    calls, responses = upstream
    for action in ("speak", "inject", "interrupt"):
        responses[("POST", f"{PROJECT}/sessions/s1:{action}")] = httpx.Response(200, json=RECEIPT)

    spoke = client.post(
        "/api/v3/sessions/s1/speak",
        json={"text": "Hello there", "if_busy": "queue", "interruption": "off"},
    )
    injected = client.post(
        "/api/v3/sessions/s1/inject",
        json={"messages": [{"role": "user", "content": "Ask about billing."}]},
    )
    interrupted = client.post("/api/v3/sessions/s1/interrupt")

    assert [r.status_code for r in (spoke, injected, interrupted)] == [200, 200, 200]
    assert spoke.json() == RECEIPT
    assert [c.url.path for c in calls] == [
        f"{PROJECT}/sessions/s1:speak",
        f"{PROJECT}/sessions/s1:inject",
        f"{PROJECT}/sessions/s1:interrupt",
    ]
    assert json.loads(calls[0].content) == {
        "text": "Hello there", "if_busy": "queue", "interruption": "off"
    }
    assert json.loads(calls[1].content) == {
        "messages": [{"role": "user", "content": "Ask about billing."}]
    }
    assert calls[2].content == b""


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/v3/sessions/s1/speak", {}),  # missing text
        ("/api/v3/sessions/s1/speak", {"text": "hi", "agent_session_id": "other"}),
        ("/api/v3/sessions/s1/speak", {"text": "\u00e9" * 257}),  # 514 UTF-8 bytes
        ("/api/v3/sessions/s1/interrupt", {"text": "no body allowed"}),
        ("/api/v3/sessions/s1/stop", {"force": True}),
    ],
)
def test_v3_session_actions_validate_locally(upstream, path, body) -> None:
    calls, _ = upstream
    response = client.post(path, json=body)
    assert response.status_code == 400
    assert calls == []
