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
agent/    LiveKit Agents worker: multi-agent handoff, tools, triage, mock PMS
server/   FastAPI: LiveKit tokens + console data API + static test client
console/  React operator console: Inbox, Agents (booking rules + prompt editor), Test Call
start.sh  Runs agent + server together in one process group (used locally in prod-mode and on Render)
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

The agent and server share one local SQLite file (mock PMS + call history + console data). If they
deployed to separate infrastructure — the agent to LiveKit Cloud's dedicated agent hosting, the
server to Render — they'd have no shared disk and the console would show an empty Inbox forever.
So instead, **both run as one Render service**, sharing one container's filesystem via `start.sh`.

The SQLite file lives on a **persistent disk** (`/var/data`, set via the `DATA_DIR` env var —
`agent/store.py` falls back to sitting next to itself if `DATA_DIR` is unset, which is what happens
locally), so it survives redeploys and restarts instead of resetting to seed data each time. Persistent
disks need a paid Render plan and only work with a single instance — both already true here.

Render's native Python runtime has no Node/npm to build the console there, so the console is built
**locally** and its output (`console/dist`) is committed to the repo as a plain static asset —
rebuild and re-commit it whenever `console/src` changes:

```bash
cd console && npm run build   # writes console/dist — commit it along with your source changes
```

Then, one-time setup:

1. Push to GitHub, then in the [Render dashboard](https://dashboard.render.com), **New > Blueprint**
   pointed at this repo — it reads `render.yaml` at the repo root (one service, `runtime: python`,
   `buildCommand` installs both `agent/requirements.txt` and `server/requirements.txt`,
   `startCommand: bash start.sh`).
2. Set `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, and `ANTHROPIC_API_KEY` when prompted.
3. Render gives you one URL that serves the console, the API, and hosts the agent worker.

`start.sh` runs `python agent.py start` (the production, non-hot-reload worker mode) and
`uvicorn main:app` in the same container, so they share `agent/squawkvoice.db`.

## Notes / known limitations

- Single location (Meridian Dental Brookline), mock PMS — no real Open Dental integration.
- No Twilio — browser is the only "phone." No SMS/email/chat channels.
- No auth on the console or the server's token endpoint.
- The Console screen's coverage ribbon (locations × hours) is intentionally not built — it's a
  multi-location comparison feature and there's only one location's worth of data to show.
