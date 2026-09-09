"""Static, hand-maintained description of the agent graph for the console's Agent Studio view.

Mirrors the Agent classes and @function_tool methods in dental_agent.py by hand rather than
introspecting them at runtime: dental_agent.py imports livekit.agents, which is only installed in
the agent worker's own Python 3.12 venv, not the FastAPI server's 3.9 venv. This module is pure
stdlib (no imports at all) so it loads fine from either process, the same trick already used by
store.py and gcal.py. Keep this in sync by hand whenever dental_agent.py's tools or handoffs change
— a later phase can replace this with real introspection once both processes share one venv.
"""

AGENTS = [
    {
        "id": "front_desk",
        "name": "Front Desk agent",
        "description": (
            "Answers the phone first. Handles greetings, FAQ, insurance participation and typical-fee "
            "questions, and emergency triage. Hands off to the Scheduler agent as soon as the caller "
            "wants to book, reschedule, cancel, or check an appointment."
        ),
        "entry_point": True,
        "instructions_role": "front_desk",
        "handoffs": [
            {
                "to": "scheduler",
                "via": "start_booking",
                "condition": "Caller wants to book, reschedule, cancel, or check an appointment",
            },
            {
                "to": "emergency_transfer",
                "via": "classify_urgency",
                "condition": "Triage result is EMERGENT",
            },
        ],
        "skills": [
            {
                "name": "check_insurance_participation",
                "description": "Say whether this location is in network with a named insurance carrier.",
            },
            {
                "name": "get_fee_range",
                "description": "Give a typical fee range for a common procedure, with a callback offer for an exact figure.",
            },
            {
                "name": "list_providers",
                "description": "List the practice's dentists/hygienists and their specialization, optionally filtered.",
            },
            {
                "name": "classify_urgency",
                "description": "Classify a dental complaint as EMERGENT, URGENT or ROUTINE. Hands off to the Emergency Transfer agent if EMERGENT.",
            },
            {
                "name": "start_booking",
                "description": "Hand off to the Scheduler agent.",
            },
            {
                "name": "transfer_to_human",
                "description": "Escalate the caller to a person (front desk, on-call clinical, or practice manager).",
            },
            {
                "name": "request_callback",
                "description": "Record a request for the front desk to call the patient back.",
            },
            {
                "name": "end_conversation",
                "description": "Close out the call with an outcome and a short summary.",
            },
        ],
    },
    {
        "id": "scheduler",
        "name": "Scheduler agent",
        "description": (
            "Continues a call handed off from the Front Desk agent. Identifies or creates the patient, "
            "checks availability, and books, reschedules, cancels, or lists appointments."
        ),
        "entry_point": False,
        "instructions_role": "scheduler",
        "handoffs": [
            {
                "to": "emergency_transfer",
                "via": "classify_urgency",
                "condition": "Triage result is EMERGENT, even mid-booking",
            },
        ],
        "skills": [
            {
                "name": "lookup_patient",
                "description": "Find an existing patient by first name, last name, and date of birth.",
            },
            {
                "name": "create_patient",
                "description": "Create a new patient record.",
            },
            {
                "name": "list_providers",
                "description": "List the practice's dentists/hygienists and their specialization, optionally filtered.",
            },
            {
                "name": "get_availability",
                "description": "Find open appointment slots for a bookable appointment type, optionally for a specific provider.",
            },
            {
                "name": "book_appointment",
                "description": "Book the current patient into a slot.",
                "skill_group": "Google Calendar scheduling",
                "detail": (
                    "On a successful booking, also creates an event directly on the assigned provider's "
                    "connected Google Calendar — best-effort, never blocks the booking itself if it fails."
                ),
            },
            {
                "name": "reschedule_appointment",
                "description": "Move an existing appointment to a new slot.",
            },
            {
                "name": "cancel_appointment",
                "description": "Cancel an existing appointment.",
            },
            {
                "name": "list_appointments",
                "description": "List the current patient's upcoming appointments.",
            },
            {
                "name": "check_insurance_participation",
                "description": "Say whether this location is in network with a named insurance carrier.",
            },
            {
                "name": "get_fee_range",
                "description": "Give a typical fee range for a common procedure.",
            },
            {
                "name": "classify_urgency",
                "description": "Classify a dental complaint as EMERGENT, URGENT or ROUTINE, even mid-booking. Hands off to Emergency Transfer if EMERGENT.",
            },
            {
                "name": "end_conversation",
                "description": "Close out the call with an outcome and a short summary.",
            },
        ],
    },
    {
        "id": "emergency_transfer",
        "name": "Emergency Transfer agent",
        "description": (
            "Reached only via a deterministic handoff when triage returns EMERGENT. Delivers a fixed "
            "emergency script, logs an escalation to on-call clinical, and ends the call. Deliberately "
            "has zero booking tools — the \"no booking after EMERGENT\" rule is enforced structurally "
            "(the tools don't exist on this agent) rather than by a runtime instruction the model could "
            "talk its way around."
        ),
        "entry_point": False,
        "instructions_role": None,
        "handoffs": [],
        "skills": [],
    },
]


def get_agent_catalog() -> list[dict]:
    return AGENTS
