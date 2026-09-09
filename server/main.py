import os
import sys
import uuid
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from livekit import api
from pydantic import BaseModel

load_dotenv()

# store.py and gcal.py are pure stdlib (sqlite3/json/dataclasses/urllib) so they import fine
# across the agent's Python 3.12 venv and this server's Python 3.9 venv — one schema, one set of
# queries, no duplicated database code between the two processes.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))
import agent_catalog  # noqa: E402
import gcal  # noqa: E402
import store  # noqa: E402

store.init_db()

LIVEKIT_URL = os.environ["LIVEKIT_URL"]
LIVEKIT_API_KEY = os.environ["LIVEKIT_API_KEY"]
LIVEKIT_API_SECRET = os.environ["LIVEKIT_API_SECRET"]

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/token")
def get_token(identity: str = "user", room: Optional[str] = None):
    # A fresh room per call, not a shared one — a stuck/duplicate-registered
    # agent worker can leave a shared room's dispatch state stale.
    room = room or f"call-{uuid.uuid4().hex[:12]}"
    token = (
        api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET)
        .with_identity(identity)
        .with_name(identity)
        .with_grants(api.VideoGrants(room_join=True, room=room))
        # The worker now registers with agent_name="dental-front-desk" (required so the PSTN SIP
        # dispatch rule can explicitly target it), which disables automatic/nameless dispatch
        # entirely. Browser-issued tokens must request the same agent explicitly or they'd join a
        # room with no agent ever dispatched into it.
        .with_room_config(
            api.RoomConfiguration(agents=[api.RoomAgentDispatch(agent_name="dental-front-desk")])
        )
        .to_jwt()
    )
    return {"token": token, "url": LIVEKIT_URL, "room": room}


@app.get("/api/conversations")
def api_list_conversations(needs_human: Optional[bool] = None, outcome: Optional[str] = None):
    return store.list_conversations(needs_human, outcome)


@app.get("/api/conversations/{conversation_id}")
def api_get_conversation(conversation_id: str):
    conv = store.get_conversation(conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    return conv


@app.get("/api/appointment-types")
def api_list_appointment_types():
    return store.list_appointment_types_full()


class AppointmentTypeUpdate(BaseModel):
    agent_may_book: bool


@app.put("/api/appointment-types/{code}")
def api_set_appointment_type(code: str, body: AppointmentTypeUpdate):
    store.set_appointment_type_bookable(code, body.agent_may_book)
    return {"ok": True}


@app.get("/api/agent-configs")
def api_list_agent_configs():
    return store.list_agent_configs()


class AgentConfigUpdate(BaseModel):
    instructions: str


@app.put("/api/agent-configs/{role}")
def api_publish_agent_config(role: str, body: AgentConfigUpdate):
    return store.publish_agent_config(role, body.instructions)


@app.get("/api/metrics")
def api_get_metrics():
    return store.get_metrics()


@app.get("/api/agent-catalog")
def api_get_agent_catalog():
    return agent_catalog.get_agent_catalog()


@app.get("/api/providers")
def api_list_providers():
    return store.list_providers()


class ProviderCreate(BaseModel):
    name: str
    credential: str  # "DDS" or "RDH" — must match an appointment_types.provider_class to be bookable
    specialization: str = ""
    email: str = ""


@app.post("/api/providers")
def api_create_provider(body: ProviderCreate):
    provider_id = store.create_provider(body.name, body.credential, body.specialization, body.email)
    return store.get_provider(provider_id)


class ProviderUpdate(BaseModel):
    name: Optional[str] = None
    credential: Optional[str] = None
    specialization: Optional[str] = None


@app.put("/api/providers/{provider_id}")
def api_update_provider(provider_id: int, body: ProviderUpdate):
    store.update_provider(provider_id, body.name, body.credential, body.specialization)
    return store.get_provider(provider_id)


@app.delete("/api/providers/{provider_id}")
def api_delete_provider(provider_id: int):
    store.delete_provider(provider_id)
    return {"ok": True}


class ProviderEmailUpdate(BaseModel):
    email: str


@app.put("/api/providers/{provider_id}/email")
def api_set_provider_email(provider_id: int, body: ProviderEmailUpdate):
    store.set_provider_email(provider_id, body.email)
    return {"ok": True}


@app.get("/api/providers/{provider_id}/google/connect")
def api_provider_connect_calendar(provider_id: int, request: Request):
    redirect_uri = str(request.base_url) + "oauth/google/callback"
    return RedirectResponse(gcal.get_authorization_url(provider_id, redirect_uri))


@app.get("/oauth/google/callback")
def oauth_google_callback(code: str, state: str, request: Request):
    provider_id = int(state)
    redirect_uri = str(request.base_url) + "oauth/google/callback"
    tokens = gcal.exchange_code_for_tokens(code, redirect_uri)
    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        # Google only returns a refresh_token on first consent (or with prompt=consent, which
        # get_authorization_url always sets) — if it's still missing, surface that clearly.
        return RedirectResponse(f"{str(request.base_url)}?calendar_error=no_refresh_token")
    store.save_provider_google_token(provider_id, refresh_token)
    return RedirectResponse(f"{str(request.base_url)}?calendar_connected={provider_id}")


@app.delete("/api/providers/{provider_id}/calendar")
def api_disconnect_provider_calendar(provider_id: int):
    store.disconnect_provider_calendar(provider_id)
    return {"ok": True}


@app.get("/api/providers/{provider_id}/appointments")
def api_list_provider_appointments(provider_id: int):
    return store.list_provider_appointments(provider_id)


class ProviderBlockCreate(BaseModel):
    kind: str  # "available" (extra open time) or "unavailable" (blocked off)
    start_at: str
    end_at: str
    reason: str = ""


@app.get("/api/providers/{provider_id}/blocks")
def api_list_provider_blocks(provider_id: int):
    return store.list_provider_blocks(provider_id)


@app.post("/api/providers/{provider_id}/blocks")
def api_create_provider_block(provider_id: int, body: ProviderBlockCreate):
    if body.kind not in ("available", "unavailable"):
        raise HTTPException(status_code=422, detail="kind must be 'available' or 'unavailable'")
    block_id = store.create_provider_block(provider_id, body.kind, body.start_at, body.end_at, body.reason)
    return store.get_provider_block(block_id)


@app.delete("/api/providers/{provider_id}/blocks/{block_id}")
def api_delete_provider_block(provider_id: int, block_id: int):
    store.delete_provider_block(block_id)
    return {"ok": True}


# Bare-bones test client (no console needed), kept for quick debugging.
app.mount("/legacy", StaticFiles(directory="static", html=True), name="legacy")

# The real console (built via `npm run build` in console/) is served at "/". Mounted last so
# neither static mount shadows /token or /api/*. Falls back to the legacy client if the console
# hasn't been built yet (e.g. a fresh local checkout before running `npm install && npm run build`).
_console_dist = Path(__file__).resolve().parent.parent / "console" / "dist"
app.mount(
    "/",
    StaticFiles(directory=str(_console_dist if _console_dist.is_dir() else Path("static")), html=True),
    name="console",
)
