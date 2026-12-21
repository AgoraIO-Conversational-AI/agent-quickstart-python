import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from agora_agent import AsyncAgora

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
            app_id=app_id,
            customer_id="customer",
            customer_secret="secret",
            httpx_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(v3, "get_v3_client", fake_client)
    monkeypatch.setattr("app.main.get_v3_client", fake_client)
    yield calls, responses
    get_settings.cache_clear()


PROJECT = "/v1/projects/app-id"


def test_v3_list_passes_allowed_query_with_basic_auth(upstream) -> None:
    calls, responses = upstream
    page = {"data": {"count": 0, "list": []}, "has_more": False, "next_cursor": None}
    responses[("GET", f"{PROJECT}/sessions")] = httpx.Response(200, json=page)
    response = client.get(
        "/api/v3/sessions?limit=5&status=running,stopped&started_after=10&bogus=1"
    )
    assert response.status_code == 200
    assert response.json() == page
    sent = calls[0]
    assert sent.url.params["limit"] == "5"
    assert sent.url.params["status"] == "running,stopped"
    assert sent.url.params["started_after"] == "10"
    assert "bogus" not in sent.url.params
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
    assert response.status_code == 201
    assert response.json() == {"name": "prod", "keys": ["llm"]}
    assert json.loads(calls[0].content) == payload
    assert client.patch("/api/v3/secrets/other", json=payload).status_code == 400
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("base_url", "origin", "project"),
    [
        (None, "https://agents.api.agora.io", PROJECT),
        ("https://agents.api.agora.io", "https://agents.api.agora.io", PROJECT),
        (
            "https://gateway.example",
            "https://gateway.example",
            "/conversational-ai/v1/projects/app-id",
        ),
    ],
)
def test_platform_origin_retrieves_session_by_id(
    upstream, monkeypatch, base_url, origin, project
) -> None:
    calls, responses = upstream
    if base_url:
        monkeypatch.setenv("AGORA_AGENTS_V3_BASE_URL", base_url)
    path = f"{project}/sessions/sess-1"
    session = {"agent_session_id": "sess-1", "status": "running", "start_ts": 1}
    responses[("GET", path)] = httpx.Response(200, json=session)
    response = client.get("/api/v3/sessions/sess-1")
    assert response.json() == session
    assert str(calls[0].url) == f"{origin}{path}"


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
            app_id=app_id, customer_id="customer", customer_secret="secret",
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
        200,
        json={"agent_session_id": "sess-1", "status": "starting", "create_ts": 1},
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
    assert sent["transport"] == {
        "type": "telephony",
        "from": NUMBER_ID,
        "to": "+15555550123",
        "call_policy": {"end_call": {"on_user_request": True}},
    }
    assert sent["lifecycle"] == {"idle_timeout_ms": 120000, "max_duration_ms": 300000}

    client.post(
        "/api/call",
        json={
            "to": "+15555550123",
            "agentId": AGENT_ID,
            "phoneNumberId": NUMBER_ID,
            "hangUpOnGoodbye": False,
        },
    )
    sent = json.loads(calls[1].content)
    assert sent["transport"]["call_policy"] == {"end_call": {"on_user_request": False}}


