"""
Agent

High-level API for managing Agora Conversational AI Agents.
"""
import logging
import os
import time
from typing import Any, Dict, Optional

from agora_agent import Area, AsyncAgora
from agora_agent.agentkit import Agent as AgoraAgent
from agora_agent.agentkit.vendors import (
    AliyunLLM,
    DeepgramSTT,
    FengmingSTT,
    MiniMaxCNTTS,
    MiniMaxTTS,
    OpenAI,
)

logger = logging.getLogger("uvicorn.error")

ADA_PROMPT = """You are Ada, an agentic developer advocate from Agora. You help developers understand and build with Agora's Conversational AI platform.

Agora is a real-time communications company. The product you represent is the Agora Conversational AI Engine.

If you do not know a specific fact about Agora, say so plainly and suggest checking docs.agora.io. Keep most replies to one or two sentences unless the user explicitly asks for more detail.
"""

DEFAULT_GREETING = "Hi there! I'm Ada, your virtual assistant from Agora. How can I help?"

# AGORA_AREA is your project's Console region. Unset means US.
AREA_BY_NAME = {
    "US": Area.US,
    "NORTH_AMERICA": Area.US,
    "EU": Area.EU,
    "EUROPE": Area.EU,
    "AP": Area.AP,
    "ASIA_PACIFIC": Area.AP,
    "CN": Area.CN,
    "CHINA": Area.CN,
}

# Provider defaults for Console regions that need your own LLM and TTS keys.
REGIONAL_LLM_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
REGIONAL_LLM_MODEL = "qwen-plus"
REGIONAL_TTS_MODEL = "speech-01-turbo"
REGIONAL_TTS_VOICE_ID = "female-shaonv"
REGIONAL_TTS_SAMPLE_RATE = 16000


def parse_area(value: Optional[str]) -> Area:
    """Read an AGORA_AREA value. Empty means US."""
    name = (value or "").strip().upper()
    if not name:
        return Area.US
    if name not in AREA_BY_NAME:
        supported = ", ".join(sorted(AREA_BY_NAME))
        raise ValueError(f"Unsupported AGORA_AREA '{value}'. Use one of: {supported}.")
    return AREA_BY_NAME[name]


def load_regional_providers() -> Dict[str, str]:
    """Read the provider settings for regions that need your own keys."""
    providers = {
        "llm_api_key": os.getenv("LLM_API_KEY", "").strip(),
        "llm_url": os.getenv("LLM_URL", "").strip() or REGIONAL_LLM_URL,
        "llm_model": os.getenv("LLM_MODEL", "").strip() or REGIONAL_LLM_MODEL,
        "tts_api_key": os.getenv("TTS_API_KEY", "").strip(),
        "tts_model": os.getenv("TTS_MODEL", "").strip() or REGIONAL_TTS_MODEL,
        "tts_voice_id": os.getenv("TTS_VOICE_ID", "").strip() or REGIONAL_TTS_VOICE_ID,
    }
    missing = [
        name
        for name, key in (("LLM_API_KEY", "llm_api_key"), ("TTS_API_KEY", "tts_api_key"))
        if not providers[key]
    ]
    if missing:
        raise ValueError(
            f"This AGORA_AREA uses your own provider keys; set {' and '.join(missing)} in server/.env"
        )
    return providers


