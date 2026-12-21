"""Agent env validation + managed-OpenAI wiring (SDK session monkeypatched)."""
import asyncio
import sys

import pytest


def _fresh_agent_module():
    sys.modules.pop("agent", None)
    import agent

    return agent


@pytest.mark.parametrize("missing", ["AGORA_APP_ID", "AGORA_APP_CERTIFICATE"])
def test_agent_requires_env(fake_env, monkeypatch, missing):
    monkeypatch.delenv(missing, raising=False)
    agent = _fresh_agent_module()
    with pytest.raises(ValueError):
        agent.Agent()


def test_agent_constructs_with_full_env(fake_env):
    agent = _fresh_agent_module()
    instance = agent.Agent()
    assert instance.app_id == "0123456789abcdef0123456789abcdef"
    assert instance.client is not None


def test_start_ephemeral_rtc_session(fake_env, monkeypatch):
    import json
    import httpx

    agent = _fresh_agent_module()
    requests = []

    async def send(self, request, **kwargs):
        path = request.url.path.split("/" + fake_env["AGORA_APP_ID"])[-1]
        requests.append((request.method, path, json.loads(request.content or "{}")))
        # Clause GA: start returns 201 with the lowercase unified Session schema.
        return httpx.Response(201, json={
            "agent_session_id": "session-id", "agent_name": "agent", "status": "starting",
            "agent_id": None, "create_ts": 1, "start_ts": None, "stop_ts": None,
            "failure": None,
        }, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    result = asyncio.run(agent.Agent().start("ch", 111, 222))
    assert result == {"agent_id": "session-id", "channel_name": "ch", "status": "started"}
    (method, path, body), = requests
    assert (method, path) == ("POST", "/sessions/ephemeral")
    assert "agent_id" not in body
    config = body["agent"]
    assert {"advanced_features", "parameters"}.isdisjoint(config)
    assert config["greeting"] == {"mode": "text", "text": agent.DEFAULT_GREETING}
    assert config["instructions"] == agent.ADA_PROMPT
    pipeline = config["pipeline"]
    assert pipeline["mode"] == "cascaded"
    assert "mllm" not in pipeline
    assert pipeline["llm"]["model"] == "gpt-4o-mini"
    assert pipeline["llm"]["vendor"] == "openai"
    assert pipeline["turn_detection"]["end_of_speech"]["type"] == "vad"
    for stage in ("asr", "llm", "tts"):
        assert pipeline[stage]["credential"] == {"mode": "managed"}
    assert pipeline["tts"]["vendor"] == "minimax"
    # The GA SDK always sends MiniMax voice_setting.speed (default 1).
    assert pipeline["tts"]["params"]["voice_setting"] == {
        "voice_id": "English_captivating_female1",
        "speed": 1,
    }
    transport = body["transport"]
    assert transport["type"] == "rtc" and transport["channel"] == "ch"
    assert transport["uid"] == "111" and transport["subscribe_uids"] == ["222"]
    assert transport["audio_scenario"] == "chorus" and transport["token"]
    assert body["lifecycle"] == {"idle_timeout_ms": 30000, "max_duration_ms": 3600000}


def test_start_validates_arguments(fake_env, monkeypatch):
    agent = _fresh_agent_module()
    from agora_agent.agentkit import Agent as AgoraAgent

    monkeypatch.setattr(AgoraAgent, "create_async_session", lambda self, **k: None)
    instance = agent.Agent()
    with pytest.raises(ValueError):
        asyncio.run(instance.start(channel_name="", agent_uid=1, user_uid=2))
    with pytest.raises(ValueError):
        asyncio.run(instance.start(channel_name="c", agent_uid=0, user_uid=2))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"channel_name": "c" * 65, "agent_uid": 1, "user_uid": 2},
        {"channel_name": "\u00e9" * 33, "agent_uid": 1, "user_uid": 2},  # 66 UTF-8 bytes
        {"channel_name": "c", "agent_uid": 2147483648, "user_uid": 2},
        {"channel_name": "c", "agent_uid": 1, "user_uid": 2147483648},
    ],
)
def test_start_rejects_values_beyond_ga_rtc_limits(fake_env, monkeypatch, kwargs):
    agent = _fresh_agent_module()
    from agora_agent.agentkit import Agent as AgoraAgent

    created = []
    monkeypatch.setattr(AgoraAgent, "create_async_session", lambda self, **k: created.append(k))
    with pytest.raises(ValueError):
        asyncio.run(agent.Agent().start(**kwargs))
    assert created == []


def test_start_accepts_ga_rtc_limits(fake_env, monkeypatch):
    agent = _fresh_agent_module()
    from agora_agent.agentkit import Agent as AgoraAgent

    created = []

    class FakeSession:
        async def start(self):
            return "session-max"

    def create(self, **kwargs):
        created.append(kwargs)
        return FakeSession()

    monkeypatch.setattr(AgoraAgent, "create_async_session", create)
    result = asyncio.run(
        agent.Agent().start(channel_name="c" * 64, agent_uid=2147483647, user_uid=2147483647)
    )
    assert result["agent_id"] == "session-max"
    assert created[0]["agent_uid"] == "2147483647"
    assert created[0]["remote_uids"] == ["2147483647"]


