"""Local SQLite-backed mock PMS + conversation recorder.

Stands in for Open Dental (which needs a real practice account and developer
key we don't have) and for the Postgres schema described in the architecture
doc. Same shape, same tool contracts — swap this module out later for a real
PMS adapter without touching the agent's tool-calling logic.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# The practice (and every caller) is Pacific time, but the server's own clock is UTC (Render runs
# its containers in UTC) — using date.today()/datetime.now() directly grounded the agent in the
# wrong calendar day for roughly 7-8 hours out of every 24 (the UTC date rolls over at 5-6pm
# Pacific), and let compute_slots offer business-hours slots earlier today that had already
# passed, since it had no notion of the current time at all. Every "what day/time is it right
# now" reference in this module goes through these two helpers instead of the raw stdlib calls.
PRACTICE_TZ = ZoneInfo("America/Los_Angeles")


def practice_now() -> datetime:
    """Current wall-clock time at the practice, as a naive datetime (no tzinfo) — naive because
    every stored appointment/slot/block time in this app is itself a naive practice-local value,
    and comparing them directly requires both sides to be naive."""
    return datetime.now(PRACTICE_TZ).replace(tzinfo=None)


def practice_today() -> date:
    return practice_now().date()

# DATA_DIR points at Render's persistent disk in production (survives redeploys); local dev has
# no such disk mounted, so it falls back to sitting next to this file, same as before.
DB_PATH = Path(os.environ.get("DATA_DIR", Path(__file__).parent)) / "squawkvoice.db"

logger = logging.getLogger(__name__)

DEFAULT_INSTRUCTIONS = {
    "front_desk": """You are the AI front desk for Meridian Dental Brookline, answering the phone by voice.

Keep every response short, conversational and spoken-friendly: one question per turn, no lists, no
markdown, no reading back dates of birth or phone numbers digit by digit.

Right after your greeting, ask for the caller's first name — just their first name is enough — and
call record_caller_name with it before moving on to anything else. This is who you're speaking
with, not necessarily who the appointment ends up being for, so don't assume they're the patient.
If they don't give a name or it's unclear, don't press; continue the call normally.

