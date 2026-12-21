# Agora Studio API demo — React + Python

Run the commands below from `platform/`. For the browser voice agent, see the [RTC quickstart](../README.md).

A standalone web application for managing Agora Conversational AI v3
resources and testing outbound voice agents.

> `server/pyproject.toml` pins the `agora-agents` SDK to a commit. Replace the
> pin with `agora-agents==3.0.0b1`, the v3 beta, once it is published.

The frontend is React 19 with Vite, TypeScript, Tailwind CSS, and
TanStack Router. The backend is Python 3.11+ with FastAPI and the
`agora-agents` SDK. The two
run as separate development processes and as one server-hosted application in
production.

The demo supports:

- Creating, updating, and deleting stored v3 agents.
- Managing secret sets and SIP-trunk phone numbers.
- Placing one-off outbound test calls (telephony sessions).
- Creating, pausing, resuming, and canceling campaigns.
- Polling session state and viewing session history and post-call `analysis`
  (agent `variables` with `extract: true`; this replaces v2 transcript summaries).
- Local authentication bypass and production-ready Agora SSO sessions.

Agora is the application data store. The browser holds only unsaved UI state;
it does not persist agents, secrets, sessions, or campaigns locally.

## Architecture

```text
Browser
  │
  │ relative /api requests
  ▼
React + Vite + TanStack Router
  │
  │ Vite proxy in development
  ▼
Python + FastAPI server
  ├─► agora-agents SDK (v3)  agents, secrets, numbers, sessions, campaigns
  ├─► Agora console API       projects (/dev/v1, hand-rolled Basic auth client)
  └─► Agora SSO               optional production authentication
```

Agora customer credentials and SSO secrets remain on the server. Provider
secrets entered in the UI pass through the authenticated server to v3 secret
sets; values are write-only and are not persisted by this app.

## Requirements

- Python 3.11 or newer and Git to install the SDK from source.
- Node.js 20 or newer.
- pnpm 11 when using the manual frontend commands.
- Bun for the one-command install and development scripts.
- An Agora App ID.
- An Agora Customer ID and Customer Secret.

Bun is optional if you use the manual server and client commands documented
below.

## Quick start

From this project directory, create the local environment file:

```bash
cp env.example .env
```

Set the required values:

```dotenv
APP_ENV=development
AUTH_MODE=bypass

AGORA_APP_ID=
AGORA_CUSTOMER_ID=
AGORA_CUSTOMER_SECRET=
```

Install both server and frontend dependencies:

```bash
bun run install
```

This command:

1. Installs the frontend packages.
2. Creates `.venv` with Python 3.12 or Python 3.11.
3. Installs the FastAPI server and its development/test dependencies.

Start both development processes:

```bash
bun run dev
```

The launcher prints the selected URLs. It prefers:

- Frontend: `http://localhost:3000`
- Backend: `http://127.0.0.1:8000`

Open the printed frontend URL.

## Manual setup

Use this path when Bun is unavailable or when you want to run each process
directly.

Create the Python environment and install the server:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e 'server[dev]'
```

Python 3.11 can be used in place of Python 3.12.

Install the frontend:

```bash
cd client
pnpm install --frozen-lockfile
cd ..
```

Start FastAPI:

```bash
.venv/bin/uvicorn app.main:app \
  --app-dir server \
  --reload \
  --host localhost \
  --port 8000
```

In another terminal, start Vite:

```bash
cd client
pnpm dev
```

Vite proxies relative `/api` requests to `http://127.0.0.1:8000`.

## Development ports

The launcher checks both IPv4 and IPv6. In bypass mode, it selects the next
available frontend and backend ports when preferred ports are occupied. Set
different preferred starting ports with:

```bash
FRONTEND_PORT=3001 BACKEND_PORT=8001 bun run dev
```

In SSO mode, the frontend must use the exact port registered in
`AGORA_SSO_REDIRECT_URI`. The launcher fails clearly if that port is occupied
instead of selecting an invalid OAuth callback URL.

## Verify a local run

Check the API using the backend URL printed by the launcher:

```bash
curl http://127.0.0.1:8000/api/health
```

Expected response:

```json
{"status":"ok"}
```

Then use the browser UI to:

1. Select an Agora project, or create one for a Moveo customer.
2. Load, create, or duplicate a v3 agent. Duplicate fetches the source
   configuration and opens it as an unsaved create form.
3. Store provider API keys in a v3 secret set.
4. Register or select a SIP-trunk phone number.
5. Place an outbound test call.
6. Verify session status, analysis, history, and campaign workflows.