def test_stop_uses_active_session_then_falls_back(fake_env, monkeypatch):
    agent = _fresh_agent_module()

    class FakeSession:
        def __init__(self):
            self.stopped = False

        async def start(self):
            return "session-xyz"

        async def stop(self):
            self.stopped = True

    session = FakeSession()
    from agora_agent.agentkit import Agent as AgoraAgent

    monkeypatch.setattr(AgoraAgent, "create_async_session", lambda self, **k: session)
    instance = agent.Agent()

    fallback_calls = []

    async def fake_session_stop(*, agent_session_id):
        fallback_calls.append(agent_session_id)
        return {}

    monkeypatch.setattr(instance.client.sessions, "stop", fake_session_stop)

    asyncio.run(instance.start(channel_name="ch", agent_uid=111, user_uid=222))
    asyncio.run(instance.stop("session-xyz"))
    assert session.stopped is True
    assert fallback_calls == []

    asyncio.run(instance.stop("unknown-id"))
    assert fallback_calls == ["unknown-id"]


@pytest.mark.parametrize(
    "status_code, body",
    [(404, {"reason": "TaskNotFound"}), (409, {"reason": "TaskNotRunning"}), (409, {"reason": "TaskConflict"})],
)
def test_stop_treats_finished_session_as_success(fake_env, monkeypatch, status_code, body):
    agent = _fresh_agent_module()
    from agora_agent.core.api_error import ApiError

    instance = agent.Agent()

    async def fake_session_stop(*, agent_session_id):
        raise ApiError(status_code=status_code, headers={}, body=body)

    monkeypatch.setattr(instance.client.sessions, "stop", fake_session_stop)
    asyncio.run(instance.stop("session-gone"))


@pytest.mark.parametrize(
    "status_code, reason",
    [(404, "TaskNotFound"), (409, "TaskNotRunning"), (409, "TaskConflict")],
)
def test_stop_treats_finished_v3_session_as_success(fake_env, monkeypatch, status_code, reason):
    """The real SDK transport raises V3ApiError for GA error bodies ({detail, reason})."""
    import httpx

    agent = _fresh_agent_module()
    requests = []

    async def send(self, request, **kwargs):
        requests.append((request.method, request.url.path, request.content))
        return httpx.Response(
            status_code,
            json={"detail": "Session is not running.", "reason": reason},
            headers={"Agora-Request-Id": "req-1"},
            request=request,
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    asyncio.run(agent.Agent().stop("session-gone"))
    (method, path, content), = requests
    assert method == "POST" and path.endswith("/sessions/session-gone:stop")
    assert content == b""  # :stop is bodyless


def test_stop_propagates_unexpected_v3_conflict(fake_env, monkeypatch):
    import httpx
    from agora_agent.v3 import V3ApiError

    agent = _fresh_agent_module()

    async def send(self, request, **kwargs):
        return httpx.Response(
            409, json={"detail": "Conflict.", "reason": "SomethingElse"}, request=request
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with pytest.raises(V3ApiError) as raised:
        asyncio.run(agent.Agent().stop("session-x"))
    assert raised.value.status_code == 409
    assert raised.value.reason == "SomethingElse"


def test_stop_active_session_accepts_stopping_status(fake_env, monkeypatch):
    """A GA `:stop` may return `stopping`; the quickstart treats it as accepted."""
    import json
    import httpx

    agent = _fresh_agent_module()
    requests = []

    async def send(self, request, **kwargs):
        path = request.url.path.split("/" + fake_env["AGORA_APP_ID"])[-1]
        requests.append((request.method, path))
        if path == "/sessions/ephemeral":
            return httpx.Response(201, json={
                "agent_session_id": "session-id", "status": "starting", "create_ts": 1,
                "stop_ts": None, "failure": None,
            }, request=request)
        return httpx.Response(200, json={
            "agent_session_id": "session-id", "status": "stopping", "create_ts": 1,
            "start_ts": 2, "stop_ts": None, "failure": None,
        }, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    instance = agent.Agent()
    asyncio.run(instance.start("ch", 111, 222))
    asyncio.run(instance.stop("session-id"))
    assert requests == [("POST", "/sessions/ephemeral"), ("POST", "/sessions/session-id:stop")]
    assert "session-id" not in instance._sessions


def test_stop_propagates_other_errors(fake_env, monkeypatch):
    agent = _fresh_agent_module()
    from agora_agent.core.api_error import ApiError

    instance = agent.Agent()

    async def fake_session_stop(*, agent_session_id):
        raise ApiError(status_code=500, headers={}, body={"reason": "InternalError"})

    monkeypatch.setattr(instance.client.sessions, "stop", fake_session_stop)
    with pytest.raises(ApiError):
        asyncio.run(instance.stop("session-x"))