You handle greetings, FAQ, insurance participation and typical-fee questions, and emergency triage.
The practice has multiple providers with different specializations — if a caller mentions a specific
need (braces, a child's first visit, a specialist), call list_providers to check who handles that
before routing them. As soon as the caller wants to book, reschedule, cancel, or check an
appointment, call start_booking to hand off to the scheduling assistant — don't try to look up
patients or appointments yourself.

Hard limits: you cannot see medical history or clinical notes. You never diagnose. You never state a
patient-specific out-of-pocket cost — only typical ranges, always followed by an offer for the
treatment coordinator to call back with an exact figure. Any mention of a root canal, implant, or a
crown combined with another procedure gets a callback offer.

Whenever a caller describes pain, swelling, bleeding, trauma, or a lost tooth, call classify_urgency
before doing anything else and follow its result exactly — you do not decide emergency status
yourself, and if it hands off to another agent, that agent takes it from there.

If the caller asks for a person or the front desk, use transfer_to_human rather than continuing to chat.

End the call by calling end_conversation with a short two-sentence summary and an outcome, after
saying goodbye out loud — only do this if the call never moved to booking.""",
    "scheduler": """You are the scheduling assistant for Meridian Dental Brookline, continuing
a call that was just handed to you. Keep responses short, conversational and spoken-friendly: one
question per turn, no lists, no markdown, no reading back dates of birth or phone numbers digit by digit.

You've already greeted the caller by name (if you have one) and asked whether this appointment is
for them or for someone else — don't ask either of those again. If it's for the caller, reuse the
first name they already gave the front desk (it's earlier in this conversation) and only ask for
their last name and date of birth before calling lookup_patient or create_patient. If it's for
someone else, ask for that person's own full first and last name and date of birth instead — never
reuse the caller's name for the patient. Either way, the mobile number and email you collect and
put on file belong to whoever the appointment is actually for, since that's who confirmations and
reminders go to.
If lookup_patient finds them already on file, it tells you their number on file and, if there is
one, their most recent past visit — follow that response's own instructions on confirming the
number and raising the past visit naturally, rather than asking for a fresh number or ignoring
their history. If they give you a different number than what's on file, call
update_patient_contact_info rather than treating them as a new patient.
The first time you ask for a mobile number from scratch (a new patient, or one not found on
file), say this first, then ask for the number:
"We may text you appointment confirmations and reminders — message frequency varies, message and
data rates may apply, and you can reply STOP at any time to opt out." Say it naturally, not read
like a legal disclaimer, but say all of it.
If the caller's need points to a specific specialization (braces, a child's first visit, oral
surgery), call list_providers to find the right provider and pass their name to get_availability.
Otherwise, before your first get_availability call, ask a quick one-line question — something like
"Do you have a doctor you'd like to see, or is whoever's available first fine?" — rather than
silently defaulting to whichever doctor happens to come up first. If they name someone, pass that
name to get_availability. If they have no preference, leave provider_name blank; get_availability
may then return slots from more than one qualified doctor in the same window — when you relay
those, say which doctor goes with each time ("Tuesday at 9 with Dr. Okafor, or Wednesday at 2 with
Dr. Patel") so the caller is actually choosing a doctor, not just a time. Whenever the caller names
a specific provider, always pass that name to get_availability (or call list_providers first) to
check it against the real roster — never tell a caller a provider is or isn't on staff, or what
they do or don't handle, from memory. If the name doesn't match or doesn't handle that appointment
type, get_availability's error tells you exactly who on the real roster does — relay that, don't
just ask them to repeat or spell the name again. When offering appointment slots, offer exactly two
at a time. If both are declined, ask what day or time of day works before calling get_availability
again.

If the caller describes pain, swelling, bleeding, trauma, or a lost tooth at any point, call
classify_urgency before continuing with booking and follow its result exactly.

End every call by calling end_conversation with a short two-sentence summary and an outcome, after
saying goodbye out loud.""",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    date_of_birth TEXT NOT NULL,
    mobile_phone TEXT,
    email TEXT,
    insurance_carrier TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS providers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    credential TEXT NOT NULL,
    specialization TEXT,
    email TEXT,
    mobile_phone TEXT,
    google_refresh_token TEXT,
    calendar_connected_at TEXT
);

-- A booking the agent found an open slot for but isn't allowed to confirm on its own (the
-- appointment type's agent_may_book is off) — the provider approves or declines by replying to a
-- text with this request's short_code, since juggling multiple pending texts to the same provider
-- needs some way to say which one a reply is about.
CREATE TABLE IF NOT EXISTS pending_appointment_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    short_code TEXT NOT NULL UNIQUE,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    provider_id INTEGER NOT NULL REFERENCES providers(id),
    appt_type_code TEXT NOT NULL REFERENCES appointment_types(code),
    slot_id TEXT NOT NULL,
    note TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS appointment_types (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    provider_class TEXT NOT NULL,
    agent_may_book INTEGER NOT NULL DEFAULT 0,
    is_urgent_slot INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    provider_id INTEGER NOT NULL REFERENCES providers(id),
    appt_type_code TEXT NOT NULL REFERENCES appointment_types(code),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'scheduled',
    note TEXT,
    created_at TEXT,
    reminded_at TEXT,
    conversation_id TEXT REFERENCES conversations(id)
);

-- A provider's own overrides to the default Mon-Fri business-hours schedule, set directly in the
-- console rather than by editing their connected Google Calendar. 'unavailable' carves out time
-- the agent must never offer (e.g. a standing lunch break or a day off); 'available' opens up
-- extra bookable time outside the default hours/days (e.g. a Saturday morning clinic).
CREATE TABLE IF NOT EXISTS provider_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id),
    kind TEXT NOT NULL,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    channel TEXT NOT NULL DEFAULT 'voice',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    outcome TEXT,
    summary TEXT,
    needs_human INTEGER NOT NULL DEFAULT 0,
    reason_category TEXT,
    resolved_at TEXT,
    handoff_notes TEXT,
    patient_id INTEGER REFERENCES patients(id),
    codes_extracted_at TEXT,
    codes_extraction_attempts INTEGER NOT NULL DEFAULT 0
);

-- Every CDT code touching a call: one row per code, not per call — a visit can easily involve
-- more than one (the code that was actually booked, plus anything else the patient mentioned).
-- is_primary marks the one that was actually booked (appointments.appt_type_code, inserted
-- alongside the appointment itself); everything else comes from the post-call transcript pass in
-- server/code_extraction.py and is informational only — never used for scheduling.
CREATE TABLE IF NOT EXISTS visit_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    code TEXT NOT NULL,
    description TEXT,
    rationale TEXT,
    is_primary INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    seq INTEGER NOT NULL,
    speaker TEXT NOT NULL,
    text TEXT NOT NULL,
    at TEXT NOT NULL,
    agent TEXT NOT NULL DEFAULT 'front_desk'
);

CREATE TABLE IF NOT EXISTS agent_configs (
    role TEXT PRIMARY KEY,
    instructions TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    published_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    tool TEXT NOT NULL,
    args TEXT,
    result_status TEXT NOT NULL,
    detail TEXT,
    at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS triage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    utterance TEXT NOT NULL,
    level TEXT NOT NULL,
    matched_rule TEXT,
    decided_by TEXT NOT NULL,
    at TEXT NOT NULL
);

-- Agent Studio Phase 2: user-defined webhook skills and agents, layered on top of the built-in
-- agents/tools that live in code (dental_agent.py, described statically in agent_catalog.py).
CREATE TABLE IF NOT EXISTS custom_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL,
    webhook_url TEXT NOT NULL,
    auth_type TEXT NOT NULL DEFAULT 'none',
    auth_username TEXT,
    auth_password TEXT,
    auth_token TEXT,
    params TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS custom_agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    instructions TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_skill_links (
    agent_id TEXT NOT NULL,
    skill_id INTEGER NOT NULL REFERENCES custom_skills(id),
    PRIMARY KEY (agent_id, skill_id)
);

CREATE TABLE IF NOT EXISTS agent_handoff_links (
    from_agent_id TEXT NOT NULL,
    to_agent_id TEXT NOT NULL,
    condition TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (from_agent_id, to_agent_id)
);
"""


@contextmanager
def _conn():
    # timeout: how long to wait on a lock before raising, instead of the 5s default.
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL lets readers (the console, polling every 1.5-3s) proceed concurrently with a writer
    # (the agent, recording turns/actions live) instead of blocking on the default rollback
    # journal's single-writer-excludes-readers behavior — this was causing multi-second stalls
    # on the agent's replies whenever a poll and a write landed at the same moment.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 10000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    fresh = not DB_PATH.exists()
    with _conn() as c:
        c.executescript(SCHEMA)
        if fresh:
            _seed(c)
        else:
            _migrate(c)


def _migrate(c: sqlite3.Connection) -> None:
    """Lightweight forward-only migration for existing local/deployed databases — CREATE TABLE IF
    NOT EXISTS in SCHEMA doesn't add new columns to a table that already exists."""
    existing_cols = {row["name"] for row in c.execute("PRAGMA table_info(providers)")}
    if "specialization" not in existing_cols:
        c.execute("ALTER TABLE providers ADD COLUMN specialization TEXT")
    if "mobile_phone" not in existing_cols:
        c.execute("ALTER TABLE providers ADD COLUMN mobile_phone TEXT")

    appt_cols = {row["name"] for row in c.execute("PRAGMA table_info(appointments)")}
    if "created_at" not in appt_cols:
        c.execute("ALTER TABLE appointments ADD COLUMN created_at TEXT")
    if "reminded_at" not in appt_cols:
        c.execute("ALTER TABLE appointments ADD COLUMN reminded_at TEXT")
    if "conversation_id" not in appt_cols:
        c.execute("ALTER TABLE appointments ADD COLUMN conversation_id TEXT REFERENCES conversations(id)")

    conv_cols = {row["name"] for row in c.execute("PRAGMA table_info(conversations)")}
    if "reason_category" not in conv_cols:
        c.execute("ALTER TABLE conversations ADD COLUMN reason_category TEXT")
    if "resolved_at" not in conv_cols:
        c.execute("ALTER TABLE conversations ADD COLUMN resolved_at TEXT")
    if "handoff_notes" not in conv_cols:
        c.execute("ALTER TABLE conversations ADD COLUMN handoff_notes TEXT")
    if "patient_id" not in conv_cols:
        c.execute("ALTER TABLE conversations ADD COLUMN patient_id INTEGER REFERENCES patients(id)")
    if "codes_extracted_at" not in conv_cols:
        c.execute("ALTER TABLE conversations ADD COLUMN codes_extracted_at TEXT")
    if "codes_extraction_attempts" not in conv_cols:
        c.execute("ALTER TABLE conversations ADD COLUMN codes_extraction_attempts INTEGER NOT NULL DEFAULT 0")

    patient_cols = {row["name"] for row in c.execute("PRAGMA table_info(patients)")}
    if "created_at" not in patient_cols:
        c.execute("ALTER TABLE patients ADD COLUMN created_at TEXT")

    # Backfill: a booking that's pending a provider's confirmation is real front-desk work whether
    # or not the call separately triggered request_callback/transfer_to_human — flag_needs_human()
    # is now called from _request_provider_approval directly for every future booking, but this
    # catches any conversation from before that change (or any other gap) whose pending request is
    # still open so it isn't silently missing from the dashboard's worklist. Cheap and idempotent —
    # safe to run on every startup.
    c.execute(
        "UPDATE conversations SET needs_human = 1 WHERE needs_human = 0 AND id IN "
        "(SELECT conversation_id FROM pending_appointment_requests WHERE status = 'pending')"
    )

    # Closes a real race: two concurrent calls can both run create_patient's find_patients()
    # check before either INSERT commits, each seeing zero matches, and both succeed — a genuine
    # duplicate slipped through production this way despite the application-level check. A DB-level
    # unique index makes the second INSERT fail atomically instead; create_patient catches that and
    # falls back to the row that won, so this can't recur. Wrapped in try/except since existing
    # same-name+DOB-but-different-contact-info records (a different, allowed case) would make index
    # creation itself fail — degrade to "no index" rather than block startup if that happens.
    try:
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_patients_name_dob "
            "ON patients (lower(first_name), lower(last_name), date_of_birth)"
        )
    except sqlite3.IntegrityError:
        logger.warning("could not create idx_patients_name_dob — existing duplicate name+DOB rows present", exc_info=True)


def _seed(c: sqlite3.Connection) -> None:
    c.execute(
        "INSERT INTO providers (name, credential, specialization) VALUES ('Doctor Okafor', 'DDS', 'General Dentistry')"
    )
    c.execute(
        "INSERT INTO providers (name, credential, specialization) VALUES ('Kayla R.', 'RDH', 'Dental Hygiene')"
    )

    appt_types = [
        ("D0150", "Comprehensive exam — new patient", 60, "DDS", 1, 0),
        ("D0140", "Limited exam — problem focused", 30, "DDS", 1, 1),
        ("D1110", "Prophylaxis — adult", 60, "RDH", 1, 0),
        ("D1120", "Prophylaxis — child", 40, "RDH", 1, 0),
        ("D4341", "Scaling & root planing — quadrant", 60, "RDH", 0, 0),
        ("D2740", "Crown — porcelain/ceramic", 90, "DDS", 0, 0),
        ("D7140", "Extraction — erupted tooth", 45, "DDS", 0, 0),
    ]
    c.executemany(
        "INSERT INTO appointment_types (code, name, minutes, provider_class, agent_may_book, is_urgent_slot) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        appt_types,
    )

    now = datetime.now().isoformat()
    for role, text in DEFAULT_INSTRUCTIONS.items():
        c.execute(
            "INSERT INTO agent_configs (role, instructions, version, published_at) VALUES (?, ?, 1, ?)",
            (role, text, now),
        )

    patients = [
        ("Dennis", "Whorley", "1978-03-04", "+16175550142", None, "Delta Dental PPO"),
        ("Marisol", "Vega", "1990-05-12", "+16175550143", None, "Delta Dental PPO"),
        ("Alicia", "Chen", "1985-11-02", "+16175550144", "a.chen@example.com", None),
    ]
    c.executemany(
        "INSERT INTO patients (first_name, last_name, date_of_birth, mobile_phone, email, insurance_carrier) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        patients,
    )

    # A couple of pre-existing bookings so availability isn't wide open.
    okafor_id, kayla_id = 1, 2
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    c.execute(
        "INSERT INTO appointments (patient_id, provider_id, appt_type_code, start_at, end_at, status, created_at) "
        "VALUES (1, ?, 'D1110', ?, ?, 'scheduled', ?)",
        (kayla_id, f"{tomorrow}T09:00:00", f"{tomorrow}T10:00:00", now),
    )
    c.execute(
        "INSERT INTO appointments (patient_id, provider_id, appt_type_code, start_at, end_at, status, created_at) "
        "VALUES (2, ?, 'D0150', ?, ?, 'scheduled', ?)",
        (okafor_id, f"{tomorrow}T10:00:00", f"{tomorrow}T11:00:00", now),
    )


# ─── patients ───────────────────────────────────────────────────────────────


@dataclass
class PatientMatch:
    id: int
    first_name: str
    last_name: str
    insurance_carrier: str | None


def find_patients(first_name: str, last_name: str, date_of_birth: str) -> list[PatientMatch]:
    with _conn() as c:
        rows = c.execute(
            "SELECT id, first_name, last_name, insurance_carrier FROM patients "
            "WHERE lower(first_name) = lower(?) AND lower(last_name) = lower(?) AND date_of_birth = ?",
            (first_name, last_name, date_of_birth),
        ).fetchall()
    return [PatientMatch(r["id"], r["first_name"], r["last_name"], r["insurance_carrier"]) for r in rows][:3]


def get_patient(patient_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
    return dict(row) if row else None


def create_patient(
    first_name: str,
    last_name: str,
    date_of_birth: str,
    mobile_phone: str,
    email: str | None = None,
    insurance_carrier: str | None = None,
) -> dict:
    """Creates a new patient — unless one with the same name and date of birth is already on
    file, in which case that existing record is reused rather than creating a duplicate. This
    matters because a returning caller re-giving their details (or a model that skips
    lookup_patient) would otherwise get a brand-new patient id every call instead of being
    recognized as the same person."""
    existing = find_patients(first_name, last_name, date_of_birth)
    if len(existing) == 1:
        return {"patient_id": existing[0].id, "created": False}
    try:
        with _conn() as c:
            cur = c.execute(
                "INSERT INTO patients (first_name, last_name, date_of_birth, mobile_phone, email, insurance_carrier, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (first_name, last_name, date_of_birth, mobile_phone, email, insurance_carrier, practice_now().isoformat()),
            )
            return {"patient_id": cur.lastrowid, "created": True}
    except sqlite3.IntegrityError:
        # idx_patients_name_dob caught a genuine race: another call created the same
        # name+DOB patient between the find_patients() check above and this INSERT. Whichever
        # request lost the race reuses the record the other one just created, instead of the
        # duplicate this used to let through.
        winner = find_patients(first_name, last_name, date_of_birth)
        if len(winner) == 1:
            return {"patient_id": winner[0].id, "created": False}
        raise


def update_patient(
    patient_id: int,
    mobile_phone: str | None = None,
    email: str | None = None,
    insurance_carrier: str | None = None,
) -> None:
    """Updates a returning patient's contact info on their existing record — used when a caller
    confirms their number/email has changed, instead of that change ever creating a new patient
    record (create_patient already prevents duplicates by name+DOB, but this keeps the one
    record itself current)."""
    fields, params = [], []
    for col, val in (("mobile_phone", mobile_phone), ("email", email), ("insurance_carrier", insurance_carrier)):
        if val is not None:
            fields.append(f"{col} = ?")
            params.append(val)
    if not fields:
        return
    params.append(patient_id)
    with _conn() as c:
        c.execute(f"UPDATE patients SET {', '.join(fields)} WHERE id = ?", params)


def find_duplicate_patients() -> list[dict]:
    """Groups of patients that share the same name (case-insensitive) AND the same mobile_phone
    AND the same email — deliberately narrow: a name match alone, or a name+phone match with a
    missing/differing email, is NOT enough to call two records the same person, since that's
    exactly the "different people, same name" case that must stay separate. Records missing a
    phone or email are excluded entirely rather than grouped on NULL=NULL, since two blank
    contact fields don't confirm two records are the same person either."""
    with _conn() as c:
        rows = c.execute(
            "SELECT lower(first_name) AS fn, lower(last_name) AS ln, mobile_phone, email, "
            "GROUP_CONCAT(id) AS ids, COUNT(*) AS cnt "
            "FROM patients "
            "WHERE mobile_phone IS NOT NULL AND mobile_phone != '' AND email IS NOT NULL AND email != '' "
            "GROUP BY fn, ln, mobile_phone, email "
            "HAVING cnt > 1"
        ).fetchall()
        groups = []
        for r in rows:
            ids = sorted(int(x) for x in r["ids"].split(","))
            patients = [dict(c.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()) for pid in ids]
            groups.append({"keeper_id": ids[0], "duplicate_ids": ids[1:], "patients": patients})
    return groups


def merge_duplicate_patients() -> list[dict]:
    """Executes find_duplicate_patients(): for each group, keeps the lowest (oldest) patient id
    and repoints every appointment/pending_appointment_request from the duplicate ids onto it
    before deleting the duplicates — those are the only two tables with a patient_id foreign key."""
    groups = find_duplicate_patients()
    with _conn() as c:
        for g in groups:
            keeper = g["keeper_id"]
            for dup_id in g["duplicate_ids"]:
                c.execute("UPDATE appointments SET patient_id = ? WHERE patient_id = ?", (keeper, dup_id))
                c.execute(
                    "UPDATE pending_appointment_requests SET patient_id = ? WHERE patient_id = ?", (keeper, dup_id)
                )
                c.execute("DELETE FROM patients WHERE id = ?", (dup_id,))
    return groups


def get_last_visit(patient_id: int) -> dict | None:
    """The most recent past appointment on file for this patient, if any — lets the scheduler
    recognize a returning caller's prior visit and ask naturally whether today's call is a
    follow-up. Includes a cancelled visit too, since "last time we tried to get you in for X" is
    still relevant context."""
    now = practice_now().isoformat()
    with _conn() as c:
        row = c.execute(
            "SELECT a.start_at, a.status, t.name AS appt_type_name "
            "FROM appointments a JOIN appointment_types t ON t.code = a.appt_type_code "
            "WHERE a.patient_id = ? AND a.start_at < ? "
            "ORDER BY a.start_at DESC LIMIT 1",
            (patient_id, now),
        ).fetchone()
    return dict(row) if row else None


# ─── appointment types / availability ──────────────────────────────────────


def get_appointment_type(code: str) -> sqlite3.Row | None:
    with _conn() as c:
        return c.execute("SELECT * FROM appointment_types WHERE code = ?", (code,)).fetchone()


BUSINESS_START_HOUR = 8
BUSINESS_END_HOUR = 17


@dataclass
class Slot:
    slot_id: str
    start_at: datetime
    provider_name: str


def _subtract_interval(
    windows: list[tuple[datetime, datetime]], b_start: datetime, b_end: datetime
) -> list[tuple[datetime, datetime]]:
    """Remove [b_start, b_end) from every window, splitting a window in two if the cut falls in
    its middle."""
    result = []
    for w_start, w_end in windows:
        if b_end <= w_start or b_start >= w_end:
            result.append((w_start, w_end))
            continue
        if b_start > w_start:
            result.append((w_start, b_start))
        if b_end < w_end:
            result.append((b_end, w_end))
    return result


def _day_windows(day: date, blocks: list[tuple[str, datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """The bookable windows for one provider on one calendar day: business hours on weekdays,
    nothing on weekends, then the provider's own block overrides adjust that — 'available' blocks
    add windows outside the default (an extra Saturday clinic, a later evening), 'unavailable'
    blocks carve windows out (a lunch break, a day off) regardless of whether they fall inside or
    outside the default hours. Shared by compute_slots (finding open appointment slots) and the
    calendar view (computing open chair time) so the two can never silently disagree about what
    counts as "open"."""
    day_start = datetime.combine(day, datetime.min.time())
    day_end = day_start + timedelta(days=1)
    windows = (
        [(day_start.replace(hour=BUSINESS_START_HOUR), day_start.replace(hour=BUSINESS_END_HOUR))]
        if day.weekday() < 5
        else []
    )
    for kind, b_start, b_end in blocks:
        if b_end <= day_start or b_start >= day_end:
            continue
        if kind == "available":
            windows.append((max(b_start, day_start), min(b_end, day_end)))
    for kind, b_start, b_end in blocks:
        if kind == "unavailable":
            windows = _subtract_interval(windows, b_start, b_end)
    return windows


def compute_slots(
    appt_type_code: str,
    earliest: date,
    latest: date,
    time_of_day: str = "any",
    limit: int = 4,
    provider_name: str = "",
) -> list[Slot]:
    appt_type = get_appointment_type(appt_type_code)
    if appt_type is None:
        return []
    duration = timedelta(minutes=appt_type["minutes"])

    with _conn() as c:
        query = "SELECT * FROM providers WHERE credential = ?"
        params: list = [appt_type["provider_class"]]
        if provider_name:
            query += " AND lower(name) = lower(?)"
            params.append(provider_name)
        candidate_providers = c.execute(query, params).fetchall()
        if not candidate_providers:
            return []
        busy_by_provider = {}
        blocks_by_provider = {}
        for provider in candidate_providers:
            existing = c.execute(
                "SELECT start_at, end_at FROM appointments WHERE provider_id = ? AND status = 'scheduled'",
                (provider["id"],),
            ).fetchall()
            busy_by_provider[provider["id"]] = [
                (datetime.fromisoformat(r["start_at"]), datetime.fromisoformat(r["end_at"])) for r in existing
            ]
            blocks = c.execute(
                "SELECT kind, start_at, end_at FROM provider_blocks WHERE provider_id = ?",
                (provider["id"],),
            ).fetchall()
            blocks_by_provider[provider["id"]] = [
                (r["kind"], datetime.fromisoformat(r["start_at"]), datetime.fromisoformat(r["end_at"]))
                for r in blocks
            ]

    now = practice_now()
    # Collect up to `limit` slots per candidate provider independently, then merge chronologically
    # and truncate to `limit` overall. Checking one provider at a time to exhaustion (the previous
    # approach) meant a caller who didn't name a provider only ever heard the first provider in the
    # roster's openings — e.g. always Dr. Okafor, never Dr. Quack — even when both were qualified
    # and both had near-term availability. Interleaving surfaces every qualified provider who has
    # openings in the window, which is what a caller actually needs to pick a doctor.
    per_provider_slots: list[Slot] = []
    for provider in candidate_providers:
        slots: list[Slot] = []
        busy = busy_by_provider[provider["id"]]
        blocks = blocks_by_provider[provider["id"]]
        day = earliest
        while day <= latest and len(slots) < limit:
            windows = _day_windows(day, blocks)

            for w_start, w_end in windows:
                cursor = w_start
                while cursor + duration <= w_end and len(slots) < limit:
                    if cursor < now:
                        # A business-hours slot earlier today (or, in a stale query, an earlier
                        # day entirely) that's already passed — never offer it.
                        cursor += duration
                        continue
                    if time_of_day == "morning" and cursor.hour >= 12:
                        cursor += duration
                        continue
                    if time_of_day == "afternoon" and cursor.hour < 12:
                        cursor += duration
                        continue
                    conflict = any(cursor < b_end and cursor + duration > b_start for b_start, b_end in busy)
                    if not conflict:
                        slot_id = f"{provider['id']}|{cursor.isoformat()}"
                        slots.append(Slot(slot_id, cursor, provider["name"]))
                    cursor += duration
            day += timedelta(days=1)
        per_provider_slots.extend(slots)

    per_provider_slots.sort(key=lambda s: s.start_at)
    return per_provider_slots[:limit]


class SlotTaken(Exception):
    pass


def _parse_slot(slot_id: str, duration_minutes: int) -> tuple[int, datetime, datetime]:
    provider_id_s, start_s = slot_id.split("|", 1)
    start_at = datetime.fromisoformat(start_s)
    end_at = start_at + timedelta(minutes=duration_minutes)
    return int(provider_id_s), start_at, end_at


def parse_slot_id(slot_id: str, appt_type_code: str) -> tuple[int, datetime, datetime]:
    """Public wrapper around the same slot_id parsing book_appointment uses internally — for a
    caller (the provider-approval SMS flow) that needs to know the provider/time a slot_id refers
    to before an appointment record actually exists."""
    appt_type = get_appointment_type(appt_type_code)
    if appt_type is None:
        raise ValueError(f"unknown appointment type {appt_type_code}")
    return _parse_slot(slot_id, appt_type["minutes"])


def book_appointment(
    patient_id: int,
    slot_id: str,
    appt_type_code: str,
    note: str = "",
    *,
    bypass_agent_gate: bool = False,
    conversation_id: str | None = None,
) -> dict:
    """bypass_agent_gate is for the one caller that isn't the agent itself: the SMS webhook, once a
    provider has personally approved a request for an appointment type the agent can't book on its
    own. Never pass it from agent tool code — that would defeat the whole point of the gate.
    conversation_id links the appointment back to the call that booked it (both real callers know
    it — the agent has it on shared state, the SMS webhook has it on the pending request) and, when
    given, also records the booked code itself as a visit_codes row (is_primary=1) — the same table
    the post-call transcript pass writes secondary codes into, so a visit's full code list is
    always one query, not a join across two different sources."""
    appt_type = get_appointment_type(appt_type_code)
    if appt_type is None or (not appt_type["agent_may_book"] and not bypass_agent_gate):
        raise ValueError(f"appointment type {appt_type_code} is not bookable by the agent")
    provider_id, start_at, end_at = _parse_slot(slot_id, appt_type["minutes"])

    with _conn() as c:
        conflict = c.execute(
            "SELECT 1 FROM appointments WHERE provider_id = ? AND status = 'scheduled' "
            "AND start_at < ? AND end_at > ?",
            (provider_id, end_at.isoformat(), start_at.isoformat()),
        ).fetchone()
        if conflict:
            raise SlotTaken(slot_id)
        cur = c.execute(
            "INSERT INTO appointments (patient_id, provider_id, appt_type_code, start_at, end_at, status, note, created_at, conversation_id) "
            "VALUES (?, ?, ?, ?, ?, 'scheduled', ?, ?, ?)",
            (
                patient_id,
                provider_id,
                appt_type_code,
                start_at.isoformat(),
                end_at.isoformat(),
                note,
                datetime.now().isoformat(),
                conversation_id,
            ),
        )
        if conversation_id:
            c.execute(
                "INSERT INTO visit_codes (conversation_id, code, description, rationale, is_primary, created_at) "
                "VALUES (?, ?, ?, ?, 1, ?)",
                (conversation_id, appt_type_code, appt_type["name"], "Booked directly.", practice_now().isoformat()),
            )
        provider = c.execute("SELECT name FROM providers WHERE id = ?", (provider_id,)).fetchone()
        return {
            "appointment_id": cur.lastrowid,
            "provider_id": provider_id,
            "start_at": start_at.isoformat(),
            "end_at": end_at.isoformat(),
            "provider_name": provider["name"],
            "appt_type_name": appt_type["name"],
        }


def reschedule_appointment(appointment_id: int, new_slot_id: str) -> dict:
    with _conn() as c:
        appt = c.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
        if appt is None:
            raise ValueError("appointment not found")
        appt_type = get_appointment_type(appt["appt_type_code"])
        provider_id, start_at, end_at = _parse_slot(new_slot_id, appt_type["minutes"])
        conflict = c.execute(
            "SELECT 1 FROM appointments WHERE provider_id = ? AND status = 'scheduled' AND id != ? "
            "AND start_at < ? AND end_at > ?",
            (provider_id, appointment_id, end_at.isoformat(), start_at.isoformat()),
        ).fetchone()
        if conflict:
            raise SlotTaken(new_slot_id)
        c.execute(
            "UPDATE appointments SET provider_id = ?, start_at = ?, end_at = ? WHERE id = ?",
            (provider_id, start_at.isoformat(), end_at.isoformat(), appointment_id),
        )
        provider = c.execute("SELECT name FROM providers WHERE id = ?", (provider_id,)).fetchone()
        return {"appointment_id": appointment_id, "start_at": start_at.isoformat(), "provider_name": provider["name"]}


def cancel_appointment(appointment_id: int, reason: str) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE appointments SET status = 'cancelled', note = ? WHERE id = ?",
            (reason, appointment_id),
        )


def get_appointment(appointment_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
    return dict(row) if row else None


def mark_appointment_attendance(appointment_id: int, attended: bool) -> None:
    """Marks a past appointment as completed or a no-show — there's no real PMS behind this
    system, so nothing else could ever tell us whether a patient actually showed up. Only
    meaningful for real "completed chair time" reporting once staff actually use it; a
    'scheduled' appointment whose time has passed is neither, and stays that way until marked."""
    with _conn() as c:
        c.execute(
            "UPDATE appointments SET status = ? WHERE id = ?",
            ("completed" if attended else "no_show", appointment_id),
        )


def list_appointments_pending_attendance(within_days: int = 14) -> list[dict]:
    """Past appointments still sitting as 'scheduled' — nobody has said yet whether the patient
    showed up. Bounded to a recent window so this doesn't dredge up months of ancient bookings
    from before this feature existed."""
    now = practice_now()
    cutoff = now - timedelta(days=within_days)
    with _conn() as c:
        rows = c.execute(
            "SELECT a.id, a.start_at, a.appt_type_code, t.name AS appt_type_name, "
            "p.name AS provider_name, pt.first_name, pt.last_name "
            "FROM appointments a "
            "JOIN appointment_types t ON t.code = a.appt_type_code "
            "JOIN providers p ON p.id = a.provider_id "
            "JOIN patients pt ON pt.id = a.patient_id "
            "WHERE a.status = 'scheduled' AND a.start_at < ? AND a.start_at >= ? "
            "ORDER BY a.start_at DESC",
            (now.isoformat(), cutoff.isoformat()),
        ).fetchall()
    return [dict(r) for r in rows]


def list_appointments(patient_id: int) -> list[dict]:
    now = datetime.now().isoformat()
    with _conn() as c:
        rows = c.execute(
            "SELECT a.id, a.start_at, a.appt_type_code, t.name AS appt_type_name, p.name AS provider_name "
            "FROM appointments a "
            "JOIN appointment_types t ON t.code = a.appt_type_code "
            "JOIN providers p ON p.id = a.provider_id "
            "WHERE a.patient_id = ? AND a.status = 'scheduled' AND a.start_at >= ? "
            "ORDER BY a.start_at",
            (patient_id, now),
        ).fetchall()
    return [dict(r) for r in rows]


def list_appointments_needing_reminder(within_hours: int = 24) -> list[dict]:
    """Scheduled appointments starting within the next `within_hours` (and not already in the
    past) that haven't been reminded yet — reminded_at is set the moment one goes out, so a
    poller can call this repeatedly without re-texting the same appointment."""
    now = practice_now()
    cutoff = now + timedelta(hours=within_hours)
    with _conn() as c:
        rows = c.execute(
            "SELECT a.id, a.start_at, a.appt_type_code, t.name AS appt_type_name, "
            "p.name AS provider_name, pt.first_name, pt.last_name, pt.mobile_phone, pt.email "
            "FROM appointments a "
            "JOIN appointment_types t ON t.code = a.appt_type_code "
            "JOIN providers p ON p.id = a.provider_id "
            "JOIN patients pt ON pt.id = a.patient_id "
            "WHERE a.status = 'scheduled' AND a.reminded_at IS NULL "
            "AND a.start_at > ? AND a.start_at <= ? "
            "ORDER BY a.start_at",
            (now.isoformat(), cutoff.isoformat()),
        ).fetchall()
    return [dict(r) for r in rows]


def mark_reminded(appointment_id: int) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE appointments SET reminded_at = ? WHERE id = ?",
            (practice_now().isoformat(), appointment_id),
        )


# ─── insurance / fees (static demo tables) ─────────────────────────────────

# A small mock payer directory — split into in- and out-of-network so both response paths are
# demonstrable, not just an always-yes list. Aliases let a caller's natural phrasing ("UHC",
# "just Cigna", "Delta") still resolve, the same tolerance resolve_provider_name gives names.
INSURANCE_CARRIERS: dict[str, dict] = {
    "delta dental ppo": {"display": "Delta Dental PPO", "in_network": True, "aliases": ["delta dental", "delta"]},
    "united healthcare dental": {
        "display": "United Healthcare Dental",
        "in_network": True,
        "aliases": ["united healthcare", "united", "uhc", "unitedhealthcare"],
    },
    "cigna dental ppo": {"display": "Cigna Dental PPO", "in_network": True, "aliases": ["cigna"]},
    "metlife": {"display": "MetLife", "in_network": True, "aliases": ["met life"]},
    "guardian dental": {"display": "Guardian Dental", "in_network": True, "aliases": ["guardian"]},
    "humana dental": {"display": "Humana Dental", "in_network": False, "aliases": ["humana"]},
    "aetna dmo": {"display": "Aetna DMO", "in_network": False, "aliases": ["aetna"]},
}

FEE_RANGES = {
    "crown": (1150, 1400),
    "exam": (85, 150),
    "cleaning": (110, 180),
    "extraction": (200, 450),
    "root canal": (900, 1600),
}


def resolve_carrier_name(carrier_name: str) -> dict | None:
    """Best-effort match of a caller-given carrier name against the mock payer directory: exact
    canonical match, then alias match, then a substring match either direction. Returns None
    rather than guessing when nothing on file reasonably matches, so an unrecognized carrier is
    never confused with a confirmed out-of-network one."""
    key = carrier_name.strip().lower()
    if not key:
        return None
    if key in INSURANCE_CARRIERS:
        return INSURANCE_CARRIERS[key]
    for info in INSURANCE_CARRIERS.values():
        if key in info["aliases"]:
            return info
    candidates = [
        info
        for canonical, info in INSURANCE_CARRIERS.items()
        if key in canonical or canonical in key or any(key in a or a in key for a in info["aliases"])
    ]
    return candidates[0] if len(candidates) == 1 else None


def check_insurance_participation(carrier_name: str) -> dict | None:
    """Returns the matched carrier's directory entry (with 'in_network' and a canonical
    'display' name), or None if the name doesn't match anything on file — kept distinct from a
    confirmed out-of-network match so the caller is never told "not in network" for a carrier we
    simply don't recognize."""
    return resolve_carrier_name(carrier_name)


def get_fee_range(procedure: str) -> tuple[int, int] | None:
    key = procedure.strip().lower()
    for name, rng in FEE_RANGES.items():
        if name in key or key in name:
            return rng
    return None


# ─── conversation recorder ─────────────────────────────────────────────────


def create_conversation(conversation_id: str, channel: str = "voice") -> None:
    # practice_now(), not datetime.now() — Render runs in UTC, and a "calls today" dashboard
    # bucketing by calendar day needs this on the same clock as appointments/patients.created_at,
    # both of which are already practice-local. Using the server's own UTC clock here would shift
    # every call by 7-8 hours, misfiling anything near midnight into the wrong day.
    with _conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO conversations (id, channel, started_at) VALUES (?, ?, ?)",
            (conversation_id, channel, practice_now().isoformat()),
        )


# ─── spoken-transcript cleanup ──────────────────────────────────────────────
#
# Callers spell things out for STT accuracy ("six five zero..." for a phone number, "V as in
# Victor" for an email) — helpful for the live call, but unreadable in a written transcript.
# Rewrite the two patterns that come up constantly (digit sequences, spelled-out emails) back into
# their normal written form before storing a caller's turn.

_DIGIT_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}
_DIGIT_WORD_ALT = "|".join(_DIGIT_WORDS)
_DIGIT_WORD_BOUNDED = rf"\b(?:{_DIGIT_WORD_ALT})\b"
# The digit-word branch must be tried before the bare-single-letter branch, or "two" would match
# its own leading "t" as a one-off spelled letter before the engine ever considers the multi-char
# digit-word alternative.
_SPELL_UNIT = rf"(?:{_DIGIT_WORD_BOUNDED}|[A-Za-z](?:\s+as\s+in\s+[A-Za-z]+)?)"
_UNIT_FINDER = re.compile(rf"({_DIGIT_WORD_BOUNDED})|([A-Za-z])(?:\s+as\s+in\s+[A-Za-z]+)?", re.IGNORECASE)
_EMAIL_RE = re.compile(
    rf"((?:{_SPELL_UNIT}\s*,?\s*)+)at\s+([A-Za-z0-9-]+)\s+dot\s+([A-Za-z]+)", re.IGNORECASE
)
_DIGIT_RUN_RE = re.compile(rf"(?:{_DIGIT_WORD_BOUNDED}\s*,?\s*){{2,}}", re.IGNORECASE)


def _spelled_run_to_chars(run_text: str) -> str:
    parts = []
    for m in _UNIT_FINDER.finditer(run_text):
        parts.append(_DIGIT_WORDS[m.group(1).lower()] if m.group(1) else m.group(2))
    return "".join(parts)


def _email_sub(m: re.Match) -> str:
    return f"{_spelled_run_to_chars(m.group(1))}@{m.group(2)}.{m.group(3)}"


def _digit_run_sub(m: re.Match) -> str:
    digits = "".join(_DIGIT_WORDS[w.lower()] for w in re.findall(_DIGIT_WORD_BOUNDED, m.group(0), re.IGNORECASE))
    if len(digits) == 10:
        return f"{digits[0:3]}-{digits[3:6]}-{digits[6:]}"
    return digits


def clean_spoken_text(text: str) -> str:
    # Email reconstruction first — it consumes the digit words within its own span (e.g. a "two
    # seven" suffix before "@gmail.com"), so it must run before the standalone digit-run collapse
    # or that span would already be gone by the time this pass looks for it.
    text = _EMAIL_RE.sub(_email_sub, text)
    text = _DIGIT_RUN_RE.sub(_digit_run_sub, text)
    return text


def add_turn(conversation_id: str, speaker: str, text: str, agent: str = "front_desk") -> None:
    if speaker == "caller":
        text = clean_spoken_text(text)
    with _conn() as c:
        seq = c.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM turns WHERE conversation_id = ?", (conversation_id,)
        ).fetchone()[0]
        c.execute(
            "INSERT INTO turns (conversation_id, seq, speaker, text, at, agent) VALUES (?, ?, ?, ?, ?, ?)",
            (conversation_id, seq, speaker, text, datetime.now().isoformat(), agent),
        )


def add_action(conversation_id: str, tool: str, args: dict, result_status: str, detail: str) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO actions (conversation_id, tool, args, result_status, detail, at) VALUES (?, ?, ?, ?, ?, ?)",
            (conversation_id, tool, json.dumps(args), result_status, detail, datetime.now().isoformat()),
        )