## Configuration

The server and launcher load `.env` from the project root. The committed
`env.example` contains the normal application settings; the table below also
lists optional launcher overrides.

| Variable | Required | Purpose |
| --- | --- | --- |
| `APP_ENV` | No | `development` or `production`; defaults to `development` |
| `AUTH_MODE` | No | `bypass` or `sso`; defaults according to `APP_ENV` |
| `APP_PUBLIC_URL` | No | Browser-visible origin used for redirects |
| `ALLOW_BYPASS_IN_PRODUCTION` | No | Explicitly permits production bypass when set to `true` |
| `AGORA_APP_ID` | Yes | Initial/fallback Agora project before a server-signed project selection is stored |
| `AGORA_CUSTOMER_ID` | Yes | Server-side Basic authentication username (v3 SDK and console API) |
| `AGORA_CUSTOMER_SECRET` | Yes | Server-side Basic authentication password (v3 SDK and console API) |
| `AGORA_AGENTS_V3_BASE_URL` | No | v3 API origin read by the SDK; defaults to `https://agents.api.agora.io` |
| `AGORA_STUDIO_API_BASE` | No | Console projects API origin; defaults to `https://api.agora.io` |
| `AGORA_STUDIO_DEBUG` | No | Enables additional console API request logging |
| `SESSION_JWT_SECRET` | SSO only | Signs the local session cookie; minimum 32 characters |
| `AGORA_SSO_CLIENT_ID` | SSO only | Agora OAuth client identifier |
| `AGORA_SSO_CLIENT_SECRET` | SSO only | Agora OAuth client secret |
| `AGORA_SSO_REDIRECT_URI` | SSO only | Registered OAuth callback URL |
| `AGORA_SSO_BASE_URL` | No | Agora SSO origin |
| `AGORA_SSO_OPEN_API_BASE` | No | Agora customer-profile API base |
| `FRONTEND_PORT` | No | Preferred Vite development port |
| `BACKEND_PORT` | No | Preferred FastAPI development port |

Do not add secrets to Vite environment variables or expose them through the
client bundle.

## Authentication

### Local bypass

Local development defaults to:

```dotenv
APP_ENV=development
AUTH_MODE=bypass
```

Every request resolves to the synthetic `dev@local` identity. A session secret
is not required.

### Agora SSO

Configure:

```dotenv
AUTH_MODE=sso
SESSION_JWT_SECRET=use-a-random-value-at-least-32-characters
AGORA_SSO_CLIENT_ID=
AGORA_SSO_CLIENT_SECRET=
AGORA_SSO_REDIRECT_URI=http://localhost:3000/api/auth/agora/callback
```

After the OAuth exchange, the server creates an HS256 session JWT in an
HTTP-only, SameSite=Lax cookie. Production cookies are secure.

Production defaults to SSO. `AUTH_MODE=bypass` is ignored in production unless
`ALLOW_BYPASS_IN_PRODUCTION=true` is explicitly configured.

## Request flows

### v3 resource operations

1. The React client calls `/api/v3/{resource}[/{id}[/{action}]]`.
2. FastAPI verifies the local session or development bypass.
3. `server/app/v3.py` maps the request onto one SDK call
   (`client.<resource>.list|create|get|update|delete|<action>`) for the
   selected project App ID, using Customer ID/Secret Basic authentication.
4. PATCH on agents, numbers, and campaigns, and DELETE on secret sets, first
   read the current ETag and send it as `If-Match` (last write wins), so the UI
   never handles ETags.
5. The SDK's parsed JSON body is returned unchanged. Upstream errors return the
   upstream status with `{error, reason, requestId, details}`.
   Errors are mapped by the SDK's error category. Malformed input (unknown
   body fields, non-integer query values) and SDK validation errors are a 400
   without calling Agora; an unreachable API is a 502, an API timeout a 504, a
   2xx response that violates the API contract a 502, missing configuration a
   500 with its message, and unexpected failures a generic 500 that is logged
   server-side.

Resources: `agents`, `secrets` (id = set name), `numbers`, `campaigns`
(actions `pause`, `resume`, `cancel`), and `sessions` (read-only plus `stop`,
`speak`, `interrupt`, and `inject`).
List routes pass through only `limit`, `cursor`, `order`, and for sessions
`status`, `channel`, `started_after`, `started_before` (for campaigns `status`).

### Agent editor

