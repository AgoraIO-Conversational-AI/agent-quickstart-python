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


def test_start_wires_managed_openai_and_returns_shape(fake_env, monkeypatch):
    agent = _fresh_agent_module()
    captured = {}

    class FakeSession:
        async def start(self):
            return "test-agent-id"

        async def stop(self):
            captured["stopped"] = True

    def fake_create_async_ephemeral_session(self, **kwargs):
        captured["llm"] = self.llm
        captured["channel"] = kwargs.get("channel")
        captured["remote_uids"] = kwargs.get("remote_uids")
        captured["kwargs"] = kwargs
        captured["agent"] = self
        return FakeSession()

    from agora_agent.agentkit import Agent as AgoraAgent

    monkeypatch.setattr(AgoraAgent, "create_async_ephemeral_session", fake_create_async_ephemeral_session)

    instance = agent.Agent()
    result = asyncio.run(instance.start(channel_name="ch", agent_uid=111, user_uid=222))

    assert result == {
        "agent_id": "test-agent-id",
        "channel_name": "ch",
        "status": "started",
    }
    # The LLM stage is the managed OpenAI vendor (gpt-4o-mini), NOT CustomLLM.
    assert captured["llm"]["url"] == "https://api.openai.com/v1/chat/completions"
    assert captured["llm"]["params"]["model"] == "gpt-4o-mini"
    assert captured["llm"]["style"] == "openai"
    assert captured["llm"]["vendor"] == "openai"  # SDK v3 always emits the vendor key
    assert captured["channel"] == "ch"
    assert captured["remote_uids"] == ["222"]
    assert captured["kwargs"]["audio_scenario"] == "chorus"
    # v3 rejects the legacy RTM/data-channel switches; the agent must not set them.
    assert captured["agent"].advanced_features is None
    assert captured["agent"].parameters is None


def test_start_validates_arguments(fake_env, monkeypatch):
    agent = _fresh_agent_module()
    from agora_agent.agentkit import Agent as AgoraAgent

    monkeypatch.setattr(AgoraAgent, "create_async_ephemeral_session", lambda self, **k: None)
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

    monkeypatch.setattr(AgoraAgent, "create_async_ephemeral_session", lambda self, **k: session)
    instance = agent.Agent()

    fallback_calls = []

    async def fake_session_stop(*, agent_session_id):
        fallback_calls.append(agent_session_id)
        return {}

    monkeypatch.setattr(instance.client.v3.sessions, "stop", fake_session_stop)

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

    monkeypatch.setattr(instance.client.v3.sessions, "stop", fake_session_stop)
    asyncio.run(instance.stop("session-gone"))


def test_stop_propagates_other_errors(fake_env, monkeypatch):
    agent = _fresh_agent_module()
    from agora_agent.core.api_error import ApiError

    instance = agent.Agent()

    async def fake_session_stop(*, agent_session_id):
        raise ApiError(status_code=500, headers={}, body={"reason": "InternalError"})

    monkeypatch.setattr(instance.client.v3.sessions, "stop", fake_session_stop)
    with pytest.raises(ApiError):
        asyncio.run(instance.stop("session-x"))
