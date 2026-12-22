# Agora Agent Service

Agora Conversational AI Agent service built with FastAPI.

## Quick Start

For the V3 backend, start from the `main` branch. The `v2` branch uses the V2 SDK.

Use the repo-root [README.md](../README.md) for the normal full-stack local flow. This document is for working on the Python backend module directly.

Recommended from the repo root.

Repo setup:

```bash
bun run setup
```

Setup preserves a configured `server/.env` and copies a legacy `server/.env.local` when needed. The completion message reflects the credential state. Setup and `doctor:local` replace an untouched example file with configured legacy credentials.

Agora credentials:

```bash
agora quickstart env write .
```

Run the app:

```bash
bun run dev
```

This assumes the Agora CLI is installed and logged in. The command uses the project selected in your Agora CLI context, which is usually your default account project.

If you are not using the Agora CLI, create the env file manually and fill in your project values:

```bash
cp server/.env.example server/.env
```

From `server/`:

### 1. Configure Environment

Backend-only Agora CLI env write:

```bash
agora quickstart env write ..
```

Manual fallback:

```bash
cp .env.example .env
```

`.env.example` is the reference template. If you are not using the Agora CLI, edit `.env` and fill in your Agora credentials:
- `AGORA_APP_ID` - Your Agora App ID (Required)
- `AGORA_APP_CERTIFICATE` - Your Agora App Certificate (Required)
- Agora managed provider access should be enabled for this project

If you still need to authenticate with the CLI:

```bash
agora login
```

To select a specific existing project before writing env values:

```bash
agora project use <project-id-or-name>
agora quickstart env write ..
```

To create a new project instead of using your default project:

```bash
agora project create my-first-voice-agent --feature rtc --feature convoai
agora project use my-first-voice-agent
agora quickstart env write ..
```

**Note**: The service uses Token007 authentication generated from `AGORA_APP_ID` and `AGORA_APP_CERTIFICATE`. Third-party vendor keys are not required in this default managed setup. The current default chain matches the Next.js quickstart: `DeepgramSTT` (`nova-3`) + `OpenAI` (`gpt-4o-mini`) + `MiniMaxTTS` (`speech-2.6-turbo` / `English_captivating_female1`). The FastAPI sample now uses `AsyncAgora` so the request path matches the local Agora guidance for async frameworks.

The server uses `agora-agents==3.0.0b1`, the v3 beta, from `server/requirements.txt`. Each RTC session sends the managed agent configuration inline.

RTC sessions are ephemeral. The browser's `agent_id` identifies the running session for stopping calls. See the commented example in `server/src/agent.py` for optional one-time agent provisioning and reuse.

### 2. Install Dependencies

**Option A: Using Virtual Environment (Recommended)**
```bash
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

**Option B: Global Installation (Not Recommended)**
```bash
pip install -r requirements.txt
```

### 3. Start Service

```bash
# If using virtual environment, make sure it's activated first
python src/server.py
```

The service will start on port 8000 (or the port specified in `.env`).

## How This Fits The Repo

- Full-stack local development: run `bun run dev` from the repo root. The browser still calls Next `/api/*`, and Next rewrites those requests to this FastAPI service.
- Module-local backend work: use the commands in this README when you only need to run or inspect the Python service itself.
- Deployment: this Python service is required because the web app only forwards API requests through `AGENT_BACKEND_URL`.

### 4. Test API

```bash
# Test config generation
curl http://localhost:8000/get_config

# Test agent start
curl -X POST http://localhost:8000/startAgent \
  -H "Content-Type: application/json" \
  -d '{"channelName": "test_channel", "rtcUid": 123456, "userUid": 789012}'

# Test agent stop (use agent_id from start response; it is the v3 session ID)
curl -X POST http://localhost:8000/stopAgent \
  -H "Content-Type: application/json" \
  -d '{"agentId": "your_agent_id"}'
```

## API Endpoints

- `GET /get_config` - Generate connection configuration
- `POST /startAgent` - Start an agent
- `POST /stopAgent` - Stop an agent

`/get_config` issues one-hour RTC + RTM client tokens with `generate_client_token`. They carry no ConvoAI service, so they cannot call the Conversational AI REST API; ConvoAI-service credentials stay server-side in the SDK. The web client renews both before expiry, matching the reference Next.js session model.

The v3 API limits channel names to 64 bytes and integer UIDs to `2147483647`. `/get_config` and `/startAgent` return `400` for anything larger.

`/startAgent` takes `channelName`, `rtcUid`, and `userUid`; the session sets `idle_timeout=30`, `max_duration=3600`, and `audio_scenario="chorus"`. RTM is the only data channel in v3 and is always on, so transcripts and agent state arrive over RTM; agent metrics and error events are not delivered on v3 sessions. `/stopAgent` stops the session through the SDK and treats a session that has already ended as success. Any other failure is logged and returned.

The repo-level `bun run verify:local:fastapi` check exercises this FastAPI app through the Next proxy path, but it swaps in a fake agent implementation so route wiring can be verified without depending on a live agent start.

## Requirements

- Python >= 3.10
- Dependencies listed in `requirements.txt`

## SDK

This project uses `agora-agents` (import `agora_agent`):
- Package: `agora_agent`
- Agent builder: `agora_agent.agentkit.Agent` with fluent `.with_llm()` / `.with_tts()` / `.with_stt()` API
- Default vendors: `DeepgramSTT`, `OpenAI`, `MiniMaxTTS` from `agora_agent.agentkit.vendors`
- Optional BYOK examples in `src/agent.py`: `DeepgramSTT`, `OpenAI(api_key=...)`, `ElevenLabsTTS`
- Session: `Agent.create_async_session(...)`; stop with `session.stop()`, or `client.stop_agent(agent_id)` for a session this process did not start
- Token: `agora_agent.generate_client_token` (RTC + RTM only)