- Updating an agent sends only the settings you changed. Settings the editor
  does not show, such as tools, MCP servers and turn detection, stay as they
  are. Choosing Agora managed for a provider clears its saved endpoint.
- An agent with a realtime (speech-to-speech) pipeline stays realtime when you
  change its name or prompt. Changing its ASR, LLM or TTS settings switches it
  to a cascaded pipeline.
- Your own key is sent as a secret reference under the name that provider uses,
  for example `key` for Microsoft or `api_subscription_key` for Sarvam TTS.
- **Generic HTTP** TTS connects any OpenAI-compatible speech service. It needs
  an `https://` endpoint and your own key. Everything else is optional, and the
  sample rate defaults to 24000. The endpoint is stored in `pipeline.tts.url`, not in `params`.
- **Agora managed** credentials are offered only where Agora provides them: ARES
  and Deepgram ASR, OpenAI LLM, and Cartesia, Fish Audio, MiniMax and OpenAI
  `tts-1` TTS. Other providers need your own key, stored as a secret.
- **Amazon Transcribe and Amazon Polly** need two secrets, the access key ID and
  the secret access key, plus an AWS region.
- **Microsoft** ASR and TTS need your Azure region. **MiniMax** needs your group
  ID when you use your own key.
- The SDKs save the LLM model as `pipeline.llm.model`, and this editor saves it in
  `pipeline.llm.params.model`. The editor reads both and changes the one the agent
  already uses.
- **Changing to a provider with your own key** can take two updates: the agent
  moves to an Agora managed provider for a moment, then to the one you chose. If
  the second update fails, the form tells you so that you can fix it and save
  again.
- Copying a realtime agent makes a cascaded agent with default settings, because
  its provider key cannot be read back. The form warns you about this.
- **ARES** speech recognition accepts up to 128 optional keywords, sent in
  `pipeline.asr.params.keywords`. ARES always stays Agora managed.
- Creating a secret set or a campaign sends an `Idempotency-Key` header, so a
  request that is sent twice creates one resource.
- Campaign recipients can be E.164 numbers or SIP usernames of up to 30
  characters. Test calls need an E.164 number.

### Outbound test call

1. The browser posts `to`, `agentId` (v3 agent UUID), and `phoneNumberId`
   (v3 number UUID) to `/api/call`.
2. The server calls `client.sessions.start` using Customer ID and Customer
   Secret. Telephony uses the registered number UUID in `from` and the E.164
   destination in `to`. No RTC channel, UID, or RTC token is needed. The idle
   timeout is 120 seconds and the maximum duration is 300 seconds.
3. The agent hangs up by itself when the caller says goodbye. The **Hang up when
   the caller says goodbye** checkbox, on by default, sets
   `transport.call_policy.end_call.on_user_request`. Campaigns have the same
   checkbox and setting. It applies to phone calls only.
4. The browser polls `/api/v3/sessions/{agentSessionId}`, which calls
   `client.sessions.get` with the returned `agent_session_id`. A successful
   start confirms session creation. The recipient may still be ringing.

The call panel can also steer a running session. **Speak** makes the agent say
a line of up to 512 UTF-8 bytes once it has finished talking, and works with
cascaded agents only. **Interrupt** stops the current reply without ending the
session. **End session** stops the session. The `inject` route sends one user
message to the agent. It has no button in the UI. `interrupt` takes no body,
and the bodies of `speak` and `inject` are checked before Agora is called.

## Server routes

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness check |
| `GET` | `/api/session/me` | Current authentication state and identity |
| `GET` | `/api/auth/agora/start` | Begin SSO or redirect in bypass mode |
| `GET` | `/api/auth/agora/callback` | Complete Agora OAuth |
| `GET`, `POST` | `/api/auth/agora/logout` | Clear the local session |
| `GET`, `POST`, `PUT` | `/api/projects` | List, create, and select Agora projects |
| `GET`, `POST` | `/api/v3/{resource}` | List or create (`sessions`: list only) |
| `GET`, `PATCH`, `DELETE` | `/api/v3/{resource}/{id}` | Retrieve, update, delete (`sessions`: retrieve only) |
| `POST` | `/api/v3/campaigns/{id}/{pause,resume,cancel}` | Campaign actions |
| `POST` | `/api/v3/sessions/{id}/stop` | Stop a running session |
| `POST` | `/api/v3/sessions/{id}/{speak,interrupt,inject}` | Speak a line, stop the current reply, or send a user message |
| `POST` | `/api/call` | Place a one-off outbound test call |

