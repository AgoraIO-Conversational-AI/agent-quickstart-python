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

    def fake_create_async_session(self, **kwargs):
        captured["llm"] = self.llm
        captured["channel"] = kwargs.get("channel")
        captured["remote_uids"] = kwargs.get("remote_uids")
        return FakeSession()

    from agora_agent.agentkit import Agent as AgoraAgent

    monkeypatch.setattr(AgoraAgent, "create_async_session", fake_create_async_session)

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
    assert "vendor" not in captured["llm"]  # managed OpenAI has no custom vendor key
    assert captured["channel"] == "ch"
    assert captured["remote_uids"] == ["222"]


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
            return "agent-xyz"

        async def stop(self):
            self.stopped = True

    session = FakeSession()
    from agora_agent.agentkit import Agent as AgoraAgent

    monkeypatch.setattr(AgoraAgent, "create_async_session", lambda self, **k: session)
    instance = agent.Agent()

    fallback_calls = []

    async def fake_stop_agent(agent_id):
        fallback_calls.append(agent_id)

    monkeypatch.setattr(instance.client, "stop_agent", fake_stop_agent)

    asyncio.run(instance.start(channel_name="ch", agent_uid=111, user_uid=222))
    asyncio.run(instance.stop("agent-xyz"))
    assert session.stopped is True
    assert fallback_calls == []

    asyncio.run(instance.stop("unknown-id"))
    assert fallback_calls == ["unknown-id"]


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, "US"),
        ("", "US"),
        ("US", "US"),
        ("us", "US"),
        (" EU ", "EU"),
        ("ap", "AP"),
        ("CN", "CN"),
        ("cn", "CN"),
        ("NORTH_AMERICA", "US"),
        ("europe", "EU"),
        ("ASIA_PACIFIC", "AP"),
        ("CHINA", "CN"),
    ],
)
def test_parse_area(fake_env, value, expected):
    agent = _fresh_agent_module()
    from agora_agent import Area

    assert agent.parse_area(value) == getattr(Area, expected)


def test_parse_area_rejects_unknown_value(fake_env):
    agent = _fresh_agent_module()
    with pytest.raises(ValueError) as excinfo:
        agent.parse_area("MARS")
    message = str(excinfo.value)
    for name in ("MARS", "US", "EU", "AP", "CN"):
        assert name in message


def test_agent_rejects_unknown_area(fake_env, monkeypatch):
    monkeypatch.setenv("AGORA_AREA", "MARS")
    agent = _fresh_agent_module()
    with pytest.raises(ValueError, match="AGORA_AREA"):
        agent.Agent()


def test_agent_defaults_to_us(fake_env):
    agent = _fresh_agent_module()
    from agora_agent import Area

    instance = agent.Agent()
    assert instance.area == Area.US
    assert instance.regional is None


def test_regional_area_requires_provider_keys(fake_env, monkeypatch):
    monkeypatch.setenv("AGORA_AREA", "CN")
    agent = _fresh_agent_module()
    with pytest.raises(ValueError) as excinfo:
        agent.Agent()
    assert "LLM_API_KEY" in str(excinfo.value)
    assert "TTS_API_KEY" in str(excinfo.value)

    monkeypatch.setenv("LLM_API_KEY", "llm-key")
    with pytest.raises(ValueError) as excinfo:
        agent.Agent()
    assert "TTS_API_KEY" in str(excinfo.value)
    assert "LLM_API_KEY" not in str(excinfo.value)


def _capture_start(agent, monkeypatch):
    captured = {}

    class FakeSession:
        async def start(self):
            return "test-agent-id"

    def fake_create_async_session(self, **kwargs):
        captured["stt"] = self.stt
        captured["llm"] = self.llm
        captured["tts"] = self.tts
        return FakeSession()

    from agora_agent.agentkit import Agent as AgoraAgent

    monkeypatch.setattr(AgoraAgent, "create_async_session", fake_create_async_session)
    instance = agent.Agent()
    asyncio.run(instance.start(channel_name="ch", agent_uid=111, user_uid=222))
    return captured


def test_default_area_uses_managed_providers(fake_env, monkeypatch):
    agent = _fresh_agent_module()
    captured = _capture_start(agent, monkeypatch)

    assert captured["stt"]["vendor"] == "deepgram"
    assert captured["llm"]["params"]["model"] == "gpt-4o-mini"
    assert "api_key" not in captured["llm"]
    assert captured["tts"]["vendor"] == "minimax"


def test_regional_area_uses_regional_providers(fake_env, monkeypatch):
    monkeypatch.setenv("AGORA_AREA", "cn")
    monkeypatch.setenv("LLM_API_KEY", "llm-key")
    monkeypatch.setenv("TTS_API_KEY", "tts-key")
    agent = _fresh_agent_module()
    captured = _capture_start(agent, monkeypatch)

    assert captured["stt"] == {"vendor": "fengming"}
    assert captured["llm"]["vendor"] == "aliyun"
    assert captured["llm"]["api_key"] == "llm-key"
    assert captured["llm"]["url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    assert captured["llm"]["params"]["model"] == "qwen-plus"
    tts_params = captured["tts"]["params"]
    assert captured["tts"]["vendor"] == "minimax"
    assert tts_params["key"] == "tts-key"
    assert tts_params["model"] == "speech-01-turbo"
    assert tts_params["voice_setting"]["voice_id"] == "female-shaonv"
    assert tts_params["audio_setting"] == {"sample_rate": 16000}


def test_regional_area_honors_overrides(fake_env, monkeypatch):
    monkeypatch.setenv("AGORA_AREA", "CN")
    monkeypatch.setenv("LLM_API_KEY", "llm-key")
    monkeypatch.setenv("TTS_API_KEY", "tts-key")
    monkeypatch.setenv("LLM_URL", "https://llm.example.com/v1/chat/completions")
    monkeypatch.setenv("LLM_MODEL", "qwen-max")
    monkeypatch.setenv("TTS_MODEL", "speech-02-turbo")
    monkeypatch.setenv("TTS_VOICE_ID", "male-qn-qingse")
    agent = _fresh_agent_module()
    captured = _capture_start(agent, monkeypatch)

    assert captured["llm"]["url"] == "https://llm.example.com/v1/chat/completions"
    assert captured["llm"]["params"]["model"] == "qwen-max"
    assert captured["tts"]["params"]["model"] == "speech-02-turbo"
    assert captured["tts"]["params"]["voice_setting"]["voice_id"] == "male-qn-qingse"