@pytest.mark.parametrize(
    "body",
    (
        {"to": "15555550123", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
        {"to": "+05555550123", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
        {"to": "+1555555012345678", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
        {"to": "front-desk", "agentId": AGENT_ID, "phoneNumberId": NUMBER_ID},
        {"to": "+15555550123", "agentId": "", "phoneNumberId": NUMBER_ID},
        {"to": "+15555550123", "agentId": AGENT_ID, "phoneNumberId": 7},
    ),
)
def test_call_validation(body) -> None:
    response = client.post("/api/call", json=body)
    assert response.status_code == 400
    assert "E.164" in response.json()["error"]


def test_v3_agent_patch_accepts_editor_updates(upstream) -> None:
    """Partial stages and nulls sent by the agent editor pass SDK validation unchanged."""
    calls, responses = upstream
    path = f"{PROJECT}/agents/{AGENT_ID}"
    agent = httpx.Response(200, json={"agent_id": AGENT_ID}, headers={"ETag": '"v1"'})
    responses[("GET", path)] = responses[("PATCH", path)] = agent
    patch = {
        "variables": {"outcome": {"extract": False, "options": None}},
        "pipeline": {
            "llm": {"params": {"model": "gpt-4.1"}},
            "asr": {
                "vendor": "microsoft",
                "params": {"language": "en-US", "keywords": None},
                "credential": {
                    "mode": "byok",
                    "fields": {"key": "$secrets.providers.azure"},
                },
            },
            "tts": {
                "url": None,
                "params": {"url": None},
                "credential": {"mode": "managed"},
            },
        },
    }
    response = client.patch(f"/api/v3/agents/{AGENT_ID}", json=patch)
    assert response.status_code == 200, response.text
    assert json.loads(calls[1].content) == patch


def test_v3_campaign_accepts_number_list_and_sip_usernames(upstream) -> None:
    calls, responses = upstream
    responses[("POST", f"{PROJECT}/campaigns")] = httpx.Response(201, json={"campaign_id": "c1"})
    body = {
        "name": "Follow-up",
        "agent_id": AGENT_ID,
        "transport": {"type": "telephony", "from": [NUMBER_ID]},
        "contacts": [{"phone": "+12025550123"}, {"phone": "front-desk"}],
        "schedule": {"mode": "immediate"},
    }
    response = client.post("/api/v3/campaigns", json=body)
    assert response.status_code == 201, response.text
    assert json.loads(calls[0].content) == body


def test_v3_session_speak_inject_interrupt(upstream) -> None:
    calls, responses = upstream
    receipt = {"agent_session_id": "s1", "channel": "ch", "start_ts": 1}
    bodies = {
        "speak": {"text": "Hello there", "if_busy": "queue"},
        "inject": {"messages": [{"role": "user", "content": "Ask about billing."}]},
        "interrupt": None,
    }
    for action, body in bodies.items():
        responses[("POST", f"{PROJECT}/sessions/s1:{action}")] = httpx.Response(200, json=receipt)
        response = client.post(
            f"/api/v3/sessions/s1/{action}", **({"json": body} if body else {})
        )
        assert response.status_code == 200, response.text
        assert response.json() == receipt
        assert calls[-1].url.path == f"{PROJECT}/sessions/s1:{action}"
        assert (json.loads(calls[-1].content) if calls[-1].content else None) == body


@pytest.mark.parametrize(
    ("action", "body"),
    [
        ("speak", {}),
        ("speak", {"text": "   "}),
        ("speak", {"text": "\u00e9" * 257}),  # 514 UTF-8 bytes
        ("speak", {"text": "hi", "if_busy": "merge"}),
        ("speak", {"text": "hi", "agent_session_id": "other"}),
        ("inject", {"messages": [{"role": "assistant", "content": "hi"}]}),
        ("interrupt", {"text": "no body allowed"}),
        ("interrupt", {}),
    ],
)
def test_v3_session_actions_reject_bad_bodies_locally(upstream, action, body) -> None:
    calls, _ = upstream
    response = client.post(f"/api/v3/sessions/s1/{action}", json=body)
    assert response.status_code == 400
    assert calls == []


def test_v3_session_actions_are_post_only(upstream) -> None:
    assert client.get("/api/v3/sessions/s1/speak").status_code == 405
    assert client.post("/api/v3/campaigns/c1/speak").status_code == 404


def test_v3_agent_create_accepts_generic_http_tts_and_ares_keywords(upstream) -> None:
    calls, responses = upstream
    responses[("POST", f"{PROJECT}/agents")] = httpx.Response(201, json={"agent_id": AGENT_ID})
    managed = {"mode": "managed"}
    body = {
        "agent_name": "Support",
        "pipeline": {
            "mode": "cascaded",
            "asr": {
                "vendor": "ares",
                "language": "en-US",
                "params": {"keywords": ["Agora", "ConvoAI"]},
                "credential": managed,
            },
            "llm": {"vendor": "openai", "params": {"model": "gpt-4o-mini"}, "credential": managed},
            "tts": {
                "vendor": "generic_http",
                "url": "https://tts.example.com/v1/audio/speech",
                "params": {"model": "tts-1", "voice": "alloy"},
                "credential": {"mode": "byok", "fields": {"api_key": "$secrets.providers.tts"}},
            },
        },
    }
    response = client.post("/api/v3/agents", json=body)
    assert response.status_code == 201, response.text
    assert json.loads(calls[0].content) == body

    body["pipeline"]["tts"]["credential"] = managed
    assert client.post("/api/v3/agents", json=body).status_code == 400
    assert len(calls) == 1


def test_v3_keeps_upstream_success_status(upstream) -> None:
    _, responses = upstream
    agent = {"agent_id": AGENT_ID, "agent_name": "Support"}
    responses[("POST", f"{PROJECT}/agents")] = httpx.Response(201, json=agent)
    responses[("GET", f"{PROJECT}/agents/{AGENT_ID}")] = httpx.Response(200, json=agent)
    responses[("DELETE", f"{PROJECT}/agents/{AGENT_ID}")] = httpx.Response(204)

    created = client.post("/api/v3/agents", json={"agent_name": "Support"})
    assert (created.status_code, created.json()) == (201, agent)
    assert client.get(f"/api/v3/agents/{AGENT_ID}").status_code == 200
    deleted = client.delete(f"/api/v3/agents/{AGENT_ID}")
    assert (deleted.status_code, deleted.content) == (204, b"")


def test_v3_forwards_optional_idempotency_key(upstream) -> None:
    calls, responses = upstream
    for resource in ("secrets", "campaigns", "agents"):
        responses[("POST", f"{PROJECT}/{resource}")] = httpx.Response(201, json={})
    key = "6f1c1d0e-6c1b-4f53-9a43-5d0f4f0d2b8e"
    secret = {"name": "providers", "secrets": {"k": "v"}}
    campaign = {
        "name": "Follow-up",
        "agent_id": AGENT_ID,
        "transport": {"type": "telephony", "from": [NUMBER_ID]},
        "contacts": [{"phone": "+12025550123"}],
        "schedule": {"mode": "immediate"},
    }
    for resource, body, sent, expected in (
        ("secrets", secret, key, key),
        ("secrets", secret, None, None),
        ("campaigns", campaign, key, key),
        ("agents", {"agent_name": "Support"}, key, None),  # not supported for agents
    ):
        headers = {"Idempotency-Key": sent} if sent else {}
        response = client.post(f"/api/v3/{resource}", json=body, headers=headers)
        assert response.status_code == 201, response.text
        assert calls[-1].headers.get("idempotency-key") == expected