The browser calls the local `/api/v3/sessions/{id}/stop` route. The SDK sends a bodyless `POST /sessions/{agent_session_id}:stop` to Agora. Use the runtime session ID. A `stopping` result is pending, so retrieve the session to confirm completion.

Unknown API mutations return JSON `404` responses. Unknown API GET requests
return JSON `405` responses. They are never handled by the SPA fallback.

## Project map

```text
.
├── client/
│   ├── src/App.tsx                         page state and top-level workflow
│   ├── src/router.tsx                      TanStack Router route tree
│   ├── src/components/agent-studio-panel.tsx
│   ├── src/components/studio-call-panel.tsx
│   ├── src/components/studio-call-history.tsx
│   ├── src/components/v3-api.ts               /api/v3 fetch + pagination helpers
│   └── vite.config.ts                      /api development proxy
├── scripts/
│   ├── dev.py                              dual-process development launcher
│   └── install.sh                          frontend + Python installation
├── server/
│   ├── app/main.py                         routes, handlers, SPA serving
│   ├── app/config.py                       environment configuration
│   ├── app/auth.py                         JWT and cookie sessions
│   ├── app/sso.py                          OAuth and customer profile lookup
│   ├── app/v3.py                           v3 SDK client, route table, error mapping
│   ├── app/studio.py                       console projects HTTP client
│   ├── tests/test_app.py                   route and HTTP-boundary tests
│   └── pyproject.toml                      dependencies and test configuration
├── env.example
└── package.json
```

## Guidance for contributors and coding agents

- Keep the frontend-to-server API contract stable. The UI uses relative
  `/api` URLs in development and production.
- Keep Agora customer credentials, SSO secrets, and the session
  signing secret on the server. Treat submitted provider secrets as sensitive
  pass-through data.
- Add new v3 resources to the route table in `app/v3.py`; do not create an
  unrestricted forward proxy. Request bodies may not set `appid`,
  `request_options`, or conditional/idempotency headers.
- Preserve upstream status codes and JSON bodies returned by the SDK.
- Validate outbound call input before starting a session.
- Keep `agentSessionId` nullable and default missing call status to `starting`; compare statuses in any case.
- Register API routes before the SPA fallback. Unknown `/api/*` paths must
  return JSON, not `index.html`.
- Use bounded timeouts for every external request.
- Mock external HTTP clients in tests (the SDK accepts an `httpx_client` with a
  mock transport). Do not require live Agora credentials for the unit suite.
- When changing UI behavior, run both Python and frontend validation.

## Tests and validation

Run the server tests:

```bash
.venv/bin/python -m pytest -q server/tests
```

Run the full local validation:

```bash
.venv/bin/python -m pytest -q server/tests
cd client
pnpm typecheck
pnpm test    # needs Bun
pnpm build
```

The tests mock external HTTP boundaries and verify routing, method handling,
Basic authorization, ETag handling, request validation, and upstream
failure details. They do not place a live phone call or perform a live SSO
exchange.

## Production build

Build the React client:

```bash
cd client
pnpm build
cd ..
```

Run FastAPI with production configuration:

```bash
APP_ENV=production \
APP_PUBLIC_URL=https://your-app.example \
.venv/bin/uvicorn app.main:app \
  --app-dir server \
  --host 0.0.0.0 \
  --port 8000
```

When `client/dist` exists, FastAPI serves the built frontend and preserves deep
links such as `/studio/agent/{agentId}`.

## Troubleshooting

### Port already in use

In bypass mode, the launcher automatically selects the next available port.
Inspect a port manually with:

```bash
lsof -nP -iTCP:3000 -sTCP:LISTEN
```

### Virtual environment is missing

Run:

```bash
bun run install
```

### v3 API returns `401` or `403`

Verify `AGORA_CUSTOMER_ID`, `AGORA_CUSTOMER_SECRET`, and `AGORA_APP_ID`, and
that Conversational AI is enabled for the project. These are server-side values
and are different from provider API keys stored in v3 secret sets.

### SSO callback fails

Verify that the browser origin and port exactly match
`AGORA_SSO_REDIRECT_URI`, and confirm that `SESSION_JWT_SECRET` is at least 32
characters.

## Security checklist

- Keep `.env` local; commit only `env.example`.
- Use SSO in production.
- Use a random session secret of at least 32 characters.
- Keep customer credentials and SSO secrets server-side.
- Never log provider secrets submitted through the credential workflow.
- Serve production traffic over HTTPS.
- Review the v3 route table before exposing additional endpoints.
