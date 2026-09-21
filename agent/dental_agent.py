"""The dental front-desk agents: multi-agent handoff structure using LiveKit's native
agent-handoff primitive (Agent -> Agent, with shared chat context).

FrontDeskAgent  — greets, answers FAQ/insurance/fee questions, runs triage, routes to booking.
SchedulerAgent  — patient lookup/create, availability, book/reschedule/cancel, list appointments.
EmergencyTransferAgent — reached only via a deterministic handoff when triage returns EMERGENT.
                          Has zero booking tools: the "no booking after EMERGENT" rule from the
                          PRD is enforced structurally (the tools don't exist on this agent) rather
                          than by a runtime flag the model could talk its way around.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import date, datetime
from typing import Awaitable, Callable, Literal, Optional

from livekit.agents import Agent, RunContext, function_tool
from livekit.agents.llm import ToolError

import custom_skills
import email_notify
import gcal
import sms
import store
import triage

logger = logging.getLogger("voice-agent")

# Where the provider-approval SMS points a tap-to-confirm link — separate process from the
# server, so it doesn't know its own public URL otherwise.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000")

BUILT_IN_DISPLAY_NAMES = {
    "front_desk": "Front Desk agent",
    "scheduler": "Scheduler agent",
    "emergency_transfer": "Emergency Transfer agent",
}


def _display_name(agent_id: str) -> str:
    if agent_id in BUILT_IN_DISPLAY_NAMES:
        return BUILT_IN_DISPLAY_NAMES[agent_id]
    custom = store.get_custom_agent(agent_id)
    return custom["name"] if custom else agent_id


def instantiate_agent(agent_id: str, shared: "SharedState", chat_ctx=None) -> Agent:
    """Resolve a handoff target by id — a built-in agent class, or a console-created custom
    agent (Agent Studio Phase 2). Used both for the fixed handoffs wired in code below and for
    any handoff a user has added between agents in the console."""
    if agent_id == "front_desk":
        return FrontDeskAgent(shared, chat_ctx=chat_ctx)
    if agent_id == "scheduler":
        return SchedulerAgent(shared, chat_ctx=chat_ctx)
    if agent_id == "emergency_transfer":
        return EmergencyTransferAgent(shared, chat_ctx=chat_ctx)
    return DynamicAgent(agent_id, shared, chat_ctx=chat_ctx)


def _dynamic_tools_for(agent_id: str, shared: "SharedState") -> list:
    return custom_skills.build_dynamic_tools(
        agent_id,
        shared.conversation_id,
        _display_name,
        lambda to_id, chat_ctx: instantiate_agent(to_id, shared, chat_ctx),
    )


def _grounded_instructions(role: str) -> str:
    """The stored prompt plus the real current date and time, in the practice's own timezone
    (Pacific) — not the server's (Render runs in UTC, and date.today()/datetime.now() gave the
    model the wrong calendar day for a chunk of every evening, plus no way to know that a slot
    earlier today had already passed). The model otherwise has no way to know "today" and has to
    guess, which produced malformed (e.g. inverted) date ranges passed to get_availability that
    silently returned zero slots and got misread as "fully booked"."""
    now = store.practice_now()
    today = now.date()
    return (
        f"{store.get_agent_config(role)}\n\n"
        f"Right now it's {now.strftime('%-I:%M %p')} on {today.strftime('%A')}, {today.isoformat()} "
        "(Pacific time — the practice's own timezone). Use this as the ground "
        "truth for any relative date the caller gives you (e.g. \"next Tuesday\", \"in two weeks\")."
    )


class SharedState:
    """Carried across handoffs within one call — conversation id and the identified patient."""

    def __init__(self, conversation_id: str):
        self.conversation_id = conversation_id
        self.matched_patient_id: Optional[int] = None
        # The person on the phone, not necessarily the patient (they might be booking for someone
        # else) — captured by the front desk for a natural, personalized handoff greeting.
        self.caller_name: Optional[str] = None
        self.current_agent = "front_desk"
        # Set by agent.py's entrypoint once the session/room exist — lets end_conversation
        # actually hang up (delete the room) instead of leaving the call connected until the
        # caller manually hangs up on their end.
        self.on_ended: Optional[Callable[[], Awaitable[None]]] = None


def _fmt_dt(dt: datetime) -> str:
    return dt.strftime("%a %b %-d at %-I:%M %p")


def _record(shared: SharedState, tool: str, args: dict, status: str, detail: str) -> None:
    store.add_action(shared.conversation_id, tool, args, status, detail)


async def _do_classify_urgency(shared: SharedState, symptoms_description: str) -> triage.Triage:
    result = await triage.classify_urgency(shared.conversation_id, symptoms_description)
    _record(
        shared,
        "classify_urgency",
        {"symptoms_description": symptoms_description},
        "ok",
        f"{result.level} ({result.decided_by}: {result.matched_rule})",
    )
    return result


def _do_check_insurance(shared: SharedState, carrier_name: str) -> str:
    resolved = store.check_insurance_participation(carrier_name)
    if resolved is None:
        _record(shared, "check_insurance_participation", {"carrier_name": carrier_name}, "ok", "unrecognized")
        return (
            f"\"{carrier_name}\" isn't a carrier we have on file to verify. Don't tell the caller "
            "they're out of network — say we can't confirm that one and offer a treatment "
            "coordinator callback to check."
        )
    _record(
        shared, "check_insurance_participation", {"carrier_name": carrier_name}, "ok",
        f"{resolved['display']}: {'in' if resolved['in_network'] else 'out of'} network",
    )
    if resolved["in_network"]:
        return f"In network with {resolved['display']} at this location."
    return f"Not in network with {resolved['display']} at this location — offer a treatment coordinator callback."


def _do_get_fee_range(shared: SharedState, procedure: str) -> str:
    rng = store.get_fee_range(procedure)
    _record(shared, "get_fee_range", {"procedure": procedure}, "ok", str(rng))
    if rng is None:
        return "No standard range on file for that procedure. Offer a treatment coordinator callback."
    return f"Typically between ${rng[0]} and ${rng[1]}. Always offer a treatment coordinator callback for an exact figure."


_PLAUSIBLE_SPECIALIZATION = re.compile(r"^[a-z][a-z '\-]*$")


def _do_list_providers(shared: SharedState, specialization: str) -> str:
    providers = store.list_providers()
    key = specialization.strip().lower()
    # Defensive: observed in production, the model has twice hallucinated a leaked formatting
    # token (e.g. "</antml_parameter>\n") into this optional argument instead of leaving it blank
    # — anything that doesn't look like a plausible specialization word is treated as no filter
    # rather than being matched literally, which would silently zero out the whole roster and get
    # misread as "no such provider."
    if key and not _PLAUSIBLE_SPECIALIZATION.match(key):
        key = ""
    if key:
        providers = [p for p in providers if p["specialization"] and key in p["specialization"].lower()]
    _record(shared, "list_providers", {"specialization": specialization}, "ok", f"{len(providers)} matched")
    if not providers:
        return "No providers matched. Offer a callback so the front desk can advise."
    lines = [f"- {p['name']} ({p['credential']}): {p['specialization'] or 'general'}" for p in providers]
    return "Providers:\n" + "\n".join(lines)


def _build_handoff_notes(shared: SharedState, reason: str, best_number: str | None = None) -> str:
    """Assembles what a human needs to call this patient back knowledgeably: why the call is
    escalating, who the patient is and their number (if identified), and whatever booking context
    — appointment type, dates, provider — came up before the handoff. Pulled straight from the
    real tool-call log and patient record rather than asked of the model again, so this never
    depends on an extra LLM turn, including the exact moment the model itself might be
    unreachable."""
    parts = [reason]
    phone = best_number
    if shared.matched_patient_id is not None:
        patient = store.get_patient(shared.matched_patient_id)
        if patient:
            name = f"{patient['first_name']} {patient['last_name']}"
            phone = phone or patient.get("mobile_phone")
            parts.append(f"Patient: {name}" + (f" ({phone})" if phone else " (no number on file)") + ".")
    elif phone:
        parts.append(f"Callback number: {phone}.")
    ctx = store.get_last_booking_context(shared.conversation_id)
    if ctx:
        bits = []
        if ctx.get("appointment_type"):
            appt_type = store.get_appointment_type(ctx["appointment_type"])
            bits.append(appt_type["name"] if appt_type else ctx["appointment_type"])
        if ctx.get("earliest_date") or ctx.get("latest_date"):
            bits.append(f"looking for {ctx.get('earliest_date') or '?'} to {ctx.get('latest_date') or '?'}")
        if ctx.get("provider_name"):
            bits.append(f"with {ctx['provider_name']}")
        if bits:
            parts.append("Was discussing: " + ", ".join(bits) + ".")
    return " ".join(parts)


def _do_request_callback(shared: SharedState, reason: str, best_number: str, preferred_time: Optional[str]) -> str:
    store.flag_needs_human(shared.conversation_id)
    store.set_handoff_notes(
        shared.conversation_id,
        _build_handoff_notes(shared, reason, best_number)
        + (f" Preferred callback time: {preferred_time}." if preferred_time else ""),
    )
    _record(
        shared,
        "request_callback",
        {"reason": reason, "best_number": best_number, "preferred_time": preferred_time},
        "ok",
        f"Callback requested: {reason}",
    )
    return "Callback request recorded. Let the caller know the front desk will call them back."


def _do_transfer_to_human(shared: SharedState, reason: str, target: str) -> str:
    store.flag_needs_human(shared.conversation_id)
    store.set_handoff_notes(shared.conversation_id, _build_handoff_notes(shared, reason))
    _record(shared, "transfer_to_human", {"reason": reason, "target": target}, "ok", f"Escalated to {target}: {reason}")
    return (
        f"Escalation logged for {target}. Tell the caller a team member will reach out shortly, "
        "since this demo can't place a real transfer."
    )


def _do_end_conversation(shared: SharedState, outcome: str, summary: str, reason_category: str | None = None) -> str:
    try:
        store.end_conversation(shared.conversation_id, outcome, summary, reason_category)
        if outcome in ("callback", "escalated"):
            # Covers the case where the model ends the call this way directly, without ever calling
            # transfer_to_human/request_callback first — still worth a real handoff note, not just
            # the free-text summary, since a human reading the queue needs the same structured
            # context (who, what they wanted, what was already discussed) either way.
            store.set_handoff_notes(shared.conversation_id, _build_handoff_notes(shared, summary))
        _record(shared, "end_conversation", {"outcome": outcome, "reason_category": reason_category}, "ok", summary)
    except Exception:
        # A persistence failure here must not leave the caller connected to the room forever —
        # on_ended() (scheduled in the finally below, regardless) still hangs up either way.
        logger.warning("failed to persist end_conversation for a completed call", exc_info=True)
    finally:
        if shared.on_ended:
            # Scheduled, not awaited: this runs inside a tool call, and the model's goodbye was
            # already spoken in the turn before this tool was called (per every end_conversation
            # docstring) — on_ended itself waits for the session to go fully idle before hanging up,
            # so scheduling it here rather than blocking this call doesn't risk cutting anything off.
            asyncio.create_task(shared.on_ended())
    return "Conversation closed."


class FrontDeskAgent(Agent):
    def __init__(self, shared: SharedState, chat_ctx=None):
        super().__init__(
            instructions=_grounded_instructions("front_desk"),
            chat_ctx=chat_ctx,
            tools=_dynamic_tools_for("front_desk", shared),
        )
        self.shared = shared
        self.shared.current_agent = "front_desk"

    @function_tool()
    async def record_caller_name(self, context: RunContext, first_name: str) -> str:
        """Record the caller's first name for a natural, personalized handoff — this is who
        you're speaking with, not necessarily who the appointment ends up being for. Call this
        once, right after your greeting, as soon as the caller gives their name.

        Args:
            first_name: The caller's first name, as they said it.
        """
        self.shared.caller_name = first_name.strip()
        _record(self.shared, "record_caller_name", {"first_name": first_name}, "ok", f"Caller: {first_name.strip()}")
        return f"Got it, {first_name.strip()}."

    @function_tool()
    async def check_insurance_participation(self, context: RunContext, carrier_name: str) -> str:
        """Say whether this location is in network with the named insurance carrier. Does not check
        the caller's individual eligibility or benefits.

        Args:
            carrier_name: The insurance carrier's name as the caller said it.
        """
        return _do_check_insurance(self.shared, carrier_name)

    @function_tool()
    async def get_fee_range(self, context: RunContext, procedure: str) -> str:
        """Give the typical fee range for a common procedure, for patients without insurance. Always
        say 'typically' and offer a treatment coordinator callback for an exact figure.

        Args:
            procedure: The procedure name, e.g. "crown", "cleaning", "extraction".
        """
        return _do_get_fee_range(self.shared, procedure)

    @function_tool()
    async def list_providers(self, context: RunContext, specialization: str = "") -> str:
        """List the practice's dentists/hygienists and their specialization. Use this if the caller
        asks about a specific kind of specialist (e.g. orthodontics, pediatric dentistry) so you can
        tell them who handles that, before or instead of booking. This filters by specialization
        keyword only — it does not search by a provider's name. If the caller names a specific
        provider, don't call this to check they exist; hand off to booking and let get_availability
        (which validates the name against the real roster) handle it.

        Args:
            specialization: A specialization keyword to filter by (e.g. "orthodontics"). Leave blank
                to list everyone.
        """
        return _do_list_providers(self.shared, specialization)

    @function_tool()
    async def classify_urgency(self, context: RunContext, symptoms_description: str):
        """Classify a dental complaint as EMERGENT, URGENT or ROUTINE. Call this before booking
        whenever the caller describes pain, swelling, bleeding, trauma or a lost tooth.

        Args:
            symptoms_description: The caller's description of their symptoms, in their own words.
        """
        # classify_urgency makes a second, sequential Claude call when no deterministic rule
        # fires — real added latency inside one turn. Left silent, that reads as the call having
        # gone dead; this fills the gap instead of just waiting on it.
        async with context.with_filler("Let me check on that.", delay=1.5):
            result = await _do_classify_urgency(self.shared, symptoms_description)
        if result.level == "EMERGENT":
            self.shared.current_agent = "emergency_transfer"
            return EmergencyTransferAgent(self.shared, chat_ctx=self.chat_ctx), None
        return f"Triage level: {result.level}. {result.instruction}"

    @function_tool()
    async def start_booking(self, context: RunContext):
        """Hand off to the scheduling assistant to look up or create the patient and book,
        reschedule, cancel, or list appointments. Call this as soon as the caller wants to do any
        of those things."""
        self.shared.current_agent = "scheduler"
        # No message here — SchedulerAgent.on_enter() speaks a guaranteed greeting itself, so
        # returning one here too would just double it up.
        return SchedulerAgent(self.shared, chat_ctx=self.chat_ctx), None

    @function_tool()
    async def transfer_to_human(
        self, context: RunContext, reason: str, target: Literal["front_desk", "on_call_clinical", "practice_manager"]
    ) -> str:
        """Hand the caller to a person. This demo has no real phone transfer wired up — it records
        the escalation and flags the conversation for a human to call the caller back.

        Args:
            reason: Why the caller needs a human.
            target: Which escalation target this should go to.
        """
        return _do_transfer_to_human(self.shared, reason, target)

    @function_tool()
    async def request_callback(
        self, context: RunContext, reason: str, best_number: str, preferred_time: Optional[str] = None
    ) -> str:
        """Record a request for the front desk to call the patient back.

        Args:
            reason: What the callback is about.
            best_number: Best phone number to reach the caller.
            preferred_time: Caller's preferred callback time, if given.
        """
        return _do_request_callback(self.shared, reason, best_number, preferred_time)

    @function_tool()
    async def end_conversation(
        self,
        context: RunContext,
        outcome: Literal["answered", "escalated", "callback", "abandoned"],
        summary: str,
    ) -> str:
        """End the conversation after saying goodbye. Summarise in two sentences without any dates
        of birth, member IDs or phone numbers.

        Args:
            outcome: The overall outcome of this call.
            summary: A short, PHI-free summary of what happened.
        """
        return _do_end_conversation(self.shared, outcome, summary)


class SchedulerAgent(Agent):
    def __init__(self, shared: SharedState, chat_ctx=None):
        super().__init__(
            instructions=_grounded_instructions("scheduler"),
            chat_ctx=chat_ctx,
            tools=_dynamic_tools_for("scheduler", shared),
        )
        self.shared = shared
        self.shared.current_agent = "scheduler"

    async def on_enter(self) -> None:
        """A guaranteed, LLM-independent line the instant this handoff lands, that goes straight
        into the next question instead of triggering a second LLM turn. An earlier version of
        this called session.generate_reply() after the acknowledgment — with no specific
        question to continue, the model would re-introduce itself instead of picking up where
        the front desk left off, which is what caused the "repeated greeting" bug. session.say()
        also doesn't wait on the LLM at all, so the caller always hears this immediately rather
        than whenever the next generation happens to finish.

        Uses the caller's name if the front desk captured one, since by this point they may well
        have given it — a plain "let me pull that up" the whole time reads as less natural once
        that information already exists."""
        name = self.shared.caller_name
        if name:
            greeting = f"Thanks, {name} — I can help get that appointment set up. Is this for you, or for someone else?"
        else:
            greeting = "Sure — let me pull that up. Is this appointment for you, or for someone else?"
        await self.session.say(greeting, allow_interruptions=True)

    @function_tool()
    async def lookup_patient(
        self, context: RunContext, first_name: str, last_name: str, date_of_birth: str
    ) -> str:
        """Find an existing patient by first name, last name and date of birth (YYYY-MM-DD).
        Confirm identity with a yes/no question if needed — never read the date of birth back.

        Args:
            first_name: Patient's first name.
            last_name: Patient's last name.
            date_of_birth: Patient's date of birth, formatted YYYY-MM-DD.
        """
        matches = store.find_patients(first_name, last_name, date_of_birth)
        if len(matches) == 1:
            patient_id = matches[0].id
            self.shared.matched_patient_id = patient_id
            store.set_conversation_patient(self.shared.conversation_id, patient_id)
            detail = f"Matched patient #{patient_id} ({first_name} {last_name[0]}.)"
            _record(self.shared, "lookup_patient", {"first_name": first_name, "last_name": last_name}, "ok", detail)

            reply = [f"Found the patient on file. {detail}."]
            patient = store.get_patient(patient_id)
            if patient and patient.get("mobile_phone"):
                # Confirm what's on file rather than blindly re-collecting it — but never read a
                # full number back; the last 4 digits are enough for the caller to recognize it.
                reply.append(
                    f"On file, their mobile number ends in {patient['mobile_phone'][-4:]}. Ask if "
                    "that's still the best number rather than asking for a new one from scratch — "
                    "if they give a different number, call update_patient_contact_info with it."
                )
            last_visit = store.get_last_visit(patient_id)
            if last_visit:
                when = _fmt_dt(datetime.fromisoformat(last_visit["start_at"]))
                reply.append(
                    f"Their most recent visit on file was a {last_visit['appt_type_name']} on {when} "
                    f"({last_visit['status']}). Once you've heard why they're calling today, if it "
                    "plausibly relates, ask naturally whether this is a follow-up to that — don't lead "
                    "with it before hearing their reason for calling, and don't mention it at all if it "
                    "clearly doesn't relate."
                )
            return " ".join(reply)
        if len(matches) == 0:
            _record(self.shared, "lookup_patient", {"first_name": first_name, "last_name": last_name}, "ok", "No match")
            return "No matching patient found. Offer to create a new patient record or transfer to the front desk."
        _record(self.shared, "lookup_patient", {"first_name": first_name, "last_name": last_name}, "ok", f"{len(matches)} matches")
        return f"Found {len(matches)} possible matches. Ask a clarifying question before proceeding."

    @function_tool()
    async def update_patient_contact_info(
        self,
        context: RunContext,
        mobile_phone: Optional[str] = None,
        email: Optional[str] = None,
    ) -> str:
        """Update the current patient's mobile number and/or email on their existing record —
        use this when a returning patient says their contact info from lookup_patient has
        changed, instead of creating a new patient record. Requires a patient to already be
        looked up or created this call.

        Args:
            mobile_phone: The patient's corrected mobile number, if it changed.
            email: The patient's corrected email address, if it changed.
        """
        if self.shared.matched_patient_id is None:
            raise ToolError("No patient is identified yet. Call lookup_patient or create_patient first.")
        store.update_patient(self.shared.matched_patient_id, mobile_phone=mobile_phone, email=email)
        _record(
            self.shared,
            "update_patient_contact_info",
            {"mobile_phone": mobile_phone, "email": email},
            "ok",
            f"Updated contact info for patient #{self.shared.matched_patient_id}",
        )
        return "Updated."

    @function_tool()
    async def create_patient(
        self,
        context: RunContext,
        first_name: str,
        last_name: str,
        date_of_birth: str,
        mobile_phone: str,
        email: Optional[str] = None,
        insurance_carrier: Optional[str] = None,
    ) -> str:
        """Create a new patient record. Only call after the caller confirmed the spelling of their
        last name and their phone number. If a record with the same name and date of birth
        already exists, no duplicate is created — you'll be told to let the caller know they're
        already on file.

        Args:
            first_name: Patient's first name.
            last_name: Patient's last name.
            date_of_birth: Patient's date of birth, formatted YYYY-MM-DD.
            mobile_phone: Patient's mobile phone number.
            email: Patient's email address, if given.
            insurance_carrier: Patient's insurance carrier, if given.
        """
        if insurance_carrier:
            # Store the canonical carrier name (e.g. "Delta Dental PPO") rather than however the
            # caller happened to phrase it ("just Delta") — keeps records consistent and matches
            # what check_insurance_participation reports elsewhere in the call.
            resolved = store.resolve_carrier_name(insurance_carrier)
            if resolved:
                insurance_carrier = resolved["display"]
        result = store.create_patient(first_name, last_name, date_of_birth, mobile_phone, email, insurance_carrier)
        patient_id = result["patient_id"]
        self.shared.matched_patient_id = patient_id
        store.set_conversation_patient(self.shared.conversation_id, patient_id)
        if not result["created"]:
            _record(
                self.shared,
                "create_patient",
                {"first_name": first_name, "last_name": last_name},
                "ok",
                f"Already on file as patient #{patient_id} ({first_name} {last_name}) — no duplicate created",
            )
            return (
                f"A record already exists for {first_name} {last_name} with that date of birth "
                f"(#{patient_id}) — no new record was created. Tell the caller their information "
                "is already on file and continue with booking."
            )
        _record(
            self.shared,
            "create_patient",
            {"first_name": first_name, "last_name": last_name},
            "ok",
            f"Created patient #{patient_id} ({first_name} {last_name})",
        )
        return f"New patient record created (#{patient_id})."

    @function_tool()
    async def list_providers(self, context: RunContext, specialization: str = "") -> str:
        """List the practice's dentists/hygienists and their specialization, so you can route the
        caller to whichever one fits their need before checking availability. This filters by
        specialization keyword only — it does not search by a provider's name. If the caller
        already named a specific provider, don't call this to check they exist; call
        get_availability directly with provider_name set — it validates the name against the real
        roster and tells you if it doesn't match anyone, instead of you guessing here first.

        Args:
            specialization: A specialization keyword to filter by (e.g. "orthodontics"). Leave blank
                to list everyone.
        """
        return _do_list_providers(self.shared, specialization)

    @function_tool()
    async def get_availability(
        self,
        context: RunContext,
        appointment_type: Literal["D0150", "D0140", "D1110", "D1120", "D4341", "D2740", "D7140"],
        earliest_date: str,
        latest_date: str,
        time_of_day: str = "any",
        provider_name: str = "",
    ) -> str:
        """Find open appointment slots for an appointment type. Returns up to 4 slots — offer the
        caller two at a time. D0150 = new-patient comprehensive exam, D0140 = limited/urgent exam,
        D1110 = adult cleaning, D1120 = child cleaning, D4341 = scaling & root planing, D2740 =
        crown, D7140 = extraction. Call list_providers to see who handles what. Some of these
        (crowns, extractions, scaling) need the assigned provider's personal confirmation before
        they're actually booked — book_appointment handles that automatically, just call it the
        same way.

        Args:
            appointment_type: The appointment type code to search for.
            earliest_date: Earliest date to search, formatted YYYY-MM-DD.
            latest_date: Latest date to search, formatted YYYY-MM-DD.
            time_of_day: One of "morning", "afternoon" or "any". Use "any" if the caller has no
                preference.
            provider_name: A specific provider's name to check, from list_providers. Leave blank to
                check any provider qualified for this appointment type.
        """
        normalized_tod = time_of_day if time_of_day in ("morning", "afternoon") else "any"
        args = {
            "appointment_type": appointment_type,
            "earliest_date": earliest_date,
            "latest_date": latest_date,
            "time_of_day": time_of_day,
            "provider_name": provider_name,
        }
        appt_type = store.get_appointment_type(appointment_type)
        if appt_type is None:
            _record(self.shared, "get_availability", args, "error", "unknown appointment_type")
            raise ToolError(f"'{appointment_type}' isn't a real appointment type code. Check it and try again.")
        earliest = date.fromisoformat(earliest_date)
        latest = date.fromisoformat(latest_date)
        if earliest > latest:
            # A malformed range silently returns zero slots from compute_slots, which reads to
            # the caller as "fully booked" when it's actually just a bad query — surface it as an
            # error instead so the model retries with a sane range rather than reporting a false
            # negative.
            _record(self.shared, "get_availability", args, "error", "earliest_date after latest_date")
            raise ToolError(
                f"earliest_date ({earliest_date}) is after latest_date ({latest_date}) — that's an "
                "invalid range, not an empty calendar. Recompute both dates relative to today and try again."
            )
        if provider_name:
            # An unresolved or misheard provider_name (e.g. STT mishearing "Quack" as "Kwak")
            # otherwise matches zero providers and silently returns zero slots — reading as "fully
            # booked" when the real problem is the name. Resolve it to the roster's canonical name
            # first so a near-miss still works, and fail loud with the real roster otherwise.
            resolved = store.resolve_provider_name(provider_name)
            if resolved is None:
                roster = store.list_providers()
                # Specialization included, not just name/credential — so when a named provider
                # genuinely isn't on staff, the model has what it needs to explain who actually
                # handles this appointment type instead of just reporting a dead end.
                names = (
                    ", ".join(f"{p['name']} ({p['credential']}, {p['specialization'] or 'general'})" for p in roster)
                    or "no providers on file"
                )
                _record(self.shared, "get_availability", args, "error", f"no provider matched '{provider_name}'")
                raise ToolError(
                    f"No provider on file matches \"{provider_name}\". The practice's full roster is: "
                    f"{names}. Tell the caller that specific name isn't on staff here, then offer whichever "
                    f"of these actually handles a {appt_type['name']} ({appt_type['provider_class']}) — don't "
                    "just say there's no availability, and don't ask them to spell the wrong name again."
                )
            if resolved["credential"] != appt_type["provider_class"]:
                _record(
                    self.shared,
                    "get_availability",
                    args,
                    "error",
                    f"{resolved['name']} is {resolved['credential']}, appointment needs {appt_type['provider_class']}",
                )
                roster = store.list_providers()
                alt_names = ", ".join(
                    f"{p['name']} ({p['specialization'] or 'general'})"
                    for p in roster
                    if p["credential"] == appt_type["provider_class"]
                )
                raise ToolError(
                    f"{resolved['name']} is a {resolved['credential']} ({resolved['specialization'] or 'general'}) "
                    f"and doesn't handle this appointment type — it requires a {appt_type['provider_class']}, e.g. "
                    f"{alt_names or 'no one currently on staff'}. Tell the caller that and offer one of those, "
                    "rather than saying there's no availability."
                )
            provider_name = resolved["name"]
        slots = store.compute_slots(appointment_type, earliest, latest, normalized_tod, provider_name=provider_name)
        _record(self.shared, "get_availability", args, "ok", f"{len(slots)} slots found")
        if not slots:
            return "No availability found in that window. Ask if a wider date range works."
        lines = [f"- slot_id={s.slot_id}: {_fmt_dt(s.start_at)} with {s.provider_name}" for s in slots]
        distinct_providers = {s.provider_name for s in slots}
        note = (
            f"\nThese slots span {len(distinct_providers)} different providers ({', '.join(sorted(distinct_providers))}) "
            "— when you offer two of these to the caller, say which doctor each one is with, don't just read times."
            if len(distinct_providers) > 1
            else ""
        )
        return "Available slots (use the slot_id exactly when booking):\n" + "\n".join(lines) + note

    @function_tool()
    async def book_appointment(
        self,
        context: RunContext,
        slot_id: str,
        appointment_type: Literal["D0150", "D0140", "D1110", "D1120", "D4341", "D2740", "D7140"],
        note: str = "",
    ) -> str:
        """Book the appointment for the current patient — or, for appointment types that need the
        provider's personal sign-off first (crowns, extractions, scaling & root planing), text the
        assigned provider for approval instead of booking immediately. Call this the same way
        either way; it handles the difference internally. Re-verifies the slot is still open.
        Requires a patient to already be looked up or created this call.

        Args:
            slot_id: The exact slot_id string returned by get_availability.
            appointment_type: The appointment type code being booked.
            note: Optional short note about the visit.
        """
        if self.shared.matched_patient_id is None:
            raise ToolError("No patient is identified yet. Call lookup_patient or create_patient first.")
        appt_type = store.get_appointment_type(appointment_type)
        if appt_type is None:
            raise ToolError(f"'{appointment_type}' isn't a real appointment type code. Check it and try again.")

        if not appt_type["agent_may_book"]:
            async with context.with_filler("One moment, I'm getting that request sent over.", delay=1.5):
                return await self._request_provider_approval(slot_id, appointment_type, appt_type, note)

        async with context.with_filler("One moment, I'm getting that booked for you.", delay=1.5):
            try:
                result = store.book_appointment(
                    self.shared.matched_patient_id,
                    slot_id,
                    appointment_type,
                    note,
                    conversation_id=self.shared.conversation_id,
                )
            except store.SlotTaken:
                _record(self.shared, "book_appointment", {"slot_id": slot_id}, "error", "Slot taken")
                raise ToolError("That slot was just taken. Apologise and call get_availability again for a new option.")
            _record(
                self.shared,
                "book_appointment",
                {"slot_id": slot_id, "appointment_type": appointment_type},
                "ok",
                f"Appointment #{result['appointment_id']}: {result['appt_type_name']} with "
                f"{result['provider_name']} at {result['start_at']}",
            )
            await self._add_to_provider_calendar(result)
            await self._notify_patient_booked(result)
        return (
            f"Booked. Appointment #{result['appointment_id']} with {result['provider_name']} at "
            f"{_fmt_dt(datetime.fromisoformat(result['start_at']))}. A confirmation text will be sent "
            "if a mobile number is on file."
        )

    async def _request_provider_approval(self, slot_id: str, appointment_type: str, appt_type, note: str) -> str:
        """For appointment types the agent can't book on its own: text the assigned provider a
        tap-to-confirm link, and leave the actual booking to whichever button they press on the
        server's /confirm page — a plain HTTPS request we fully control, unlike relying on an SMS
        provider actually routing their reply back to us."""
        provider_id, start_at, _ = store.parse_slot_id(slot_id, appointment_type)
        provider = store.get_provider(provider_id)
        if not provider:
            raise ToolError("That provider no longer exists. Call list_providers and get_availability again.")
        if not provider.get("mobile_phone"):
            _record(
                self.shared, "book_appointment", {"slot_id": slot_id}, "error",
                f"{provider['name']} has no mobile_phone on file",
            )
            raise ToolError(
                f"{provider['name']} doesn't have a mobile number on file for SMS approval, so this can't "
                "be requested automatically. Offer the caller a callback instead."
            )
        patient = store.get_patient(self.shared.matched_patient_id)
        patient_name = f"{patient['first_name']} {patient['last_name']}" if patient else "A patient"
        pending = store.create_pending_request(
            self.shared.conversation_id, self.shared.matched_patient_id, provider_id, appointment_type, slot_id, note
        )
        when = _fmt_dt(start_at)
        confirm_url = f"{PUBLIC_BASE_URL}/confirm/{pending['short_code']}"
        try:
            # Blocking network I/O (Twilio over urllib) — run off the event loop so a slow send
            # doesn't freeze audio for the whole call, not just this tool's own response.
            await asyncio.to_thread(
                sms.send_sms,
                provider["mobile_phone"],
                f"SquawkVoice: {patient_name} wants a {appt_type['name']}, {when}. "
                f"Confirm or decline: {confirm_url}",
            )
        except sms.SmsSendError as e:
            _record(self.shared, "book_appointment", {"slot_id": slot_id}, "error", f"SMS to provider failed: {e}")
            raise ToolError("Couldn't text the provider for approval right now. Offer the caller a callback instead.")
        _record(
            self.shared,
            "book_appointment",
            {"slot_id": slot_id, "appointment_type": appointment_type},
            "ok",
            f"Texted {provider['name']} for approval (code {pending['short_code']}) — {when}",
        )
        # A booking pending a provider's personal sign-off is real front-desk work waiting to
        # happen — whether or not the caller also happens to trigger request_callback — so it
        # always belongs on the dashboard's worklist, not only when the model separately decides
        # to escalate.
        store.flag_needs_human(self.shared.conversation_id)
        return (
            f"This needs {provider['name']}'s personal confirmation before it's booked — I've just texted "
            "them about it. Let the caller know we'll follow up directly (by text, if they gave a mobile "
            "number) once it's confirmed, usually the same day."
        )

    async def _notify_patient_booked(self, booking: dict) -> None:
        """Best-effort text and (if they gave one) email to the patient confirming an instant
        booking — never lets a notification failure break the booking itself. Both sends are
        blocking network I/O, so they run off the event loop the same way the provider-approval
        text does."""
        patient = store.get_patient(self.shared.matched_patient_id)
        if not patient:
            return
        when = _fmt_dt(datetime.fromisoformat(booking["start_at"]))
        message = f"Your {booking['appt_type_name']} appointment with {booking['provider_name']} is confirmed for {when}."
        if patient.get("mobile_phone"):
            try:
                await asyncio.to_thread(sms.send_sms, patient["mobile_phone"], message)
            except sms.SmsSendError as e:
                _record(self.shared, "book_appointment", {}, "error", f"Patient confirmation SMS failed: {e}")
        if patient.get("email"):
            try:
                await asyncio.to_thread(
                    email_notify.send_email, patient["email"], "Your appointment is confirmed — SquawkVoice Dental", message
                )
            except email_notify.EmailSendError as e:
                _record(self.shared, "book_appointment", {}, "error", f"Patient confirmation email failed: {e}")

    async def _add_to_provider_calendar(self, booking: dict) -> None:
        """Best-effort: if the assigned provider has connected a Google Calendar, add the
        appointment to it. Never lets a calendar failure break the booking itself. gcal.create_event
        does two sequential blocking HTTP calls (token refresh, then the event itself) — run off
        the event loop for the same reason as the SMS sends above."""
        provider = store.get_provider(booking["provider_id"])
        if not provider or not provider["google_refresh_token"]:
            return
        patient = store.get_patient(self.shared.matched_patient_id)
        patient_name = f"{patient['first_name']} {patient['last_name']}" if patient else "Patient"
        try:
            await asyncio.to_thread(
                gcal.create_event,
                refresh_token=provider["google_refresh_token"],
                summary=f"{booking['appt_type_name']} — {patient_name}",
                description=f"Booked via SquawkVoice Dental. Appointment #{booking['appointment_id']}.",
                location="Meridian Dental Brookline",
                start_iso=booking["start_at"],
                end_iso=booking["end_at"],
            )
            _record(self.shared, "book_appointment", {}, "ok", f"Added to {provider['name']}'s calendar")
        except Exception as e:  # noqa: BLE001 - calendar failures are non-fatal to the booking
            _record(self.shared, "book_appointment", {}, "error", f"Calendar add failed: {e}")

    @function_tool()
    async def reschedule_appointment(self, context: RunContext, appointment_id: int, new_slot_id: str) -> str:
        """Move an existing appointment to a new slot. Read back and confirm the current appointment
        details with the caller before calling this.

        Args:
            appointment_id: The existing appointment's id.
            new_slot_id: The new slot_id string returned by get_availability.
        """
        try:
            result = store.reschedule_appointment(appointment_id, new_slot_id)
        except store.SlotTaken:
            _record(self.shared, "reschedule_appointment", {"appointment_id": appointment_id}, "error", "Slot taken")
            raise ToolError("That slot was just taken. Apologise and offer a different one.")
        except ValueError as e:
            raise ToolError(str(e))
        _record(
            self.shared,
            "reschedule_appointment",
            {"appointment_id": appointment_id},
            "ok",
            f"Moved to {result['start_at']} with {result['provider_name']}",
        )
        return f"Done — moved to {_fmt_dt(datetime.fromisoformat(result['start_at']))} with {result['provider_name']}."

    @function_tool()
    async def cancel_appointment(self, context: RunContext, appointment_id: int, reason: str) -> str:
        """Cancel an existing appointment. Confirm with the caller first. Never quote a cancellation fee.

        Args:
            appointment_id: The appointment's id to cancel.
            reason: Caller's stated reason for cancelling.
        """
        store.cancel_appointment(appointment_id, reason)
        _record(self.shared, "cancel_appointment", {"appointment_id": appointment_id}, "ok", f"Cancelled: {reason}")
        return "Cancelled."

    @function_tool()
    async def list_appointments(self, context: RunContext) -> str:
        """List the current patient's upcoming appointments. Requires a patient to already be looked
        up or created this call."""
        if self.shared.matched_patient_id is None:
            raise ToolError("No patient is identified yet. Call lookup_patient or create_patient first.")
        appts = store.list_appointments(self.shared.matched_patient_id)
        _record(self.shared, "list_appointments", {}, "ok", f"{len(appts)} upcoming")
        if not appts:
            return "No upcoming appointments found."
        lines = [
            f"- #{a['id']}: {a['appt_type_name']} with {a['provider_name']} at "
            f"{_fmt_dt(datetime.fromisoformat(a['start_at']))}"
            for a in appts
        ]
        return "Upcoming appointments:\n" + "\n".join(lines)

    @function_tool()
    async def check_insurance_participation(self, context: RunContext, carrier_name: str) -> str:
        """Say whether this location is in network with the named insurance carrier.

        Args:
            carrier_name: The insurance carrier's name as the caller said it.
        """
        return _do_check_insurance(self.shared, carrier_name)

    @function_tool()
    async def get_fee_range(self, context: RunContext, procedure: str) -> str:
        """Give the typical fee range for a common procedure. Always say 'typically' and offer a
        treatment coordinator callback for an exact figure.

        Args:
            procedure: The procedure name, e.g. "crown", "cleaning", "extraction".
        """
        return _do_get_fee_range(self.shared, procedure)

    @function_tool()
    async def request_callback(
        self, context: RunContext, reason: str, best_number: str, preferred_time: Optional[str] = None
    ) -> str:
        """Record a request for the front desk to call the patient back — use this if booking
        can't be completed here (e.g. something you can't help with, or the caller needs to go).

        Args:
            reason: What the callback is about.
            best_number: Best phone number to reach the caller.
            preferred_time: Caller's preferred callback time, if given.
        """
        return _do_request_callback(self.shared, reason, best_number, preferred_time)

    @function_tool()
    async def transfer_to_human(
        self, context: RunContext, reason: str, target: Literal["front_desk", "on_call_clinical", "practice_manager"]
    ) -> str:
        """Hand the caller to a person. This demo has no real phone transfer wired up — it records
        the escalation and flags the conversation for a human to call the caller back.

        Args:
            reason: Why the caller needs a human.
            target: Which escalation target this should go to.
        """
        return _do_transfer_to_human(self.shared, reason, target)

    @function_tool()
    async def classify_urgency(self, context: RunContext, symptoms_description: str):
        """Classify a dental complaint as EMERGENT, URGENT or ROUTINE. Call this immediately if the
        caller describes pain, swelling, bleeding, trauma or a lost tooth, even mid-booking.

        Args:
            symptoms_description: The caller's description of their symptoms, in their own words.
        """
        # classify_urgency makes a second, sequential Claude call when no deterministic rule
        # fires — real added latency inside one turn. Left silent, that reads as the call having
        # gone dead; this fills the gap instead of just waiting on it.
        async with context.with_filler("Let me check on that.", delay=1.5):
            result = await _do_classify_urgency(self.shared, symptoms_description)
        if result.level == "EMERGENT":
            self.shared.current_agent = "emergency_transfer"
            return EmergencyTransferAgent(self.shared, chat_ctx=self.chat_ctx), None
        return f"Triage level: {result.level}. {result.instruction}"

    @function_tool()
    async def end_conversation(
        self,
        context: RunContext,
        outcome: Literal["booked", "rescheduled", "cancelled", "callback", "abandoned"],
        summary: str,
    ) -> str:
        """End the conversation after saying goodbye. Summarise in two sentences without any dates of
        birth, member IDs or phone numbers.

        Args:
            outcome: The overall outcome of this call.
            summary: A short, PHI-free summary of what happened.
        """
        return _do_end_conversation(self.shared, outcome, summary)


class EmergencyTransferAgent(Agent):
    """Reached only via handoff when triage returns EMERGENT. Deliberately has no booking tools at
    all — the PRD requires that no booking tool be callable for the rest of the call once EMERGENT
    fires, and a hard structural boundary (tools that don't exist) is a stronger guarantee than a
    runtime check the model could route around."""

    def __init__(self, shared: SharedState, chat_ctx=None):
        super().__init__(instructions="Stay silent; on_enter handles this call deterministically.", chat_ctx=chat_ctx)
        self.shared = shared
        self.shared.current_agent = "emergency_transfer"

    async def on_enter(self) -> None:
        store.add_turn(self.shared.conversation_id, "agent", triage.EMERGENT_SCRIPT, "emergency_transfer")
        await self.session.say(triage.EMERGENT_SCRIPT, allow_interruptions=False)
        _do_transfer_to_human(self.shared, "EMERGENT triage", "on_call_clinical")
        _do_end_conversation(
            self.shared, "escalated", "Emergency triage — transferred to on-call clinical.", "emergency_same_day"
        )


class DynamicAgent(Agent):
    """A console-created agent (Agent Studio Phase 2): a prompt plus whichever webhook skills and
    handoffs were wired to it in the console. No hardcoded tools of its own — everything it can do
    comes from custom_skills.build_dynamic_tools, same as the extra tools layered onto the
    built-in agents above."""

    def __init__(self, agent_id: str, shared: SharedState, chat_ctx=None):
        row = store.get_custom_agent(agent_id)
        if row is None:
            raise ToolError(f"Agent '{agent_id}' does not exist.")
        now = store.practice_now()
        today = now.date()
        instructions = (
            f"{row['instructions']}\n\n"
            f"Right now it's {now.strftime('%-I:%M %p')} on {today.strftime('%A')}, {today.isoformat()} "
            "(Pacific time)."
        )
        super().__init__(instructions=instructions, chat_ctx=chat_ctx, tools=_dynamic_tools_for(agent_id, shared))
        self.agent_id = agent_id
        self.shared = shared
        self.shared.current_agent = agent_id
