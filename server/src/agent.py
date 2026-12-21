"""
Agent

High-level API for managing Agora Conversational AI Agents.
"""
import logging
import os
from typing import Any, Dict

from agora_agent import Area, AsyncAgora
from agora_agent.core.api_error import ApiError
from agora_agent.agentkit import Agent as AgoraAgent
from agora_agent.agentkit.vendors import DeepgramSTT, MiniMaxTTS, OpenAI

logger = logging.getLogger("uvicorn.error")

ADA_PROMPT = """You are Ada, an agentic developer advocate from Agora. You help developers understand and build with Agora's Conversational AI platform.

Agora is a real-time communications company. The product you represent is the Agora Conversational AI Engine.

If you do not know a specific fact about Agora, say so plainly and suggest checking docs.agora.io. Keep most replies to one or two sentences unless the user explicitly asks for more detail.
"""

DEFAULT_GREETING = "Hi there! I'm Ada, your virtual assistant from Agora. How can I help?"

# Clause GA RTC transport limits: `transport.channel` is at most 64 bytes, and an
# integer `uid` / `subscribe_uids` entry is at most 2147483647 (signed 32-bit).
MAX_CHANNEL_NAME_BYTES = 64
MAX_RTC_UID = 2147483647


class Agent:
    """
    High-level wrapper for Agora Conversational AI Agent operations.

    Start ephemeral RTC sessions. The SDK signs the agent's RTC + RTM token and
    authenticates the REST calls from the App ID and App Certificate.
    """
    
    def __init__(self):
        self.app_id = os.getenv("AGORA_APP_ID")
        self.app_certificate = os.getenv("AGORA_APP_CERTIFICATE")

        if not self.app_id or not self.app_certificate:
            raise ValueError("AGORA_APP_ID and AGORA_APP_CERTIFICATE are required")

        self.client = AsyncAgora(
            area=Area.US,
            app_id=self.app_id,
            app_certificate=self.app_certificate,
        )

        # Track active sessions by session ID
        self._sessions: Dict[str, Any] = {}

    def configuration(self) -> AgoraAgent:
        # Default managed path: DeepgramSTT + OpenAI + MiniMaxTTS.
        llm = OpenAI(
            model="gpt-4o-mini",
            failure_message="Please wait a moment.",
            max_history=15,
            max_tokens=1024,
            temperature=0.7,
            top_p=0.95,
        )
        stt = DeepgramSTT(model="nova-3", language="en")
        tts = MiniMaxTTS(model="speech_2_6_turbo", voice_id="English_captivating_female1")

        return AgoraAgent(
            client=self.client,
            instructions=ADA_PROMPT,
            greeting=DEFAULT_GREETING,
            turn_detection={
                "speech_threshold": 0.5,
                "start_of_speech": {
                    "type": "vad",
                    "interrupt_duration_ms": 160,
                    "prefix_padding_ms": 300,
                },
                "end_of_speech": {"type": "vad", "silence_duration_ms": 480},
            },
        ).with_stt(stt).with_llm(llm).with_tts(tts)

    async def start(
        self,
        channel_name: str,
        agent_uid: int,
        user_uid: int,
    ) -> Dict[str, Any]:
        """Start agent with the same default vendor chain as the Next.js quickstart."""
        if not channel_name or not str(channel_name).strip():
            raise ValueError("channel_name is required and cannot be empty")
        if len(str(channel_name).encode("utf-8")) > MAX_CHANNEL_NAME_BYTES:
            raise ValueError(f"channel_name must be at most {MAX_CHANNEL_NAME_BYTES} bytes")
        if agent_uid <= 0:
            raise ValueError("agent_uid is required and cannot be empty")
        if user_uid <= 0:
            raise ValueError("user_uid is required and cannot be empty")
        if agent_uid > MAX_RTC_UID or user_uid > MAX_RTC_UID:
            raise ValueError(f"agent_uid and user_uid must be at most {MAX_RTC_UID}")

        session = self.configuration().create_async_session(
            channel=channel_name,
            agent_uid=str(agent_uid),
            remote_uids=[str(user_uid)],
            idle_timeout=30,
            max_duration=3600,  # hard stop after one hour (seconds)
            audio_scenario="chorus",  # web client → ultra-low-latency chorus profile
        )

        logger.info(
            "Starting Agora agent channel=%s agent_uid=%s user_uid=%s",
            channel_name,
            agent_uid,
            user_uid,
        )

        try:
            # start() returns the session ID (GA responds 201 with a Session), which /stopAgent needs.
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

    async def stop(self, agent_id: str) -> None:
        """Stop a running session. Falls back to the stateless session API."""
        if not agent_id or not str(agent_id).strip():
            raise ValueError("agent_id is required and cannot be empty")

        session = self._sessions.pop(agent_id, None)
        if session:
            try:
                # A GA stop can return `stopping`; the session then ends on its own.
                await session.stop()
                logger.info("Stopped Agora agent from active session agent_id=%s", agent_id)
                return
            except Exception:
                # Fall back to the stateless session API if the in-memory session is stale.
                logger.warning(
                    "Failed to stop Agora agent from active session; falling back to the session API agent_id=%s",
                    agent_id,
                    exc_info=True,
                )

        logger.info("Stopping Agora agent through the session API agent_id=%s", agent_id)
        try:
            await self.client.sessions.stop(agent_session_id=agent_id)
        except ApiError as error:
            if _already_stopped(error):
                logger.info("Agora agent already stopped agent_id=%s", agent_id)
                return
            raise


def _already_stopped(error: ApiError) -> bool:
    """404 TaskNotFound, or 409 TaskNotRunning / TaskConflict, means the session is gone or stopping.

    The SDK raises `V3ApiError` (an `ApiError` subclass) with a parsed `reason`;
    fall back to the JSON body for plain `ApiError` instances.
    """
    if error.status_code == 404:
        return True
    reason = getattr(error, "reason", None)
    if not reason and isinstance(error.body, dict):
        reason = error.body.get("reason")
    return error.status_code == 409 and reason in ("TaskNotRunning", "TaskConflict")

# Optional alternative in a separate async provisioning script, outside start():
# from agora_agent import AsyncSavedAgent
# app = Agent()
# saved = await app.configuration().save_async(name="Ada")  # Once. Store saved.id.
# Later, load the handle once at startup and reuse it for RTC sessions:
# handle = await AsyncSavedAgent.get(app.client, saved.id)
# session = handle.create_async_session(channel="demo", agent_uid="111", remote_uids=["222"])
# session_id = await session.start()
