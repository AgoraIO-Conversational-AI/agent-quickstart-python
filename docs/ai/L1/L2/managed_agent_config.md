# Managed Agent Config

> **When to Read This:** Load this document when you are changing the agent's prompt, voice, VAD behavior, model selection, session options, or wiring a bring-your-own-key (BYOK) provider on the Python side.

## Where It Lives

Use `Agent.configuration()` in `server/src/agent.py` for both ephemeral starts and the one-time `python3 server/src/agent.py save` command. When `AGORA_SAVED_AGENT_ID` is set, the backend loads the remote agent using `await AsyncSavedAgent.get(client, saved_id)`. Both paths call `create_async_session`, then await `session.start()`. Saving BYOK providers requires secret references.

## Editing Each Surface

### Change the prompt

Edit the `ADA_PROMPT` string constant at the top of `agent.py`. Keep it concise — long prompts amplify LLM latency.

### Change the greeting

Change `DEFAULT_GREETING` in `server/src/agent.py`.

### Change VAD

Edit the `turn_detection` dict on `AgoraAgent`. Put `start_of_speech` and `end_of_speech` directly under `turn_detection`. Each VAD block has `type="vad"` and its own timing fields.

- `speech_threshold` — VAD activation sensitivity (0.0–1.0). Lower values trigger on quieter audio.
- `interrupt_duration_ms` — minimum user speech before the agent yields. Lower = more responsive interruptions.
- `prefix_padding_ms` — audio captured before VAD triggers; raise if early phonemes are clipped.
- `silence_duration_ms` — silence after speech before VAD ends the turn. Raise for slow speakers.

### Swap STT / LLM / TTS

Replace the corresponding constructor:

```python
.with_stt(DeepgramSTT(model="...", language="...", api_key=os.environ.get("DEEPGRAM_API_KEY")))
.with_llm(OpenAI(model="...", api_key=os.environ.get("OPENAI_API_KEY"), base_url=os.environ.get("OPENAI_BASE_URL")))
.with_tts(MiniMaxTTS(model="...", voice_id="...", api_key=os.environ.get("MINIMAX_API_KEY")))
```

For a BYOK provider, document the new env var in `server/.env.example`.

### Session-Level Tuning

- `idle_timeout` (seconds) — drop to 15 for short demos.
- `max_duration` (seconds) — hard stop for the session; currently one hour, matching `token_expire` in `get_config`.
- `audio_scenario` — `"chorus"` for the web client's low-latency profile. In v3 this is a session argument, not a `parameters` entry.
- `agent_uid` — the UID the agent occupies in the channel; must match the value the browser expects.

Do not pass `expires_in` (the ephemeral path rejects it) or add `advanced_features` / `parameters` (`enable_rtm`, `enable_tools`, `data_channel`, `enable_error_message`, `enable_metrics`), which v3 rejects. RTM is the only data channel in v3 and is always on (server-selected); transcripts and agent state arrive over RTM. Agent metrics and error events are not delivered in this preview. There is no field for an output audio codec.

## Async Lifetime

`Agent` is constructed once at module import (`agent = Agent()` in `server.py`). Every request reuses the same instance. `Agent.start` returns the new session metadata; `Agent.stop(agent_id)` ends the corresponding session.

Do not hold per-request state on `Agent`. If you need correlation, use the returned `agent_id` and pass it through subsequent calls.

## Response Contract

`startAgent` returns:

```json
{
  "code": 0,
  "msg": "success",
  "data": {
    "agent_id": "string",
    "channel_name": "string",
    "status": "started"
  }
}
```

The client stores `agent_id` in `agoraData` and later passes it to `/api/stopAgent`.

`agent_id` is the v3 session ID returned by `session.start()`; the field name is unchanged for wire compatibility.

Stop is idempotent: `Agent.stop` tries `session.stop()` on the in-memory session first, and falls back to `self.client.sessions.stop(agent_session_id=agent_id)` if the session is not in memory or the in-memory stop fails. A 404, or a 409 with reason `TaskNotRunning` or `TaskConflict`, is treated as already stopped; other errors propagate. Interrupt, speak, and think are not available on these sessions.

## Verification

`bun run verify:backend` runs `py_compile` so syntax errors surface, but it does not exercise behavior. `bun run verify:local:fastapi` runs the FastAPI app with `FakeAgent` patched in to ensure routes match expected shapes without touching the real Agora cloud.

After editing `agent.py`, run:

```bash
bun run verify:backend
bun run verify:local:fastapi
bun run verify:web:api
```

## Failure Modes

| Symptom                                                | Cause                                                                  |
| ------------------------------------------------------ | ---------------------------------------------------------------------- |
| Routes return `500 Service not properly configured`    | Missing `AGORA_APP_ID` or `AGORA_APP_CERTIFICATE`; `Agent()` raises `ValueError` at import and `agent` stays `None`. |
| `400` from `/startAgent` on a valid request            | `Agent.start` raised `ValueError` — usually missing UID fields.         |
| Agent joins but never speaks                           | TTS BYOK key missing or wrong `voice_id`.                                |
| Agent state stuck in `IDLE`                            | RTM not logged in or not subscribed yet (RTM is always on in v3; there is no `enable_rtm` switch). |
| Transcript fragments arrive but no metrics             | Expected: agent metrics and error events are not delivered on v3 preview sessions. |
| `/startAgent` returns `500` with a validation error from Agora | A rejected legacy field (`advanced_features`, `parameters`, `expires_in`) was added back, or the client is not using `Area.US`. |
| Import error on `from agora_agent.agentkit import ...` | SDK version mismatch; `pip install -r server/requirements.txt`.          |

## See Also

- [Back to Architecture](../02_architecture.md)
- [Back to Workflows](../05_workflows.md)
- [Session Lifecycle](session_lifecycle.md)
