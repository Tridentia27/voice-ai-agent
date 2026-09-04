# SquawkVoice Dental (prototype)

An AI dental front-desk voice agent, built on LiveKit Cloud + Anthropic Claude, with a real
operator console. Scoped down from the full product spec (see `Downloads/SquawkVoice Dental —
*.md` for the PRD/architecture/design docs this follows) to what's honestly buildable with two
vendors and a local mock PMS instead of a real Open Dental integration.

## Stack

- **Transport**: LiveKit Cloud (WebRTC)
- **VAD**: Silero (bundled, runs locally in the agent worker)
- **STT**: Deepgram Nova-3, via [LiveKit Inference](https://docs.livekit.io/agents/models/stt/) —
  no separate Deepgram account/key, billed through LiveKit Cloud
- **LLM**: Claude, via Anthropic API (not available through LiveKit Inference, needs its own key)
- **TTS**: Inworld TTS-2, via [LiveKit Inference](https://docs.livekit.io/agents/models/tts/) — no
  separate account/key, billed through LiveKit Cloud
- **PMS**: a local SQLite mock (`agent/store.py`) standing in for Open Dental — same tool
  contracts as the real PRD, swappable later
- **Server**: FastAPI — LiveKit tokens, the console's data API, serves the plain-HTML test client
- **Console**: React + Vite + Tailwind, the operator UI from the UX Design Spec

## Structure

```
agent/    LiveKit Agents worker: multi-agent handoff, tools, triage, mock PMS (deploys to LiveKit Cloud)
server/   FastAPI: LiveKit tokens + console data API + static test client (deploys to Render)
console/  React operator console: Inbox, Agents (booking rules + prompt editor), Test Call
```

## The agent architecture

Three agents, using LiveKit's native agent-handoff primitive (not a separate framework):

- **FrontDeskAgent** — greets, FAQ, insurance/fees, runs triage, hands off to Scheduler once the
  caller wants to book/reschedule/cancel/check an appointment.
- **SchedulerAgent** — patient lookup/create, availability, book/reschedule/cancel, list
  appointments.
- **EmergencyTransferAgent** — reached only when triage returns EMERGENT. Deliberately has **zero**
  booking tools, so "no booking after an emergency" is a structural guarantee, not a runtime flag
  the model could talk its way around.

Triage itself is a deterministic keyword-rule engine for EMERGENT (see `agent/triage.py`), with a
Claude fallback that can only return URGENT or ROUTINE — the architecture never lets the LLM decide
something is an emergency on its own.

## Prerequisites

- Python 3.9+ (server) and Python 3.10+ (agent — LiveKit Agents needs `typing.TypeAlias`)
- Node 18+ (console)
- A [LiveKit Cloud](https://cloud.livekit.io) project — grab the project URL, API key, and API
  secret from the project settings. STT/TTS ride along on this account via LiveKit Inference — no
  separate signup needed.
- An [Anthropic](https://console.anthropic.com) API key, for the LLM.

## Local development

Run all three pieces in separate terminals (or backgrounded).

### 1. Voice agent worker

```bash
cd agent
python3.12 -m venv .venv && source .venv/bin/activate   # needs 3.10+, see Prerequisites
pip install -r requirements.txt
cp .env.example .env   # fill in LIVEKIT_URL / API_KEY / API_SECRET and ANTHROPIC_API_KEY
python agent.py dev
```

### 2. Server (tokens + console API + test client)

```bash
cd server
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in LIVEKIT_URL / API_KEY / API_SECRET
uvicorn main:app --reload --port 8000
```

The server imports `agent/store.py` directly (it's pure stdlib, no cross-venv issues) so both
processes read and write the same SQLite database.

### 3. Console

```bash
cd console
npm install
npm run dev
```

Open `http://localhost:5173` — **Test Call** connects you to the agent and shows the live
transcript with which agent (Front Desk / Scheduler / Emergency Transfer) is handling each turn;
**Inbox** shows every past call with the full action trail and a raw-trace toggle; **Agents** lets
you toggle which appointment types the agent can book and edit its prompts, live, no restart
needed.

(There's also a bare-bones HTML test client at `http://localhost:8000` if you just want to check
the voice loop without the console.)

## Restarting cleanly

If you kill and restart the agent worker or server, **always verify by exact PID** that the old
process actually died (`ps aux | grep agent.py`) before starting a new one — `pkill -f` has proven
unreliable in this environment, and two workers registered against the same LiveKit project will
cause LiveKit to randomly dispatch calls to whichever one is free, including a stale one running old
code. This caused most of the "it's not working" debugging in this project's early sessions.

## Deploying so you can share a URL

### Agent worker → LiveKit Cloud

```bash
brew install livekit-cli   # installs the `lk` command
cd agent
lk cloud auth
lk agent create             # registers the agent, generates livekit.toml + a Dockerfile
lk agent update-secrets --secrets-file=.env   # uploads ANTHROPIC_API_KEY
lk agent status
lk agent logs
```

To ship a later code change: `lk agent deploy` from `agent/`. `livekit.toml` should be committed;
`.env` stays out of it (already gitignored).

### Server → Render

1. Push to GitHub, then in the [Render dashboard](https://dashboard.render.com), **New > Blueprint**
   pointed at this repo — it reads `render.yaml` at the repo root.
2. Set `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` when prompted.

### Console

Not deployed yet — it's a local dev tool for now. If it needs to be shared, the natural next step
is `npm run build` in `console/` and serving `console/dist` as static files from the same Render
service (or a separate static site), pointed at the deployed server's `/api`.

## Notes / known limitations

- Single location (Meridian Dental Brookline), mock PMS — no real Open Dental integration.
- No Twilio — browser is the only "phone." No SMS/email/chat channels.
- No auth on the console or the server's token endpoint.
- The Console screen's coverage ribbon (locations × hours) is intentionally not built — it's a
  multi-location comparison feature and there's only one location's worth of data to show.