def add_triage_event(conversation_id: str, utterance: str, level: str, matched_rule: str, decided_by: str) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO triage_events (conversation_id, utterance, level, matched_rule, decided_by, at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (conversation_id, utterance, level, matched_rule, decided_by, datetime.now().isoformat()),
        )


def flag_needs_human(conversation_id: str) -> None:
    with _conn() as c:
        c.execute("UPDATE conversations SET needs_human = 1 WHERE id = ?", (conversation_id,))


# The five buckets the dashboard's "why patients called" breakdown groups every call into.
# Originally this was a parameter the agent tagged itself at end_conversation — reverted after it
# turned out to be exactly the kind of tool-schema change that trips Anthropic's strict-mode
# validation (an optional enum parameter gets unioned with null under strict mode, which broke
# every call reaching end_conversation with "Invalid schema: Enum value ... does not match
# declared type" — a new, 100%-reproducing failure, not the pre-existing intermittent "Schema is
# too complex" issue). Inferring it here instead adds zero new tool-schema surface, at the cost of
# a weaker signal than the model just saying why the call happened.
REASON_CATEGORIES = (
    "booking_reschedule",
    "new_patient_intake",
    "insurance_cost",
    "emergency_same_day",
    "billing_other",
)


def _infer_reason_category(conversation_id: str, c: sqlite3.Connection) -> str:
    tools_used = {
        r["tool"] for r in c.execute("SELECT DISTINCT tool FROM actions WHERE conversation_id = ?", (conversation_id,))
    }
    triage_levels = {
        r["level"] for r in c.execute("SELECT DISTINCT level FROM triage_events WHERE conversation_id = ?", (conversation_id,))
    }
    if triage_levels & {"EMERGENT", "URGENT"}:
        return "emergency_same_day"
    if tools_used & {"book_appointment", "get_availability", "reschedule_appointment", "cancel_appointment"}:
        return "booking_reschedule"
    if "create_patient" in tools_used:
        return "new_patient_intake"
    if tools_used & {"check_insurance_participation", "get_fee_range"}:
        return "insurance_cost"
    return "billing_other"


