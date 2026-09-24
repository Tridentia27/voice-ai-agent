# SquawkVoice Dental (prototype)

An AI dental front-desk voice agent — answers real phone calls, books appointments, texts a
provider for sign-off when a procedure needs one, hands off to a human with structured notes when
it can't help, and gives the practice a real-time console (dashboard, calendar, call history) to
run it from. Built on LiveKit Cloud + Anthropic Claude, with a local SQLite mock standing in for a
real PMS (Open Dental) — scoped down from the full product spec to what's honestly buildable with
a handful of vendors instead of a real practice-management-system integration.

## Stack

- **Transport**: LiveKit Cloud (WebRTC for browser test calls; real phone calls come in over a
  Twilio number routed through a LiveKit SIP trunk + dispatch rule)
- **VAD**: Silero (bundled, runs locally in the agent worker)
- **Turn detection**: LiveKit's turn-detector plugin — predicts end-of-turn from meaning +
  acoustics rather than a fixed silence delay
- **STT**: Deepgram Nova-3, via [LiveKit Inference](https://docs.livekit.io/agents/models/stt/) —
  no separate Deepgram account/key, billed through LiveKit Cloud
- **LLM**: Claude (Haiku), via the Anthropic API directly (not available through LiveKit
  Inference, needs its own key) — prompt caching on, non-strict tool schemas (the live agent's
  full tool set is too large for Anthropic's strict-schema mode)
- **TTS**: Inworld TTS-2, via [LiveKit Inference](https://docs.livekit.io/agents/models/tts/) — no
  separate account/key, billed through LiveKit Cloud
- **SMS**: Twilio — outbound only. Used for the provider tap-to-confirm booking flow and patient
  appointment confirmations; a provider's decision arrives as an HTTPS request to our own
  `/confirm/{code}` page, not by parsing an inbound SMS reply
- **Calendar sync**: Google Calendar OAuth, per provider — each dentist connects their own calendar
  once from the console; optional, the app works without it
- **Email**: SMTP (any relay) for patient confirmations — optional
- **PMS**: a local SQLite mock (`agent/store.py`) standing in for Open Dental — same tool
  contracts as the real PRD, swappable later
- **Server**: FastAPI — LiveKit tokens, the console's data API, Twilio SMS webhook, the
  tap-to-confirm booking pages, Google OAuth callback, and a background pass that tags every
  completed call with its CDT procedure codes
- **Console**: React + Vite + Tailwind, the operator UI

## Structure

```
agent/    LiveKit Agents worker: multi-agent handoff (+ Agent Studio custom agents), tools,
          triage, mock PMS, Twilio/Google Calendar/SMTP clients
server/   FastAPI: LiveKit tokens, console data API, Twilio webhook, tap-to-confirm pages,
          Google OAuth callback, post-call CDT code extraction
console/  React operator console: Dashboard, Calendar, Agents, Providers, Test Call
start.sh  Runs agent + server together in one process group (used locally in prod-mode and on Render)
```

## The agent architecture

Built-in agents, using LiveKit's native agent-handoff primitive (not a separate framework like
LangGraph — the live voice pipeline's own real-time turn-taking/interruption handling is the hard
part, and a graph library doesn't help with that):

- **FrontDeskAgent** — greets, gets the caller's name, FAQ, insurance/fees, runs triage, hands off
  to Scheduler once the caller wants to book/reschedule/cancel/check an appointment.
- **SchedulerAgent** — patient lookup/create (with returning-patient recognition), availability
  across every qualified provider, book/reschedule/cancel, request a human callback.
- **EmergencyTransferAgent** — reached only when triage returns EMERGENT. Deliberately has **zero**
  booking tools, so "no booking after an emergency" is a structural guarantee, not a runtime flag
  the model could talk its way around.
- **DynamicAgent** — console-defined agents from Agent Studio (see below): a prompt plus whichever
  webhook-backed skills and handoffs were wired to it, no hardcoded tools of its own.

Triage itself is a deterministic keyword-rule engine for EMERGENT (see `agent/triage.py`), with a
Claude fallback that can only return URGENT or ROUTINE — the architecture never lets the LLM decide
something is an emergency on its own.

## Booking, approval & handoff flows

- **Tap-to-confirm booking**: appointment types a provider must personally sign off on (crowns,
  extractions, scaling & root planing) get texted to that provider as a link the moment the agent
  would otherwise book them; the provider approves or declines from their own phone, and only then
  does a real appointment get created. This sidesteps ever needing to parse an inbound SMS reply.
- **Human handoff**: when the agent can't help (an LLM outage, a request it has no tool for, a
  caller who wants a person), it captures a callback number and a structured summary (why they
  called, what was being booked, for whom) and flags the call for staff — surfaced in the
  Dashboard's "Pending" section, not just buried in a call log.
- **Duplicate-patient protection**: a DB-level unique index on (name, date of birth) plus an
  application-level check — the same person can't get a second patient record from a race between
  two concurrent calls.
- **Post-call CDT code extraction**: after a call ends, a background pass (in the server process,
  never the live call) reads the transcript and tags every CDT procedure code that was booked,
  requested, or clearly discussed — beyond just the one code that was actually booked — against a
  fixed reference list. Informational only; never overrides the code chosen live during the call.

## Console screens

- **Dashboard** — calls answered, appointments booked, escalations, chair-time estimate, and a
  "why patients called" breakdown, all over a custom date range (today / 7 / 30 / 90 days / custom);
  a "Pending" worklist for callbacks and provider-confirmation-pending bookings; full call history
  with transcript, action trail, triage markers, and coded procedures.
- **Calendar** — day/week/month view laid out by provider ("operatory"), real appointments and
  pending provider-confirmations plotted at their actual times, open-chair-time/utilization, and a
  read-only view of which appointment types the agent can book directly vs. needs sign-off for.
- **Agents** — booking-rule toggles and prompt editor for the built-in agents, plus **Agent
  Studio**: define custom webhook-backed skills, wire them onto custom agents, and link handoffs
  between agents — all live, no restart needed.
- **Providers** — connect each dentist's Google Calendar, manage their schedule blocks (lunch,
  days off, extra clinics), and see/dismiss their pending approval requests.
- **Test Call** — talk to the agent live from the browser and watch the handoff happen in real time.

## Prerequisites

- Python 3.9+ (server) and Python 3.10+ (agent — LiveKit Agents needs `typing.TypeAlias`)
- Node 18+ (console)
- A [LiveKit Cloud](https://cloud.livekit.io) project — grab the project URL, API key, and API
  secret from the project settings. STT/TTS ride along on this account via LiveKit Inference — no
  separate signup needed. Real inbound phone calls also need a SIP trunk + dispatch rule configured
  in the LiveKit Cloud dashboard pointed at a Twilio number (one-time setup, not code in this repo).
- An [Anthropic](https://console.anthropic.com) API key, for the LLM.
- Optional, for real phone calls/SMS: a [Twilio](https://www.twilio.com) account with a phone
  number (`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`). Browser Test Call works
  without any of this.
- Optional, for provider calendar sync: a Google Cloud OAuth client
  (`GOOGLE_OAUTH_CLIENT_ID`/`GOOGLE_OAUTH_CLIENT_SECRET`) with the Calendar API enabled.
- Optional, for email confirmations: any SMTP relay (`SMTP_HOST`/`SMTP_PORT`/`SMTP_USERNAME`/
  `SMTP_PASSWORD`/`SMTP_FROM`).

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
cp .env.example .env   # fill in LIVEKIT_URL / API_KEY / API_SECRET (+ Twilio/Google/SMTP if testing those flows)
uvicorn main:app --reload --port 8000
```

The server imports `agent/store.py` (and `gcal.py`, `sms.py`, `email_notify.py`, `code_extraction.py`)
directly — the first four are pure stdlib so they import cleanly across both venvs; both processes
read and write the same SQLite database.

### 3. Console

```bash
cd console
npm install
npm run dev
```

Open `http://localhost:5173` — **Dashboard** is the landing screen; **Test Call** connects you to
the agent and shows the live transcript with which agent is handling each turn.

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
server to Render — they'd have no shared disk and the console would show empty data forever. So
instead, **both run as one Render service**, sharing one container's filesystem via `start.sh`.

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
2. Set the secret env vars when prompted: `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`,
   `ANTHROPIC_API_KEY`, and — if you want real phone/SMS, calendar sync, or email — the
   Twilio/Google/SMTP vars from Prerequisites above. `PUBLIC_BASE_URL` and `PRACTICE_PHONE_NUMBER`
   are already set as fixed values in `render.yaml`; update them if your domain or practice number
   changes.
3. Render gives you one URL that serves the console, the API, and hosts the agent worker.

`start.sh` runs `python agent.py start` (the production, non-hot-reload worker mode) and
`uvicorn main:app` in the same container, so they share `agent/squawkvoice.db`.

## Notes / known limitations

- Single location (Meridian Dental Brookline), mock PMS — no real Open Dental integration (a real
  integration needs a paid, always-running Open Dental instance behind a local eConnector bridge —
  not a simple hosted API, so it's deliberately out of scope for a demo).
- No auth on the console or the server's token endpoint — fine for a single-practice demo, not for
  a multi-tenant product.
- Twilio/Google Calendar/SMTP are all optional at the code level (each degrades gracefully if
  unconfigured) but are needed for, respectively: real phone calls & SMS, provider calendar sync,
  and email confirmations.
