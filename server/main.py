import asyncio
import base64
import logging
import os
import re
import sqlite3
import sys
import uuid
from datetime import date as _date
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from livekit import api
from pydantic import BaseModel

load_dotenv()

logger = logging.getLogger(__name__)

# store.py, gcal.py and sms.py are pure stdlib (sqlite3/json/dataclasses/urllib) so they import
# fine across the agent's Python 3.12 venv and this server's Python 3.9 venv — one schema, one set
# of queries, no duplicated database code between the two processes. code_extraction.py isn't pure
# stdlib (it needs the raw anthropic SDK) but still lives here rather than in agent/ — it only ever
# runs after a call has ended, so it belongs in the server process, not the live call's.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))
import agent_catalog  # noqa: E402
import email_notify  # noqa: E402
import gcal  # noqa: E402
import sms  # noqa: E402
import store  # noqa: E402
import code_extraction  # noqa: E402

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


@app.middleware("http")
async def _no_cache_html_shell(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/":
        # index.html references a content-hashed JS/CSS bundle whose filename changes on every
        # console rebuild — the old bundle files get deleted from the repo each time, so a stale
        # cached shell pointing at a filename that no longer exists would silently break the whole
        # console (blank page, or a page stuck on whatever JS last loaded successfully) until a
        # hard refresh. Force every navigation to revalidate the shell; the hashed asset files
        # under /assets/ are unaffected and remain cacheable since their name itself changes.
        response.headers["Cache-Control"] = "no-cache"
    return response


CODE_EXTRACTION_POLL_SECONDS = 20


async def _code_extraction_loop():
    """Picks up ended calls and runs the post-call CDT-code extraction pass on them, a few at a
    time. Lives in the server process (not the agent's) specifically so a slow or failing Anthropic
    call here can never affect a live conversation — this only ever looks at calls that have
    already ended."""
    while True:
        try:
            for conv in store.list_conversations_pending_code_extraction(limit=3):
                try:
                    await code_extraction.extract_and_save(conv["id"])
                except Exception:
                    logger.exception("code extraction loop failed on conversation %s", conv["id"])
        except Exception:
            logger.exception("code extraction loop failed to list pending conversations")
        await asyncio.sleep(CODE_EXTRACTION_POLL_SECONDS)


@app.on_event("startup")
async def _start_code_extraction_loop():
    asyncio.create_task(_code_extraction_loop())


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


@app.put("/api/conversations/{conversation_id}/resolve")
def api_resolve_conversation(conversation_id: str):
    conv = store.get_conversation(conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    store.mark_conversation_resolved(conversation_id)
    return store.get_conversation(conversation_id)


@app.get("/api/dashboard")
def api_get_dashboard(date_from: Optional[str] = None, date_to: Optional[str] = None, date: Optional[str] = None):
    # date_from/date_to default to "today" in the practice's own timezone, not the server's
    # (Render runs in UTC) — matches every other "what day is it" decision in this app (see
    # practice_now()). `date` is kept as an alias for a single-day query for backward compat.
    if date_from:
        start = _date.fromisoformat(date_from)
        end = _date.fromisoformat(date_to) if date_to else start
    elif date:
        start = end = _date.fromisoformat(date)
    else:
        start = end = store.practice_today()
    return store.get_dashboard_metrics(start, end)


@app.get("/api/calendar")
def api_get_calendar(date: Optional[str] = None):
    day = _date.fromisoformat(date) if date else store.practice_today()
    return store.get_calendar_day(day)


@app.get("/api/calendar/summary")
def api_get_calendar_summary(date_from: str, date_to: str):
    return store.get_calendar_summary(_date.fromisoformat(date_from), _date.fromisoformat(date_to))


class AttendanceUpdate(BaseModel):
    attended: bool


@app.get("/api/appointments/pending-attendance")
def api_list_pending_attendance(within_days: int = 14):
    return store.list_appointments_pending_attendance(within_days)


@app.put("/api/appointments/{appointment_id}/attendance")
def api_mark_attendance(appointment_id: int, body: AttendanceUpdate):
    if store.get_appointment(appointment_id) is None:
        raise HTTPException(status_code=404, detail="appointment not found")
    store.mark_appointment_attendance(appointment_id, body.attended)
    return {"ok": True}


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


def _merged_agent_catalog() -> list:
    """Built-in agents (from code) plus any console-created custom agents/skills/handoffs layered
    on top — one list the Agent Studio UI can render without caring which half is which."""
    agents = [dict(a, skills=list(a["skills"]), handoffs=list(a["handoffs"])) for a in agent_catalog.get_agent_catalog()]
    by_id = {a["id"]: a for a in agents}

    for ca in store.list_custom_agents():
        entry = {
            "id": ca["id"],
            "name": ca["name"],
            "description": ca["description"],
            "entry_point": False,
            "instructions_role": None,
            "handoffs": [],
            "skills": [],
            "custom": True,
        }
        by_id[ca["id"]] = entry
        agents.append(entry)

    all_skills = {s["id"]: s for s in store.list_custom_skills(include_secrets=False)}
    for agent_id, skill_ids in store.list_all_skill_links().items():
        target = by_id.get(agent_id)
        if not target:
            continue
        for sid in skill_ids:
            skill = all_skills.get(sid)
            if not skill:
                continue
            target["skills"].append(
                {
                    "name": skill["name"],
                    "description": skill["description"],
                    "custom": True,
                    "skill_id": skill["id"],
                    "webhook_url": skill["webhook_url"],
                    "auth_type": skill["auth_type"],
                }
            )

    for h in store.list_all_handoff_links():
        target = by_id.get(h["from_agent_id"])
        if not target:
            continue
        target["handoffs"].append(
            {"to": h["to_agent_id"], "via": f"handoff_to_{h['to_agent_id']}", "condition": h["condition"], "custom": True}
        )

    return agents


@app.get("/api/agent-catalog")
def api_get_agent_catalog():
    return _merged_agent_catalog()


@app.get("/api/custom-skills")
def api_list_custom_skills():
    return store.list_custom_skills()


class CustomSkillParam(BaseModel):
    name: str
    description: str = ""
    required: bool = False


class CustomSkillCreate(BaseModel):
    name: str
    description: str
    webhook_url: str
    auth_type: str = "none"
    auth_username: str = ""
    auth_password: str = ""
    auth_token: str = ""
    params: list[CustomSkillParam] = []


@app.post("/api/custom-skills")
def api_create_custom_skill(body: CustomSkillCreate):
    if body.auth_type not in ("none", "basic", "bearer"):
        raise HTTPException(status_code=422, detail="auth_type must be 'none', 'basic', or 'bearer'")
    try:
        skill_id = store.create_custom_skill(
            body.name,
            body.description,
            body.webhook_url,
            body.auth_type,
            body.auth_username,
            body.auth_password,
            body.auth_token,
            [p.model_dump() for p in body.params],
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail=f"A skill named '{body.name}' already exists")
    return store.get_custom_skill(skill_id, include_secrets=False)


@app.delete("/api/custom-skills/{skill_id}")
def api_delete_custom_skill(skill_id: int):
    store.delete_custom_skill(skill_id)
    return {"ok": True}


@app.get("/api/custom-agents")
def api_list_custom_agents():
    return store.list_custom_agents()


class CustomAgentCreate(BaseModel):
    id: str
    name: str
    description: str
    instructions: str


@app.post("/api/custom-agents")
def api_create_custom_agent(body: CustomAgentCreate):
    slug = body.id.strip().lower().replace(" ", "_")
    if not slug:
        raise HTTPException(status_code=422, detail="id is required")
    if slug in store.BUILT_IN_AGENT_IDS:
        raise HTTPException(status_code=422, detail=f"'{slug}' is a built-in agent id and can't be reused")
    try:
        store.create_custom_agent(slug, body.name, body.description, body.instructions)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail=f"An agent with id '{slug}' already exists")
    return store.get_custom_agent(slug)


@app.delete("/api/custom-agents/{agent_id}")
def api_delete_custom_agent(agent_id: str):
    store.delete_custom_agent(agent_id)
    return {"ok": True}


class SkillLinkCreate(BaseModel):
    agent_id: str
    skill_id: int


@app.post("/api/agent-skill-links")
def api_link_skill(body: SkillLinkCreate):
    store.link_skill(body.agent_id, body.skill_id)
    return {"ok": True}


@app.delete("/api/agent-skill-links/{agent_id}/{skill_id}")
def api_unlink_skill(agent_id: str, skill_id: int):
    store.unlink_skill(agent_id, skill_id)
    return {"ok": True}


class HandoffLinkCreate(BaseModel):
    from_agent_id: str
    to_agent_id: str
    condition: str


@app.post("/api/agent-handoff-links")
def api_link_handoff(body: HandoffLinkCreate):
    store.link_handoff(body.from_agent_id, body.to_agent_id, body.condition)
    return {"ok": True}


@app.delete("/api/agent-handoff-links/{from_agent_id}/{to_agent_id}")
def api_unlink_handoff(from_agent_id: str, to_agent_id: str):
    store.unlink_handoff(from_agent_id, to_agent_id)
    return {"ok": True}


@app.get("/api/providers")
def api_list_providers():
    return store.list_providers()


@app.get("/api/admin/duplicate-patients")
def api_find_duplicate_patients():
    """Preview only — see what merge_duplicate_patients would do without doing it. Groups share
    the same name (case-insensitive), phone, and email; same-name-different-contact-info records
    are never included."""
    return store.find_duplicate_patients()


@app.post("/api/admin/merge-duplicate-patients")
def api_merge_duplicate_patients():
    return store.merge_duplicate_patients()


class ProviderCreate(BaseModel):
    name: str
    credential: str  # "DDS" or "RDH" — must match an appointment_types.provider_class to be bookable
    specialization: str = ""
    email: str = ""
    mobile_phone: str = ""


@app.post("/api/providers")
def api_create_provider(body: ProviderCreate):
    provider_id = store.create_provider(body.name, body.credential, body.specialization, body.email, body.mobile_phone)
    return store.get_provider(provider_id)


class ProviderUpdate(BaseModel):
    name: Optional[str] = None
    credential: Optional[str] = None
    specialization: Optional[str] = None
    mobile_phone: Optional[str] = None


@app.put("/api/providers/{provider_id}")
def api_update_provider(provider_id: int, body: ProviderUpdate):
    store.update_provider(provider_id, body.name, body.credential, body.specialization, body.mobile_phone)
    return store.get_provider(provider_id)


@app.delete("/api/providers/{provider_id}")
def api_delete_provider(provider_id: int):
    try:
        store.delete_provider(provider_id)
    except sqlite3.IntegrityError:
        raise HTTPException(
            status_code=409,
            detail="This provider has appointments, blocks, or pending SMS requests on file and can't be "
            "deleted. Cancel/resolve those first.",
        )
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


@app.get("/api/providers/{provider_id}/pending-requests")
def api_list_pending_requests(provider_id: int):
    return store.list_pending_requests_for_provider(provider_id)


@app.delete("/api/providers/{provider_id}/pending-requests/{request_id}")
def api_dismiss_pending_request(provider_id: int, request_id: int):
    # Manual escape hatch for a stale test/duplicate request — a provider can otherwise only have
    # one truly resolve via SMS reply, and multiple pending at once forces every bare "Yes"/"No"
    # reply to require a code (see the webhook) until something clears them out.
    store.resolve_pending_request(request_id, "expired")
    return {"ok": True}


def _fmt_when(iso: str) -> str:
    from datetime import datetime as _dt

    return _dt.fromisoformat(iso).strftime("%a %b %-d at %-I:%M %p")


def _safe_sms(to: str, body: str) -> None:
    """A reply text failing to send should never turn an already-successful booking/decline into
    a 500 for Twilio's webhook — same "notification failure is never fatal" rule as the Google
    Calendar add and the agent's own patient-confirmation text."""
    try:
        sms.send_sms(to, body)
    except sms.SmsSendError:
        pass


def _safe_email(to: str, subject: str, body: str) -> None:
    """Same "notification failure is never fatal" rule as _safe_sms, for the patient's email
    confirmation — a provider tapping Confirm/Decline should never 500 because SMTP hiccuped."""
    try:
        email_notify.send_email(to, subject, body)
    except email_notify.EmailSendError:
        pass


_SMS_REPLY_WITH_CODE_RE = re.compile(r"^\s*(yes|no)\s+(\d{3,6})\s*$", re.IGNORECASE)
_SMS_REPLY_BARE_RE = re.compile(r"^\s*(yes|no)\s*[.!]?\s*$", re.IGNORECASE)


def _twiml_empty() -> PlainTextResponse:
    return PlainTextResponse("<Response></Response>", media_type="application/xml")


def _apply_decision(pending: dict, provider: dict, decision: str) -> dict:
    """Resolves a pending request given a YES/NO decision — shared by both ways a provider can
    respond: the Twilio SMS webhook (if their carrier/account actually routes the reply back to
    us) and the tap-to-confirm link (a plain HTTPS request we fully control, added after the
    former proved unreliable on a shared Twilio account). Texts the patient the outcome either
    way; never touches the caller-facing message itself, since the two paths word that
    differently (an SMS reply vs. a web page)."""
    patient = store.get_patient(pending["patient_id"])
    patient_name = f"{patient['first_name']} {patient['last_name']}" if patient else "the patient"
    patient_mobile = patient.get("mobile_phone") if patient else None
    patient_email = patient.get("email") if patient else None

    if decision == "NO":
        store.resolve_pending_request(pending["id"], "declined")
        store.flag_needs_human(pending["conversation_id"])
        decline_msg = (
            "We weren't able to confirm that appointment time — someone from the practice will call "
            "you to find another slot."
        )
        if patient_mobile:
            _safe_sms(patient_mobile, decline_msg)
        if patient_email:
            _safe_email(patient_email, "About your appointment request — SquawkVoice Dental", decline_msg)
        return {"outcome": "declined", "patient_name": patient_name}

    try:
        result = store.book_appointment(
            pending["patient_id"],
            pending["slot_id"],
            pending["appt_type_code"],
            pending.get("note") or "",
            bypass_agent_gate=True,
            conversation_id=pending["conversation_id"],
        )
    except store.SlotTaken:
        store.resolve_pending_request(pending["id"], "slot_taken")
        store.flag_needs_human(pending["conversation_id"])
        taken_msg = "That time is no longer available — someone from the practice will call you to find another slot."
        if patient_mobile:
            _safe_sms(patient_mobile, taken_msg)
        if patient_email:
            _safe_email(patient_email, "About your appointment request — SquawkVoice Dental", taken_msg)
        return {"outcome": "slot_taken", "patient_name": patient_name}

    store.resolve_pending_request(pending["id"], "confirmed")
    if provider.get("google_refresh_token"):
        try:
            gcal.create_event(
                refresh_token=provider["google_refresh_token"],
                summary=f"{result['appt_type_name']} — {patient_name}",
                description=f"Booked via SquawkVoice Dental (provider-approved). Appointment #{result['appointment_id']}.",
                location="Meridian Dental Brookline",
                start_iso=result["start_at"],
                end_iso=result["end_at"],
            )
        except Exception:
            pass  # best-effort, same as the agent's own calendar-add path never blocks the booking
    when = _fmt_when(result["start_at"])
    confirm_msg = f"Your {result['appt_type_name']} appointment with {result['provider_name']} is confirmed for {when}."
    if patient_mobile:
        _safe_sms(patient_mobile, confirm_msg)
    if patient_email:
        _safe_email(patient_email, "Your appointment is confirmed — SquawkVoice Dental", confirm_msg)
    return {
        "outcome": "confirmed",
        "patient_name": patient_name,
        "appt_type_name": result["appt_type_name"],
        "provider_name": result["provider_name"],
        "when": when,
    }


@app.post("/webhooks/twilio/sms")
async def twilio_sms_webhook(request: Request):
    """A provider's reply to an SMS appointment-approval request. Kept working in case a given
    Twilio account/carrier does route the reply back to us, but the SMS itself now points at
    /confirm instead of asking for a reply — see _request_provider_approval in dental_agent.py."""
    form = await request.form()
    body = (form.get("Body") or "").strip()
    from_number = form.get("From") or ""

    with_code = _SMS_REPLY_WITH_CODE_RE.match(body)
    if with_code:
        decision, short_code = with_code.group(1).upper(), with_code.group(2)
        pending = store.get_pending_request_by_code(short_code)
        if pending is None:
            return _twiml_empty()
        provider = store.get_provider(pending["provider_id"])
        if not provider or provider.get("mobile_phone") != from_number:
            # Not from the number this request was actually sent to — ignore rather than let
            # anyone who learns a short_code confirm someone else's appointment.
            return _twiml_empty()
    else:
        bare = _SMS_REPLY_BARE_RE.match(body)
        if not bare:
            return _twiml_empty()
        decision = bare.group(1).upper()
        # A bare "Yes"/"No" with no code — the common, expected reply — only works when it's
        # unambiguous which request it's about, since a provider could have more than one pending
        # at once. Resolve by the replying number, not a code, in that single-pending case.
        provider = store.get_provider_by_mobile_phone(from_number)
        if not provider:
            return _twiml_empty()
        candidates = [
            r for r in store.list_pending_requests_for_provider(provider["id"]) if r["status"] == "pending"
        ]
        if not candidates:
            return _twiml_empty()
        if len(candidates) > 1:
            _safe_sms(
                from_number,
                "You have more than one pending request — reply with the code from the specific "
                "text, e.g. \"YES 1234\".",
            )
            return _twiml_empty()
        pending = candidates[0]
        short_code = pending["short_code"]

    if pending["status"] != "pending":
        _safe_sms(from_number, f"Request {short_code} is no longer pending — no action taken.")
        return _twiml_empty()

    outcome = _apply_decision(pending, provider, decision)
    if outcome["outcome"] == "declined":
        _safe_sms(from_number, f"Got it — request {short_code} declined.")
    elif outcome["outcome"] == "slot_taken":
        _safe_sms(from_number, f"That slot's been taken since we asked — please call the practice about {outcome['patient_name']}.")
    else:
        _safe_sms(from_number, f"Booked — {outcome['patient_name']}, {outcome['appt_type_name']}, {outcome['when']}.")
    return _twiml_empty()


_CONFIRM_PAGE_STYLE = """
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
         max-width: 420px; margin: 60px auto; padding: 0 24px; color: #1a2421; line-height: 1.5;
         text-align: center; }
  .card { border: 1px solid #E1E6E3; border-radius: 14px; padding: 28px 24px; }
  h1 { font-size: 1.25rem; margin: 0 0 6px; }
  .detail { color: #5B6B65; font-size: 0.95rem; margin-bottom: 22px; }
  form { display: inline-block; width: 100%; }
  button { width: 100%; font-size: 1rem; font-weight: 600; padding: 14px; border-radius: 10px;
           border: none; margin-top: 10px; cursor: pointer; }
  .confirm { background: #0F6D5C; color: #fff; }
  .decline { background: #F3F0EE; color: #6b4038; border: 1px solid #E8CFCC; }
  .result { font-size: 1.05rem; margin-top: 4px; }
"""


def _confirm_page(body_html: str) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SquawkVoice Dental</title><style>{_CONFIRM_PAGE_STYLE}</style></head>
<body><div class="card">{body_html}</div></body></html>""")


def _pending_summary(pending: dict) -> tuple[str, str, str]:
    appt_type = store.get_appointment_type(pending["appt_type_code"])
    patient = store.get_patient(pending["patient_id"])
    patient_name = f"{patient['first_name']} {patient['last_name']}" if patient else "A patient"
    _, start_at, _end_at = store.parse_slot_id(pending["slot_id"], pending["appt_type_code"])
    when = _fmt_when(start_at.isoformat())
    appt_name = appt_type["name"] if appt_type else pending["appt_type_code"]
    return patient_name, appt_name, when


@app.get("/confirm/{short_code}", response_class=HTMLResponse)
def confirm_page(short_code: str):
    pending = store.get_pending_request_by_code(short_code)
    if pending is None:
        return _confirm_page("<h1>Link not found</h1><p class='detail'>This confirmation link isn't valid.</p>")
    if pending["status"] != "pending":
        return _confirm_page(f"<h1>Already handled</h1><p class='detail'>This request is already <b>{pending['status']}</b> — no action needed.</p>")

    patient_name, appt_name, when = _pending_summary(pending)
    return _confirm_page(f"""
        <h1>{appt_name}</h1>
        <p class="detail">{patient_name} — {when}</p>
        <form method="post" action="/confirm/{short_code}">
          <input type="hidden" name="decision" value="YES">
          <button type="submit" class="confirm">Confirm appointment</button>
        </form>
        <form method="post" action="/confirm/{short_code}">
          <input type="hidden" name="decision" value="NO">
          <button type="submit" class="decline">Decline</button>
        </form>
    """)


@app.post("/confirm/{short_code}", response_class=HTMLResponse)
async def confirm_submit(short_code: str, request: Request):
    form = await request.form()
    decision = (form.get("decision") or "").strip().upper()
    if decision not in ("YES", "NO"):
        return _confirm_page("<h1>Invalid request</h1>")

    pending = store.get_pending_request_by_code(short_code)
    if pending is None:
        return _confirm_page("<h1>Link not found</h1><p class='detail'>This confirmation link isn't valid.</p>")
    if pending["status"] != "pending":
        return _confirm_page(f"<h1>Already handled</h1><p class='detail'>This request is already <b>{pending['status']}</b> — no action needed.</p>")

    provider = store.get_provider(pending["provider_id"])
    if not provider:
        return _confirm_page("<h1>Something went wrong</h1><p class='detail'>That provider no longer exists.</p>")

    outcome = _apply_decision(pending, provider, decision)
    if outcome["outcome"] == "declined":
        return _confirm_page(f"<h1>Declined</h1><p class='result'>Got it — {outcome['patient_name']}'s request has been declined. The practice will follow up with them.</p>")
    if outcome["outcome"] == "slot_taken":
        return _confirm_page(f"<h1>That slot's gone</h1><p class='result'>That time was taken since we asked — please call the practice about {outcome['patient_name']}.</p>")
    return _confirm_page(
        f"<h1>Booked ✓</h1><p class='result'>{outcome['patient_name']} — {outcome['appt_type_name']}<br>{outcome['when']}</p>"
    )


# ─── mock external API (for testing Agent Studio's webhook custom skills) ─────────────────────
#
# Stands in for a real third-party system (e.g. a dental lab's order-status API) so a custom
# webhook skill can be wired up and exercised end-to-end — including the HTTP Basic auth path —
# without needing an actual external service. Not real practice data.

MOCK_LAB_API_USERNAME = "labdemo"
MOCK_LAB_API_PASSWORD = "labdemo123"

_MOCK_LAB_ORDERS = {
    "LAB-1001": "in fabrication, expected to be ready in about a week",
    "LAB-2002": "shipped from the lab and arriving tomorrow",
    "LAB-3003": "back from the lab and ready for pickup at the practice",
}


def _require_mock_basic_auth(request: Request) -> None:
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Basic "):
        raise HTTPException(status_code=401, detail="Missing Basic auth", headers={"WWW-Authenticate": "Basic"})
    try:
        username, _, password = base64.b64decode(auth[len("Basic "):]).decode("utf-8").partition(":")
    except Exception:
        raise HTTPException(status_code=401, detail="Malformed Basic auth", headers={"WWW-Authenticate": "Basic"})
    if username != MOCK_LAB_API_USERNAME or password != MOCK_LAB_API_PASSWORD:
        raise HTTPException(status_code=401, detail="Invalid credentials", headers={"WWW-Authenticate": "Basic"})


class LabStatusRequest(BaseModel):
    order_number: str


@app.post("/mock-api/lab-status")
async def mock_lab_status(body: LabStatusRequest, request: Request):
    _require_mock_basic_auth(request)
    order_number = body.order_number.strip().upper()
    status = _MOCK_LAB_ORDERS.get(order_number)
    if status is None:
        return PlainTextResponse(f"No record found for order {order_number}. Please double-check the order number.")
    return PlainTextResponse(f"Order {order_number} is {status}.")


# ─── privacy policy / terms (required for A2P 10DLC campaign verification) ────────────────────
#
# Twilio's campaign reviewers need a publicly reachable page describing how SMS consent is
# collected and the required disclosures (mobile numbers not shared for marketing, message
# frequency, "msg & data rates may apply") — these back the campaign's message_flow description of
# verbal opt-in during the call itself (see the scheduler agent's system prompt in store.py, which
# actually speaks this disclosure before asking for a caller's mobile number).

_LEGAL_PAGE_STYLE = """
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
         max-width: 720px; margin: 0 auto; padding: 40px 24px; color: #1a2421; line-height: 1.6; }
  h1 { font-size: 1.5rem; margin-bottom: 0.25rem; }
  h2 { font-size: 1.1rem; margin-top: 2rem; }
  .sub { color: #5b6b66; font-size: 0.9rem; margin-bottom: 2rem; }
  a { color: #0f6d5c; }
"""


@app.get("/privacy", response_class=HTMLResponse)
def privacy_policy():
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>Privacy Policy — SquawkVoice Dental</title><style>{_LEGAL_PAGE_STYLE}</style></head><body>
<h1>Privacy Policy</h1>
<p class="sub">SquawkVoice Dental — last updated 2026</p>

<p>SquawkVoice Dental is a voice AI front-desk demonstration application for a dental practice
(shown here as "Meridian Dental Brookline"). This page describes how information collected during
a call, including for SMS messaging, is handled.</p>

<h2>Information we collect</h2>
<p>When you call, our assistant may collect your name, date of birth, mobile phone number, email
address, and insurance carrier, solely to look up or create your appointment record and to
schedule, confirm, or manage a dental appointment.</p>

<h2>How your mobile number is used</h2>
<p>Your mobile number is used only to send you messages related to your own appointment —
confirmations, reminders, and status updates. <strong>We do not sell, rent, or share your mobile
number with third parties or affiliates for marketing or promotional purposes.</strong> Message
frequency varies based on your appointment activity. Message and data rates may apply. Reply
<strong>STOP</strong> to a text at any time to stop receiving messages, or <strong>HELP</strong>
for assistance.</p>

<h2>Data retention</h2>
<p>Appointment and contact information is retained only as long as needed to provide scheduling
services for the practice.</p>

<h2>Contact</h2>
<p>Questions about this policy can be directed to the practice through the phone number you used to
reach this service.</p>
</body></html>"""


@app.get("/terms", response_class=HTMLResponse)
def terms_of_service():
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>Terms of Service — SquawkVoice Dental</title><style>{_LEGAL_PAGE_STYLE}</style></head><body>
<h1>Terms of Service</h1>
<p class="sub">SquawkVoice Dental — last updated 2026</p>

<p>By calling SquawkVoice Dental's voice assistant or exchanging text messages with it, you agree
to these terms.</p>

<h2>The service</h2>
<p>SquawkVoice Dental is an AI-powered scheduling assistant for a dental practice (demonstrated
here as "Meridian Dental Brookline"). It answers questions and books, reschedules, or cancels
appointments on the practice's behalf.</p>

<h2>SMS terms</h2>
<p>If you provide a mobile number during a call, you may receive text messages about your
appointment, or — if you are a provider — requests to confirm a booking. Message frequency varies.
Message and data rates may apply. Reply <strong>STOP</strong> at any time to opt out of messages,
or <strong>HELP</strong> for assistance. See our <a href="/privacy">Privacy Policy</a> for how your
number is used.</p>

<h2>No warranty</h2>
<p>This is a demonstration application. Appointment information should be confirmed directly with
the practice for anything time-sensitive or clinical.</p>

<h2>Contact</h2>
<p>Questions about these terms can be directed to the practice through the phone number you used to
reach this service.</p>
</body></html>"""


# ─── design doc (a real, publicly shareable page — no Claude.ai artifact-sharing restriction) ──
_DESIGN_DOC_PATH = Path(__file__).resolve().parent / "design_doc.html"


@app.get("/design-doc", response_class=HTMLResponse)
def design_doc():
    return _DESIGN_DOC_PATH.read_text()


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