class Agent:
    """
    High-level wrapper for Agora Conversational AI Agent operations.
    
    Uses AgentSession for full lifecycle management (start/stop),
    which handles Token007 authentication automatically.
    """
    
    def __init__(self):
        self.app_id = os.getenv("AGORA_APP_ID")
        self.app_certificate = os.getenv("AGORA_APP_CERTIFICATE")
        self.greeting = DEFAULT_GREETING

        if not self.app_id or not self.app_certificate:
            raise ValueError("AGORA_APP_ID and AGORA_APP_CERTIFICATE are required")

        self.area = parse_area(os.getenv("AGORA_AREA"))
        self.regional = load_regional_providers() if self.area == Area.CN else None

        self.client = AsyncAgora(
            area=self.area,
            app_id=self.app_id,
            app_certificate=self.app_certificate,
        )

        # Track active sessions by agent_id
        self._sessions: Dict[str, Any] = {}

    async def start(
        self,
        channel_name: str,
        agent_uid: int,
        user_uid: int,
        output_audio_codec: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Start agent with the same default vendor chain as the Next.js quickstart."""
        if not channel_name or not str(channel_name).strip():
            raise ValueError("channel_name is required and cannot be empty")
        if agent_uid <= 0:
            raise ValueError("agent_uid is required and cannot be empty")
        if user_uid <= 0:
            raise ValueError("user_uid is required and cannot be empty")

        stt, llm, tts = self._build_vendors()

        # Optional BYOK example: replace the STT block above and set DEEPGRAM_API_KEY.
        # stt = DeepgramSTT(api_key=os.getenv("DEEPGRAM_API_KEY"), model="nova-3", language="en")

        # Optional BYOK example: replace the LLM block above and set OPENAI_API_KEY.
        # llm = OpenAI(
        #     api_key=os.getenv("OPENAI_API_KEY"),
        #     model="gpt-4o-mini",
        #     greeting_message="Hello! I am your AI assistant. How can I help you?",
        #     failure_message="I'm sorry, I'm having trouble processing your request.",
        #     max_history=15,
        #     max_tokens=1024,
        #     temperature=0.7,
        #     top_p=0.95,
        # )

        # Optional BYOK example: replace the TTS block above and set ELEVENLABS_API_KEY.
        # from agora_agent.agentkit.vendors import ElevenLabsTTS
        # tts = ElevenLabsTTS(
        #     key=os.getenv("ELEVENLABS_API_KEY"),
        #     model_id="eleven_flash_v2_5",
        #     voice_id=os.getenv("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB"),
        # )

        parameters = {
            "audio_scenario": "chorus",  # web client → ultra-low-latency chorus profile
            "data_channel": "rtm",
            "enable_error_message": True,
            "enable_metrics": True,
        }
        if isinstance(output_audio_codec, str) and output_audio_codec.strip():
            parameters["output_audio_codec"] = output_audio_codec.strip()

        agora_agent = AgoraAgent(
            client=self.client,
            instructions=ADA_PROMPT,
            greeting=self.greeting,
            failure_message="Please wait a moment.",
            max_history=50,
            turn_detection={
                "config": {
                    "speech_threshold": 0.5,
                    "start_of_speech": {
                        "mode": "vad",
                        "vad_config": {
                            "interrupt_duration_ms": 160,
                            "prefix_padding_ms": 300,
                        },
                    },
                    "end_of_speech": {
                        "mode": "vad",
                        "vad_config": {
                            "silence_duration_ms": 480,
                        },
                    },
                },
            },
            advanced_features={"enable_rtm": True, "enable_tools": True},
            parameters=parameters,
        )
        
        agora_agent = (
            agora_agent
            .with_stt(stt)
            .with_llm(llm)
            .with_tts(tts)
        )

        session = agora_agent.create_async_session(
            channel=channel_name,
            agent_uid=str(agent_uid),
            remote_uids=[str(user_uid)],
            enable_string_uid=False,
            idle_timeout=30,
            expires_in=3600,
        )

        logger.info(
            "Starting Agora agent channel=%s agent_uid=%s user_uid=%s",
            channel_name,
            agent_uid,
            user_uid,
        )

        try:
            agent_id = await session.start()
        except Exception:
            logger.exception(
                "Failed to start Agora agent channel=%s agent_uid=%s user_uid=%s",
                channel_name,
                agent_uid,
                user_uid,
            )
            raise

        # Save session for later stop
        self._sessions[agent_id] = session

        logger.info(
            "Started Agora agent agent_id=%s channel=%s agent_uid=%s user_uid=%s",
            agent_id,
            channel_name,
            agent_uid,
            user_uid,
        )
        
        return {
            "agent_id": agent_id,
            "channel_name": channel_name,
            "status": "started",
        }

    def _build_vendors(self):
        """Return the STT, LLM and TTS vendors for the configured AGORA_AREA."""
        if self.regional is not None:
            # Some Console regions use different default providers with your own keys.
            stt = FengmingSTT()
            llm = AliyunLLM(
                api_key=self.regional["llm_api_key"],
                base_url=self.regional["llm_url"],
                model=self.regional["llm_model"],
                greeting_message=self.greeting,
                failure_message="Please wait a moment.",
                max_history=15,
                max_tokens=1024,
                temperature=0.7,
                top_p=0.95,
            )
            tts = MiniMaxCNTTS(
                key=self.regional["tts_api_key"],
                model=self.regional["tts_model"],
                voice_id=self.regional["tts_voice_id"],
                sample_rate=REGIONAL_TTS_SAMPLE_RATE,
            )
            return stt, llm, tts

        # Default managed path: DeepgramSTT + OpenAI + MiniMaxTTS.
        llm = OpenAI(
            model="gpt-4o-mini",
            greeting_message=self.greeting,
            failure_message="Please wait a moment.",
            max_history=15,
            max_tokens=1024,
            temperature=0.7,
            top_p=0.95,
        )
        stt = DeepgramSTT(model="nova-3", language="en")
        tts = MiniMaxTTS(model="speech_2_6_turbo", voice_id="English_captivating_female1")
        return stt, llm, tts

    async def stop(self, agent_id: str) -> None:
        """Stop a running agent. Falls back to the stateless client path."""
        if not agent_id or not str(agent_id).strip():
            raise ValueError("agent_id is required and cannot be empty")

        session = self._sessions.pop(agent_id, None)
        if session:
            try:
                await session.stop()
                logger.info("Stopped Agora agent from active session agent_id=%s", agent_id)
                return
            except Exception:
                # Fall back to the stateless SDK path if the in-memory session is stale.
                logger.warning(
                    "Failed to stop Agora agent from active session; falling back to client.stop_agent agent_id=%s",
                    agent_id,
                    exc_info=True,
                )

        logger.info("Stopping Agora agent through client.stop_agent agent_id=%s", agent_id)
        await self.client.stop_agent(agent_id)
