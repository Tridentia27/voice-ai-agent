import os
import sys
import uuid
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from livekit import api
from pydantic import BaseModel

load_dotenv()

# store.py is pure stdlib (sqlite3 + json + dataclasses) so it imports fine across the agent's
# Python 3.12 venv and this server's Python 3.9 venv — one schema, one set of queries, no
# duplicated database code between the two processes.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))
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