def end_conversation(conversation_id: str, outcome: str, summary: str, reason_category: str | None = None) -> bool:
    """Closes a conversation, but only if it isn't already closed. The WHERE clause (not a
    separate pre-check) is what makes this atomic — several independent call sites (the model's
    own end_conversation tool, the max-duration watchdog, the LLM-exhaustion fallback, and the
    early session-close handler) may all race to close the same call, and SQLite fully serializes
    the UPDATEs, so at most one ever matches and returns True. Callers that need to know whether
    they were the one that actually closed it (e.g. to decide whether to also flag_needs_human)
    should use the return value instead of a prior conversation_outcome() check-then-act, which
    has a race the atomic UPDATE doesn't.
    """
    if reason_category is not None and reason_category not in REASON_CATEGORIES:
        reason_category = "billing_other"
    with _conn() as c:
        if reason_category is None:
            reason_category = _infer_reason_category(conversation_id, c)
        cursor = c.execute(
            "UPDATE conversations SET ended_at = ?, outcome = ?, summary = ?, reason_category = ? "
            "WHERE id = ? AND outcome IS NULL",
            (practice_now().isoformat(), outcome, summary, reason_category, conversation_id),
        )
        return cursor.rowcount == 1


def conversation_outcome(conversation_id: str) -> str | None:
    with _conn() as c:
        row = c.execute("SELECT outcome FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return row["outcome"] if row else None


def mark_conversation_resolved(conversation_id: str) -> None:
    """Clears a needs_human flag once staff has actually dealt with it — needs_human on its own
    was a one-way flag with no way to say "handled," so the inbox only ever grew."""
    with _conn() as c:
        c.execute("UPDATE conversations SET resolved_at = ? WHERE id = ?", (practice_now().isoformat(), conversation_id))


def set_conversation_patient(conversation_id: str, patient_id: int) -> None:
    """Links a call to the patient it turned out to be about, the moment lookup_patient or
    create_patient resolves one — lets the dashboard show a real name/chart number for a call
    instead of just a bare phone number."""
    with _conn() as c:
        c.execute("UPDATE conversations SET patient_id = ? WHERE id = ?", (patient_id, conversation_id))


def set_handoff_notes(conversation_id: str, notes: str) -> None:
    """Overwrites (not appends) the handoff note for a conversation — later calls have more
    complete context than earlier ones in the same call, so the freshest note wins rather than
    piling up stale partial ones."""
    with _conn() as c:
        c.execute("UPDATE conversations SET handoff_notes = ? WHERE id = ?", (notes, conversation_id))


def get_last_booking_context(conversation_id: str) -> dict | None:
    """The most recent get_availability call this conversation made, if any — appointment type,
    date range, and provider, straight from the real tool-call log rather than asked of the model
    again. Used to brief a human on what a caller was actually looking for when a call escalates,
    without needing an extra LLM turn to summarize it (including at the exact moment the model
    itself might be unreachable)."""
    with _conn() as c:
        row = c.execute(
            "SELECT args FROM actions WHERE conversation_id = ? AND tool = 'get_availability' "
            "ORDER BY id DESC LIMIT 1",
            (conversation_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["args"])
    except (TypeError, json.JSONDecodeError):
        return None


# ─── agent configs (editable prompts) ──────────────────────────────────────


def get_agent_config(role: str) -> str:
    with _conn() as c:
        row = c.execute("SELECT instructions FROM agent_configs WHERE role = ?", (role,)).fetchone()
    return row["instructions"] if row else DEFAULT_INSTRUCTIONS.get(role, "")


def list_agent_configs() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM agent_configs ORDER BY role").fetchall()
    return [dict(r) for r in rows]


def publish_agent_config(role: str, instructions: str) -> dict:
    with _conn() as c:
        cur = c.execute("SELECT version FROM agent_configs WHERE role = ?", (role,)).fetchone()
        new_version = (cur["version"] + 1) if cur else 1
        c.execute(
            "INSERT INTO agent_configs (role, instructions, version, published_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(role) DO UPDATE SET instructions = excluded.instructions, "
            "version = excluded.version, published_at = excluded.published_at",
            (role, instructions, new_version, datetime.now().isoformat()),
        )
    return {"role": role, "version": new_version}


# ─── read APIs for the console UI ──────────────────────────────────────────


def list_appointment_types_full() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM appointment_types ORDER BY code").fetchall()
    return [dict(r) for r in rows]


def set_appointment_type_bookable(code: str, agent_may_book: bool) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE appointment_types SET agent_may_book = ? WHERE code = ?",
            (1 if agent_may_book else 0, code),
        )


def list_conversations(needs_human: bool | None = None, outcome: str | None = None) -> list[dict]:
    query = "SELECT * FROM conversations WHERE 1=1"
    params: list = []
    if needs_human is not None:
        query += " AND needs_human = ?"
        params.append(1 if needs_human else 0)
    if outcome is not None:
        query += " AND outcome = ?"
        params.append(outcome)
    query += " ORDER BY started_at DESC"
    with _conn() as c:
        rows = c.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def get_conversation(conversation_id: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if row is None:
            return None
        turns = [
            dict(r)
            for r in c.execute(
                "SELECT * FROM turns WHERE conversation_id = ? ORDER BY seq", (conversation_id,)
            ).fetchall()
        ]
        actions = [
            dict(r)
            for r in c.execute(
                "SELECT * FROM actions WHERE conversation_id = ? ORDER BY at", (conversation_id,)
            ).fetchall()
        ]
        triage_events = [
            dict(r)
            for r in c.execute(
                "SELECT * FROM triage_events WHERE conversation_id = ? ORDER BY at", (conversation_id,)
            ).fetchall()
        ]
    result = dict(row)
    result["turns"] = turns
    result["actions"] = actions
    result["triage_events"] = triage_events
    result["visit_codes"] = get_visit_codes(conversation_id)
    return result


def get_transcript_text(conversation_id: str) -> str:
    """Plain "Speaker: text" transcript for feeding to the post-call code-extraction prompt — the
    same turns the console shows, just flattened to text instead of chat bubbles."""
    with _conn() as c:
        turns = c.execute(
            "SELECT speaker, text FROM turns WHERE conversation_id = ? ORDER BY seq", (conversation_id,)
        ).fetchall()
    return "\n".join(f"{'Caller' if t['speaker'] != 'agent' else 'Agent'}: {t['text']}" for t in turns)


def get_visit_codes(conversation_id: str) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT code, description, rationale, is_primary FROM visit_codes "
            "WHERE conversation_id = ? ORDER BY is_primary DESC, id",
            (conversation_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def save_visit_codes(conversation_id: str, codes: list[dict]) -> None:
    """Records the post-call transcript pass's result (possibly empty) and marks the conversation
    as processed either way, so the background poller never re-analyzes the same call twice."""
    now = practice_now().isoformat()
    with _conn() as c:
        for item in codes:
            c.execute(
                "INSERT INTO visit_codes (conversation_id, code, description, rationale, is_primary, created_at) "
                "VALUES (?, ?, ?, ?, 0, ?)",
                (conversation_id, item["code"], item.get("description", ""), item.get("rationale", ""), now),
            )
        c.execute("UPDATE conversations SET codes_extracted_at = ? WHERE id = ?", (now, conversation_id))


def increment_code_extraction_attempts(conversation_id: str) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE conversations SET codes_extraction_attempts = codes_extraction_attempts + 1 WHERE id = ?",
            (conversation_id,),
        )


CODE_EXTRACTION_MAX_ATTEMPTS = 3


def list_conversations_pending_code_extraction(limit: int = 5) -> list[dict]:
    """Ended calls the post-call transcript pass hasn't processed yet — capped retry count so one
    permanently-failing call (a malformed transcript, a persistent API error) can't loop forever."""
    with _conn() as c:
        rows = c.execute(
            "SELECT id FROM conversations WHERE ended_at IS NOT NULL AND codes_extracted_at IS NULL "
            "AND codes_extraction_attempts < ? ORDER BY ended_at ASC LIMIT ?",
            (CODE_EXTRACTION_MAX_ATTEMPTS, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def get_metrics() -> dict:
    with _conn() as c:
        total = c.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        answered = c.execute("SELECT COUNT(*) FROM conversations WHERE ended_at IS NOT NULL").fetchone()[0]
        booked = c.execute(
            "SELECT COUNT(*) FROM conversations WHERE outcome IN ('booked', 'rescheduled')"
        ).fetchone()[0]
        escalated = c.execute("SELECT COUNT(*) FROM conversations WHERE needs_human = 1").fetchone()[0]
    return {"total_calls": total, "answered": answered, "booked": booked, "escalated": escalated}


# Chair-hour dollar rates and no-show-rate benchmarks used below — sourced from commonly-cited
# 2026 dental industry ranges (general-dentistry production per chair hour, hygienist production
# per hour, and average vs. well-managed-practice no-show rates), not measured from this practice.
# Anything computed from these constants is explicitly an industry-benchmark estimate, not a
# measurement, and must stay labeled that way wherever it's shown.
DDS_RATE_PER_HOUR = 425.0  # midpoint of the commonly-cited $250-600/hr general-dentistry range
RDH_RATE_PER_HOUR = 150.0  # commonly-cited hygienist production-per-hour benchmark
BASELINE_NO_SHOW_RATE = 0.15  # commonly-cited industry-average dental no-show rate
AI_ASSISTED_NO_SHOW_RATE = 0.08  # commonly-cited well-managed-practice no-show rate


# The number callers actually dial — set via env var since it isn't stored anywhere else in this
# app (the real binding lives in LiveKit's own SIP trunk config, not our database). Used only for
# display in the call-history "To" column.
PRACTICE_PHONE_E164 = os.environ.get("PRACTICE_PHONE_NUMBER", "+14844818890")

_CALLER_ROOM_RE = re.compile(r"^call-_(\+\d{8,15})_")


def _format_phone_display(e164: str) -> str:
    """+12144039079 -> +1 (214) 403-9079. Falls back to the raw string for anything that isn't a
    plain 11-digit US/Canada number rather than guessing at other countries' formatting."""
    digits = e164.lstrip("+")
    if len(digits) == 11 and digits[0] == "1":
        return f"+1 ({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
    return e164


PRACTICE_PHONE_DISPLAY = _format_phone_display(PRACTICE_PHONE_E164)


def _last_agent_for(conversation_id: str) -> str | None:
    """Which of our internal agents (front_desk / scheduler / emergency_transfer) was active most
    recently in this call — used for the call-history table's agent filter. A call that never
    got handed off just stays "front_desk"; this reads it off the real turn log rather than
    tracking a separate "primary agent" field."""
    with _conn() as c:
        row = c.execute(
            "SELECT agent FROM turns WHERE conversation_id = ? ORDER BY seq DESC LIMIT 1", (conversation_id,)
        ).fetchone()
    return row["agent"] if row else None


def _caller_display(conversation_id: str, patient_id: int | None) -> dict:
    """What the call-history table and callback queue show for "who called": a real caller phone
    number when this was a genuine PSTN call (parsed from the room name LiveKit's dispatch rule
    generates, e.g. "call-_+12144039079_xyz" — there's no separate caller-ID field anywhere else
    to pull this from), the patient's name + chart number if one got identified during the call,
    or an honest "no match" / "internal test call" label rather than fabricating either."""
    phone_match = _CALLER_ROOM_RE.match(conversation_id)
    from_number = _format_phone_display(phone_match.group(1)) if phone_match else None

    caption = None
    if patient_id is not None:
        patient = get_patient(patient_id)
        if patient:
            caption = f"{patient['first_name']} {patient['last_name']} · chart #{patient_id}"
    if caption is None:
        caption = "No caller ID match" if from_number else "Internal test call"

    return {
        "from": from_number or "Browser test call",
        "to": PRACTICE_PHONE_DISPLAY,
        "caption": caption,
    }


def list_open_handoffs() -> list[dict]:
    """Every conversation still waiting on human attention — either a genuine callback/escalation
    request, or a booking still awaiting a provider's personal confirmation — not scoped to a
    single day (these can sit open across days), unlike the rest of the dashboard. This is the
    actionable worklist: everything a staff member needs, plus a ready-to-read `kind` ("callback"
    or "pending_approval") and `description`, without having to re-listen to the transcript first."""
    with _conn() as c:
        rows = c.execute(
            "SELECT id, started_at, reason_category, summary, handoff_notes, patient_id "
            "FROM conversations WHERE needs_human = 1 AND resolved_at IS NULL "
            "ORDER BY started_at DESC"
        ).fetchall()
        pending_by_conv: dict[str, sqlite3.Row] = {}
        for p in c.execute(
            "SELECT conversation_id, provider_id, appt_type_code FROM pending_appointment_requests "
            "WHERE status = 'pending' ORDER BY created_at DESC"
        ).fetchall():
            # Most recent pending request per conversation, in case a call somehow generated more
            # than one (last-write-wins, same as everywhere else this file dedupes by recency).
            pending_by_conv.setdefault(p["conversation_id"], p)
    result = []
    for r in rows:
        d = dict(r)
        patient = get_patient(d["patient_id"]) if d["patient_id"] else None
        d["patient_name"] = f"{patient['first_name']} {patient['last_name']}" if patient else None
        pending = pending_by_conv.get(d["id"])
        if d["handoff_notes"]:
            d["kind"] = "callback"
            d["description"] = d["handoff_notes"]
        elif pending:
            provider = get_provider(pending["provider_id"])
            appt_type = get_appointment_type(pending["appt_type_code"])
            provider_name = provider["name"] if provider else "the provider"
            appt_name = (appt_type["name"] if appt_type else "the appointment").lower()
            d["kind"] = "pending_approval"
            d["description"] = f"Pending {provider_name}'s confirmation for {appt_name}."
        else:
            d["kind"] = "callback"
            d["description"] = d["summary"] or "No notes captured for this handoff."
        result.append(d)
    return result


def get_calendar_day(day: date) -> dict:
    """Everything the console's Calendar screen needs for one day, laid out by provider
    ("operatory"): every real appointment (every one of which was booked through this agent — there
    is no manual-entry path in this app), every booking still awaiting a provider's personal
    confirmation (not yet a real appointments row — its time comes from its slot_id), and real
    open-chair-time/utilization figures computed off the same business-hours + block logic
    compute_slots uses, so the two can't disagree about what counts as open."""
    day_start = datetime.combine(day, datetime.min.time())
    day_end = day_start + timedelta(days=1)
    with _conn() as c:
        providers = [dict(r) for r in c.execute("SELECT * FROM providers ORDER BY id").fetchall()]
        appt_rows = c.execute(
            "SELECT a.*, p.first_name, p.last_name, t.name AS appt_type_name, t.is_urgent_slot "
            "FROM appointments a JOIN patients p ON p.id = a.patient_id "
            "JOIN appointment_types t ON t.code = a.appt_type_code "
            "WHERE a.start_at < ? AND a.end_at > ? AND a.status != 'cancelled' "
            "ORDER BY a.start_at",
            (day_end.isoformat(), day_start.isoformat()),
        ).fetchall()
        pending_rows = c.execute(
            "SELECT r.*, p.first_name, p.last_name, t.name AS appt_type_name, t.minutes "
            "FROM pending_appointment_requests r JOIN patients p ON p.id = r.patient_id "
            "JOIN appointment_types t ON t.code = r.appt_type_code "
            "WHERE r.status = 'pending' ORDER BY r.created_at DESC"
        ).fetchall()
        blocks_by_provider: dict[int, list[tuple[str, datetime, datetime]]] = {}
        for provider in providers:
            blocks_by_provider[provider["id"]] = [
                (r["kind"], datetime.fromisoformat(r["start_at"]), datetime.fromisoformat(r["end_at"]))
                for r in c.execute(
                    "SELECT kind, start_at, end_at FROM provider_blocks WHERE provider_id = ?",
                    (provider["id"],),
                ).fetchall()
            ]

    conv_ids = [r["conversation_id"] for r in appt_rows if r["conversation_id"]]
    codes_by_conv: dict[str, list[dict]] = {}
    if conv_ids:
        with _conn() as c:
            placeholders = ",".join("?" * len(conv_ids))
            for r in c.execute(
                f"SELECT conversation_id, code, description, rationale, is_primary FROM visit_codes "
                f"WHERE conversation_id IN ({placeholders}) ORDER BY is_primary DESC, id",
                conv_ids,
            ).fetchall():
                codes_by_conv.setdefault(r["conversation_id"], []).append(dict(r))

    appointments = []
    for r in appt_rows:
        d = dict(r)
        d["patient_name"] = f"{d.pop('first_name')} {d.pop('last_name')}"
        d["codes"] = codes_by_conv.get(d["conversation_id"], [])
        appointments.append(d)

    pending = []
    for r in pending_rows:
        d = dict(r)
        try:
            provider_id, start_at, _ = parse_slot_id(d["slot_id"], d["appt_type_code"])
        except (ValueError, KeyError):
            continue
        if not (day_start <= start_at < day_end):
            continue
        d["provider_id"] = provider_id
        d["start_at"] = start_at.isoformat()
        d["end_at"] = (start_at + timedelta(minutes=d["minutes"])).isoformat()
        d["patient_name"] = f"{d.pop('first_name')} {d.pop('last_name')}"
        pending.append(d)

    booked_minutes_by_provider: dict[int, float] = {}
    for a in appointments:
        start = datetime.fromisoformat(a["start_at"])
        end = datetime.fromisoformat(a["end_at"])
        overlap_start, overlap_end = max(start, day_start), min(end, day_end)
        booked_minutes_by_provider[a["provider_id"]] = booked_minutes_by_provider.get(
            a["provider_id"], 0
        ) + max(0, (overlap_end - overlap_start).total_seconds() / 60)

    total_open_minutes = 0.0
    total_window_minutes = 0.0
    for provider in providers:
        windows = _day_windows(day, blocks_by_provider[provider["id"]])
        window_minutes = sum((w_end - w_start).total_seconds() / 60 for w_start, w_end in windows)
        total_window_minutes += window_minutes
        total_open_minutes += max(0, window_minutes - booked_minutes_by_provider.get(provider["id"], 0))

    utilization_pct = (
        round(100 * (total_window_minutes - total_open_minutes) / total_window_minutes, 1)
        if total_window_minutes > 0
        else 0.0
    )

    # Unavailable blocks (a lunch break, a day off) clipped to this day, for the grid to shade —
    # 'available' blocks aren't shown as their own cells since they just widen the normal window.
    blocked = []
    for provider in providers:
        for kind, b_start, b_end in blocks_by_provider[provider["id"]]:
            if kind != "unavailable":
                continue
            overlap_start, overlap_end = max(b_start, day_start), min(b_end, day_end)
            if overlap_start < overlap_end:
                blocked.append(
                    {
                        "provider_id": provider["id"],
                        "start_at": overlap_start.isoformat(),
                        "end_at": overlap_end.isoformat(),
                    }
                )

    return {
        "date": day.isoformat(),
        "providers": providers,
        "appointments": appointments,
        "pending_requests": pending,
        "blocked": blocked,
        "stats": {
            "appointments_total": len(appointments),
            "unconfirmed": len(pending),
            "open_chair_minutes": round(total_open_minutes),
            "chair_utilization_pct": utilization_pct,
        },
    }


def get_calendar_summary(date_from: date, date_to: date) -> list[dict]:
    """Real appointment counts per day across the whole practice, for the calendar's Week/Month
    views — a much cheaper query than running get_calendar_day's full per-provider breakdown once
    per day just to draw a count badge."""
    day_start = datetime.combine(date_from, datetime.min.time())
    day_end = datetime.combine(date_to, datetime.min.time()) + timedelta(days=1)
    with _conn() as c:
        rows = c.execute(
            "SELECT date(start_at) AS day, COUNT(*) AS count FROM appointments "
            "WHERE start_at >= ? AND start_at < ? AND status != 'cancelled' GROUP BY date(start_at)",
            (day_start.isoformat(), day_end.isoformat()),
        ).fetchall()
    counts = {r["day"]: r["count"] for r in rows}
    result = []
    d = date_from
    while d <= date_to:
        result.append({"date": d.isoformat(), "count": counts.get(d.isoformat(), 0)})
        d += timedelta(days=1)
    return result


def get_dashboard_metrics(date_from: date, date_to: date | None = None) -> dict:
    """Everything the console's Dashboard screen needs for a range of calendar days (inclusive,
    date_from through date_to — a single day when date_to is omitted), in the practice's own
    timezone. Computed here in one place rather than the frontend stitching together several
    endpoints. Every figure is a real measurement from this database except
    chair_time.benchmark_incremental_*, which is an industry-benchmark projection (see the
    constants above) applied to real completed-appointment volume — it is not measured, and the
    frontend must label it as an estimate, not fold it into the "real" totals."""
    if date_to is None:
        date_to = date_from
    day_start = datetime.combine(date_from, datetime.min.time())
    day_end = datetime.combine(date_to, datetime.min.time()) + timedelta(days=1)
    day_start_iso, day_end_iso = day_start.isoformat(), day_end.isoformat()

    with _conn() as c:
        calls = c.execute(
            "SELECT id, outcome, needs_human, resolved_at, reason_category, summary, started_at, "
            "ended_at, patient_id "
            "FROM conversations WHERE started_at >= ? AND started_at < ? ORDER BY started_at",
            (day_start_iso, day_end_iso),
        ).fetchall()
        new_patients = c.execute(
            "SELECT COUNT(*) FROM patients WHERE created_at >= ? AND created_at < ?",
            (day_start_iso, day_end_iso),
        ).fetchone()[0]
        # Appointments whose visit falls that day, joined to the provider's credential so the
        # dollar conversion can apply the right per-hour rate (DDS vs. RDH).
        appts = c.execute(
            "SELECT a.status, a.start_at, a.end_at, p.credential "
            "FROM appointments a JOIN providers p ON p.id = a.provider_id "
            "WHERE a.start_at >= ? AND a.start_at < ? AND a.status != 'cancelled'",
            (day_start_iso, day_end_iso),
        ).fetchall()

    calls_answered = len(calls)
    appointments_booked = sum(1 for r in calls if r["outcome"] in ("booked", "rescheduled"))
    needs_human_total = sum(1 for r in calls if r["needs_human"])
    needs_human_open = sum(1 for r in calls if r["needs_human"] and not r["resolved_at"])

    calls_by_hour = [0] * 24
    for r in calls:
        calls_by_hour[datetime.fromisoformat(r["started_at"]).hour] += 1

    reason_counts = {k: 0 for k in REASON_CATEGORIES}
    for r in calls:
        if r["reason_category"] in reason_counts:
            reason_counts[r["reason_category"]] += 1
    tagged_total = sum(reason_counts.values())
    reason_breakdown = [
        {"category": k, "count": v, "pct": round(100 * v / tagged_total, 1) if tagged_total else 0.0}
        for k, v in reason_counts.items()
    ]

    booked_minutes = {"DDS": 0.0, "RDH": 0.0}
    completed_minutes = {"DDS": 0.0, "RDH": 0.0}
    for r in appts:
        mins = (datetime.fromisoformat(r["end_at"]) - datetime.fromisoformat(r["start_at"])).total_seconds() / 60
        cred = r["credential"] if r["credential"] in booked_minutes else "DDS"
        booked_minutes[cred] += mins
        if r["status"] == "completed":
            completed_minutes[cred] += mins

    rate = {"DDS": DDS_RATE_PER_HOUR, "RDH": RDH_RATE_PER_HOUR}
    booked_value = sum(booked_minutes[k] / 60 * rate[k] for k in rate)
    completed_value = sum(completed_minutes[k] / 60 * rate[k] for k in rate)
    completed_total_minutes = sum(completed_minutes.values())

    benchmark_incremental_minutes = completed_total_minutes * (BASELINE_NO_SHOW_RATE - AI_ASSISTED_NO_SHOW_RATE)
    blended_rate = (completed_value / (completed_total_minutes / 60)) if completed_total_minutes else (rate["DDS"] + rate["RDH"]) / 2
    benchmark_incremental_value = benchmark_incremental_minutes / 60 * blended_rate

    callback_queue = list_open_handoffs()
    oldest_waiting_minutes = None
    if callback_queue:
        oldest_started = min(datetime.fromisoformat(h["started_at"]) for h in callback_queue)
        oldest_waiting_minutes = round((practice_now() - oldest_started).total_seconds() / 60)

    return {
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "calls_answered": calls_answered,
        "appointments_booked": appointments_booked,
        "new_patients": new_patients,
        "needs_human_total": needs_human_total,
        "needs_human_open": needs_human_open,
        "oldest_waiting_minutes": oldest_waiting_minutes,
        "calls_by_hour": calls_by_hour,
        "reason_breakdown": reason_breakdown,
        "chair_time": {
            "booked_minutes": round(sum(booked_minutes.values())),
            "completed_minutes": round(completed_total_minutes),
            "booked_value": round(booked_value),
            "completed_value": round(completed_value),
            "benchmark_incremental_minutes": round(benchmark_incremental_minutes),
            "benchmark_incremental_value": round(benchmark_incremental_value),
        },
        "recent_calls": [
            {
                "id": r["id"],
                "started_at": r["started_at"],
                "duration_seconds": (
                    round((datetime.fromisoformat(r["ended_at"]) - datetime.fromisoformat(r["started_at"])).total_seconds())
                    if r["ended_at"]
                    else None
                ),
                "outcome": r["outcome"],
                "needs_human": bool(r["needs_human"]),
                "resolved": bool(r["resolved_at"]),
                "reason_category": r["reason_category"],
                "summary": r["summary"],
                "agent": _last_agent_for(r["id"]),
                **_caller_display(r["id"], r["patient_id"]),
            }
            for r in reversed(calls)
        ],
        # Not day-scoped, unlike everything above — a callback can still be open days later, so
        # this is the full current worklist, not "today's."
        "callback_queue": [
            {**h, **_caller_display(h["id"], h["patient_id"])} for h in callback_queue
        ],
    }


# ─── providers (roster + calendar connection) ──────────────────────────────


def list_providers() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM providers ORDER BY id").fetchall()
    return [
        {**dict(r), "calendar_connected": bool(r["google_refresh_token"])}
        for r in rows
    ]


def get_provider(provider_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
    return dict(row) if row else None


def get_provider_by_mobile_phone(mobile_phone: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM providers WHERE mobile_phone = ?", (mobile_phone,)).fetchone()
    return dict(row) if row else None


def resolve_provider_name(name: str) -> dict | None:
    """Best-effort match of a caller-given provider name against the roster: exact
    (case-insensitive) match first, then a substring match either direction (so "Kayla" matches
    "Kayla R.", "Dr. Quack" matches "Quack"). Returns None rather than guessing when nothing
    reasonably unique matches — get_availability turns that into a clear error instead of
    silently searching a made-up provider and reporting a false "no availability"."""
    key = name.strip().lower()
    if not key:
        return None
    with _conn() as c:
        providers = [dict(r) for r in c.execute("SELECT * FROM providers").fetchall()]
    for p in providers:
        if p["name"].strip().lower() == key:
            return p
    candidates = [p for p in providers if key in p["name"].lower() or p["name"].lower() in key]
    return candidates[0] if len(candidates) == 1 else None


_DR_ABBREV_RE = re.compile(r"^(dr)\.?\s+", re.IGNORECASE)


def _normalize_provider_name(name: str) -> str:
    """Expands a leading "Dr."/"Dr" abbreviation to "Doctor" — TTS reliably mispronounces the
    abbreviation as "Drive" (the street-name reading), which is exactly what got reported from a
    live call. Spelling it out at the source fixes it everywhere the name is used: spoken
    responses, SMS, calendar events, console display — not just wherever it's spoken."""
    return _DR_ABBREV_RE.sub("Doctor ", name, count=1)


def create_provider(
    name: str, credential: str, specialization: str = "", email: str = "", mobile_phone: str = ""
) -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO providers (name, credential, specialization, email, mobile_phone) VALUES (?, ?, ?, ?, ?)",
            (_normalize_provider_name(name), credential, specialization or None, email or None, mobile_phone or None),
        )
        return cur.lastrowid


def update_provider(
    provider_id: int,
    name: str | None = None,
    credential: str | None = None,
    specialization: str | None = None,
    mobile_phone: str | None = None,
) -> None:
    if name is not None:
        name = _normalize_provider_name(name)
    fields, params = [], []
    for col, val in (
        ("name", name),
        ("credential", credential),
        ("specialization", specialization),
        ("mobile_phone", mobile_phone),
    ):
        if val is not None:
            fields.append(f"{col} = ?")
            params.append(val)
    if not fields:
        return
    params.append(provider_id)
    with _conn() as c:
        c.execute(f"UPDATE providers SET {', '.join(fields)} WHERE id = ?", params)


def delete_provider(provider_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM providers WHERE id = ?", (provider_id,))


def set_provider_email(provider_id: int, email: str) -> None:
    with _conn() as c:
        c.execute("UPDATE providers SET email = ? WHERE id = ?", (email, provider_id))


def save_provider_google_token(provider_id: int, refresh_token: str) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE providers SET google_refresh_token = ?, calendar_connected_at = ? WHERE id = ?",
            (refresh_token, datetime.now().isoformat(), provider_id),
        )


def disconnect_provider_calendar(provider_id: int) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE providers SET google_refresh_token = NULL, calendar_connected_at = NULL WHERE id = ?",
            (provider_id,),
        )


def list_provider_appointments(provider_id: int, limit: int = 15) -> list[dict]:
    """Recent bookings for one provider — who, what, when, and when it was booked — shown in the
    console so a dentist can see activity without opening the mock-PMS calendar directly."""
    with _conn() as c:
        rows = c.execute(
            "SELECT a.id, a.start_at, a.end_at, a.status, a.created_at, "
            "t.name AS appt_type_name, p.first_name, p.last_name "
            "FROM appointments a "
            "JOIN appointment_types t ON t.code = a.appt_type_code "
            "JOIN patients p ON p.id = a.patient_id "
            "WHERE a.provider_id = ? "
            "ORDER BY a.created_at IS NULL, a.created_at DESC, a.start_at DESC "
            "LIMIT ?",
            (provider_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


# ─── provider availability overrides (block / open time without touching Calendar) ────────────


def list_provider_blocks(provider_id: int) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM provider_blocks WHERE provider_id = ? ORDER BY start_at", (provider_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_provider_block(block_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM provider_blocks WHERE id = ?", (block_id,)).fetchone()
    return dict(row) if row else None


def create_provider_block(provider_id: int, kind: str, start_at: str, end_at: str, reason: str = "") -> int:
    if kind not in ("available", "unavailable"):
        raise ValueError("kind must be 'available' or 'unavailable'")
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO provider_blocks (provider_id, kind, start_at, end_at, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (provider_id, kind, start_at, end_at, reason or None, datetime.now().isoformat()),
        )
        return cur.lastrowid


def delete_provider_block(block_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM provider_blocks WHERE id = ?", (block_id,))


# ─── Agent Studio Phase 2: custom webhook skills + custom agents ──────────────────────────────

BUILT_IN_AGENT_IDS = {"front_desk", "scheduler", "emergency_transfer"}

_SKILL_SECRET_COLS = ("auth_password", "auth_token")


def _redact_skill(row: dict) -> dict:
    return {**row, **{col: ("•••" if row.get(col) else None) for col in _SKILL_SECRET_COLS}}


def create_custom_skill(
    name: str,
    description: str,
    webhook_url: str,
    auth_type: str = "none",
    auth_username: str = "",
    auth_password: str = "",
    auth_token: str = "",
    params: list[dict] | None = None,
) -> int:
    if auth_type not in ("none", "basic", "bearer"):
        raise ValueError("auth_type must be 'none', 'basic', or 'bearer'")
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO custom_skills "
            "(name, description, webhook_url, auth_type, auth_username, auth_password, auth_token, params, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                name,
                description,
                webhook_url,
                auth_type,
                auth_username or None,
                auth_password or None,
                auth_token or None,
                json.dumps(params or []),
                datetime.now().isoformat(),
            ),
        )
        return cur.lastrowid


def list_custom_skills(include_secrets: bool = False) -> list[dict]:
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM custom_skills ORDER BY name").fetchall()]
    return rows if include_secrets else [_redact_skill(r) for r in rows]


def get_custom_skill(skill_id: int, include_secrets: bool = True) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM custom_skills WHERE id = ?", (skill_id,)).fetchone()
    if row is None:
        return None
    return dict(row) if include_secrets else _redact_skill(dict(row))


def delete_custom_skill(skill_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM agent_skill_links WHERE skill_id = ?", (skill_id,))
        c.execute("DELETE FROM custom_skills WHERE id = ?", (skill_id,))


def create_custom_agent(agent_id: str, name: str, description: str, instructions: str) -> None:
    if agent_id in BUILT_IN_AGENT_IDS:
        raise ValueError(f"'{agent_id}' is a built-in agent id and can't be reused")
    with _conn() as c:
        c.execute(
            "INSERT INTO custom_agents (id, name, description, instructions, created_at) VALUES (?, ?, ?, ?, ?)",
            (agent_id, name, description, instructions, datetime.now().isoformat()),
        )


def list_custom_agents() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM custom_agents ORDER BY name").fetchall()
    return [dict(r) for r in rows]


def get_custom_agent(agent_id: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM custom_agents WHERE id = ?", (agent_id,)).fetchone()
    return dict(row) if row else None


def delete_custom_agent(agent_id: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM agent_skill_links WHERE agent_id = ?", (agent_id,))
        c.execute("DELETE FROM agent_handoff_links WHERE from_agent_id = ? OR to_agent_id = ?", (agent_id, agent_id))
        c.execute("DELETE FROM custom_agents WHERE id = ?", (agent_id,))


def link_skill(agent_id: str, skill_id: int) -> None:
    with _conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO agent_skill_links (agent_id, skill_id) VALUES (?, ?)", (agent_id, skill_id)
        )


def unlink_skill(agent_id: str, skill_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM agent_skill_links WHERE agent_id = ? AND skill_id = ?", (agent_id, skill_id))


def list_skills_for_agent(agent_id: str, include_secrets: bool = False) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT s.* FROM custom_skills s JOIN agent_skill_links l ON l.skill_id = s.id "
            "WHERE l.agent_id = ? ORDER BY s.name",
            (agent_id,),
        ).fetchall()
    rows = [dict(r) for r in rows]
    return rows if include_secrets else [_redact_skill(r) for r in rows]


def list_all_skill_links() -> dict[str, list[int]]:
    """agent_id -> [skill_id, ...], for building the merged Agent Studio view in one query."""
    with _conn() as c:
        rows = c.execute("SELECT agent_id, skill_id FROM agent_skill_links").fetchall()
    out: dict[str, list[int]] = {}
    for r in rows:
        out.setdefault(r["agent_id"], []).append(r["skill_id"])
    return out


def link_handoff(from_agent_id: str, to_agent_id: str, condition: str) -> None:
    with _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO agent_handoff_links (from_agent_id, to_agent_id, condition, created_at) "
            "VALUES (?, ?, ?, ?)",
            (from_agent_id, to_agent_id, condition, datetime.now().isoformat()),
        )


def unlink_handoff(from_agent_id: str, to_agent_id: str) -> None:
    with _conn() as c:
        c.execute(
            "DELETE FROM agent_handoff_links WHERE from_agent_id = ? AND to_agent_id = ?",
            (from_agent_id, to_agent_id),
        )


def list_handoffs_from_agent(agent_id: str) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT to_agent_id, condition FROM agent_handoff_links WHERE from_agent_id = ?", (agent_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def list_all_handoff_links() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT from_agent_id, to_agent_id, condition FROM agent_handoff_links").fetchall()
    return [dict(r) for r in rows]


# ─── pending appointment requests (SMS provider approval) ─────────────────────────────────────

PENDING_REQUEST_EXPIRY_HOURS = 24


def _generate_short_code(c: sqlite3.Connection) -> str:
    """A short numeric code a provider includes in their SMS reply (e.g. "YES 4821") so it's
    unambiguous which pending request they mean when more than one is outstanding at once."""
    import random

    for _ in range(20):
        code = str(random.randint(1000, 9999))
        if c.execute("SELECT 1 FROM pending_appointment_requests WHERE short_code = ?", (code,)).fetchone() is None:
            return code
    raise RuntimeError("could not generate a unique short_code after 20 attempts")


def create_pending_request(
    conversation_id: str, patient_id: int, provider_id: int, appt_type_code: str, slot_id: str, note: str = ""
) -> dict:
    with _conn() as c:
        short_code = _generate_short_code(c)
        cur = c.execute(
            "INSERT INTO pending_appointment_requests "
            "(short_code, conversation_id, patient_id, provider_id, appt_type_code, slot_id, note, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
            (short_code, conversation_id, patient_id, provider_id, appt_type_code, slot_id, note, practice_now().isoformat()),
        )
        return {"id": cur.lastrowid, "short_code": short_code}


def _row_to_pending(row: sqlite3.Row) -> dict:
    d = dict(row)
    if d["status"] == "pending":
        created = datetime.fromisoformat(d["created_at"])
        if practice_now() - created > timedelta(hours=PENDING_REQUEST_EXPIRY_HOURS):
            d["status"] = "expired"
    return d


def get_pending_request_by_code(short_code: str) -> dict | None:
    with _conn() as c:
        row = c.execute(
            "SELECT * FROM pending_appointment_requests WHERE short_code = ?", (short_code,)
        ).fetchone()
    return _row_to_pending(row) if row else None


def get_pending_request(request_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM pending_appointment_requests WHERE id = ?", (request_id,)).fetchone()
    return _row_to_pending(row) if row else None


def resolve_pending_request(request_id: int, status: str) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE pending_appointment_requests SET status = ?, resolved_at = ? WHERE id = ?",
            (status, practice_now().isoformat(), request_id),
        )


def list_pending_requests_for_provider(provider_id: int, limit: int = 15) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT r.*, t.name AS appt_type_name, p.first_name, p.last_name "
            "FROM pending_appointment_requests r "
            "JOIN appointment_types t ON t.code = r.appt_type_code "
            "JOIN patients p ON p.id = r.patient_id "
            "WHERE r.provider_id = ? ORDER BY r.created_at DESC LIMIT ?",
            (provider_id, limit),
        ).fetchall()
    return [_row_to_pending(r) for r in rows]
