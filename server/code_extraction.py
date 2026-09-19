"""Post-call transcript -> CDT code extraction.

Runs entirely after a call has already ended (there's no latency budget to protect, unlike every
other Anthropic call in this app), so it lives here in the server process rather than in the
agent — it needs its own dependency (the raw `anthropic` SDK, not the livekit-agents LLM plugin)
and must never be able to affect a live call's process even if it hangs or errors.

The appointment type an agent actually books (appointments.appt_type_code) stays exactly what it
always was: chosen live, in real time, by a structured tool call — that's what determines slot
duration and provider eligibility, and this module never touches it. This only adds *additional*
codes for things the transcript reveals beyond that one booked reason, stored in visit_codes
alongside the primary code book_appointment already writes there.
"""

import logging

import anthropic

import store

logger = logging.getLogger(__name__)

_client = anthropic.AsyncAnthropic()

MODEL = "claude-haiku-4-5-20251001"

# Common CDT codes worth flagging even though they aren't ones this practice's agent can book
# directly — a fixed, curated list, not a request for the model to invent codes freely. Anything
# already in appointment_types (the real bookable set) takes precedence if the same code appears
# in both.
EXTRA_CDT_CODES = {
    "D0220": "Intraoral periapical X-ray — first image",
    "D0274": "Bitewing X-rays — four images",
    "D2140": "Amalgam filling — one surface",
    "D2330": "Resin composite filling — one surface, anterior",
    "D2392": "Resin composite filling — two surfaces, posterior",
    "D3310": "Root canal — anterior tooth",
    "D3320": "Root canal — premolar tooth",
    "D3330": "Root canal — molar tooth",
    "D4910": "Periodontal maintenance",
    "D6010": "Surgical placement of implant",
    "D9944": "Occlusal night guard, hard appliance",
}

EXTRACT_TOOL = {
    "name": "record_visit_codes",
    "description": (
        "Record every CDT procedure code from the reference list that was booked, requested, "
        "diagnosed, or clearly described as needed anywhere in this call. Skip anything only "
        "vaguely implied — this is not a diagnosis, just a record of what was actually discussed."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "codes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "One code from the reference list, exactly as given.",
                        },
                        "rationale": {
                            "type": "string",
                            "description": "One short sentence pointing to the part of the call this came from.",
                        },
                    },
                    "required": ["code", "rationale"],
                },
            }
        },
        "required": ["codes"],
    },
}


def _reference_codes() -> dict[str, str]:
    reference = {t["code"]: t["name"] for t in store.list_appointment_types_full()}
    for code, description in EXTRA_CDT_CODES.items():
        reference.setdefault(code, description)
    return reference


async def extract_and_save(conversation_id: str) -> None:
    transcript = store.get_transcript_text(conversation_id)
    if not transcript.strip():
        store.save_visit_codes(conversation_id, [])
        return

    reference = _reference_codes()
    ref_lines = "\n".join(f"- {code}: {desc}" for code, desc in sorted(reference.items()))
    prompt = (
        "This is a transcript of a phone call to a dental office. Using ONLY the CDT code "
        "reference list below, record every procedure that was booked, requested, or clearly "
        "described as needed anywhere in the call. If none of the reference codes apply, record "
        "an empty list — do not guess or use a code that isn't in the list.\n\n"
        f"Reference codes:\n{ref_lines}\n\nTranscript:\n{transcript}"
    )

    try:
        resp = await _client.messages.create(
            model=MODEL,
            max_tokens=1024,
            tools=[EXTRACT_TOOL],
            tool_choice={"type": "tool", "name": "record_visit_codes"},
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception:
        store.increment_code_extraction_attempts(conversation_id)
        logger.exception("code extraction failed for conversation %s", conversation_id)
        return

    codes = []
    for block in resp.content:
        if getattr(block, "type", None) == "tool_use" and block.name == "record_visit_codes":
            for item in block.input.get("codes", []):
                code = (item.get("code") or "").strip().upper()
                if code in reference:
                    codes.append(
                        {"code": code, "description": reference[code], "rationale": item.get("rationale", "")}
                    )
                elif code:
                    logger.warning(
                        "code extraction returned %r for conversation %s, not in reference list — dropped",
                        code,
                        conversation_id,
                    )

    store.save_visit_codes(conversation_id, codes)
