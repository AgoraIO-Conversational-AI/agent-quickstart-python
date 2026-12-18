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


def test_save_and_start_both_rtc_modes(fake_env, monkeypatch, capsys):
    import json
    import httpx

    agent = _fresh_agent_module()
    requests = []

    async def send(self, request, **kwargs):
        path = request.url.path.split("/" + fake_env["AGORA_APP_ID"])[-1]
        requests.append((request.method, path, json.loads(request.content or "{}")))
        if path.startswith("/agents"):
            return httpx.Response(201 if request.method == "POST" else 200,
                json={"agent_id": "saved", "agent_name": "Ada"}, headers={"ETag": '"1"'}, request=request)
        return httpx.Response(200, json={
            "agent_session_id": "session-id", "create_ts": 1, "status": "RUNNING"
        }, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    asyncio.run(agent.save_agent())
    assert "AGORA_SAVED_AGENT_ID=saved" in capsys.readouterr().out
    for saved_id in ("", "saved"):
        monkeypatch.setenv("AGORA_SAVED_AGENT_ID", saved_id)
        result = asyncio.run(agent.Agent().start("ch", 111, 222))
        assert result == {"agent_id": "session-id", "channel_name": "ch", "status": "started"}

    assert [(method, path) for method, path, _ in requests] == [
        ("POST", "/agents"), ("POST", "/sessions/ephemeral"),
        ("GET", "/agents/saved"), ("POST", "/sessions"),
    ]
    config, inline, _, saved = [body for _, _, body in requests]
    assert {"advanced_features", "parameters"}.isdisjoint(inline["agent"])
    assert config == {"agent_name": "Ada", **inline["agent"]}
    assert config["greeting"] == {"mode": "text", "text": agent.DEFAULT_GREETING}
    assert config["instructions"] == agent.ADA_PROMPT
    pipeline = config["pipeline"]
    assert pipeline["llm"]["model"] == "gpt-4o-mini"
    assert pipeline["llm"]["vendor"] == "openai"
    assert pipeline["turn_detection"]["end_of_speech"]["type"] == "vad"
    for stage in ("asr", "llm", "tts"):
        assert pipeline[stage]["credential"] == {"mode": "managed"}
    assert saved["agent_id"] == "saved" and "agent" not in saved
    for body in (inline, saved):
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


def test_stop_propagates_other_errors(fake_env, monkeypatch):
    agent = _fresh_agent_module()
    from agora_agent.core.api_error import ApiError

    instance = agent.Agent()

    async def fake_session_stop(*, agent_session_id):
        raise ApiError(status_code=500, headers={}, body={"reason": "InternalError"})

    monkeypatch.setattr(instance.client.sessions, "stop", fake_session_stop)
    with pytest.raises(ApiError):
        asyncio.run(instance.stop("session-x"))
