"""Emergency triage: deterministic rules first, LLM assist second.

Mirrors the architecture doc's triage design: EMERGENT is only ever decided
by a fixed rule, never by the model. If no rule fires, Claude classifies the
remainder as URGENT or ROUTINE only — an LLM "EMERGENT" is impossible by
construction (it isn't one of the allowed output values), so a model that
tries anyway gets treated as URGENT with needs_human set.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from anthropic import AsyncAnthropic

import store

# Haiku, not Sonnet: this is a simple URGENT/ROUTINE classification, not complex reasoning, and it
# runs as a second, fully sequential Claude call inside a single conversational turn (whenever the
# deterministic EMERGENT rules don't fire) — using a fast model here matters for perceived latency.
TRIAGE_MODEL = "claude-haiku-4-5-20251001"

_client: AsyncAnthropic | None = None


def _get_client() -> AsyncAnthropic:
    global _client
    if _client is None:
        _client = AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    return _client


@dataclass
class Rule:
    id: str
    any_of: list[str]
    with_any: list[str] | None = None
    not_any: list[str] | None = None

    def matches(self, text: str) -> bool:
        if not any(kw in text for kw in self.any_of):
            return False
        if self.with_any and not any(kw in text for kw in self.with_any):
            return False
        if self.not_any and any(kw in text for kw in self.not_any):
            return False
        return True


EMERGENT_RULES = [
    Rule("airway", ["can't breathe", "trouble breathing", "hard to swallow", "can't swallow"], with_any=["swell", "swollen"]),
    Rule("bleeding", ["won't stop bleeding", "bleeding for", "still bleeding"], with_any=["hour", "hours", "extraction", "pulled"]),
    Rule("avulsion", ["knocked out", "tooth fell out", "came out"], with_any=["adult", "permanent"], not_any=["baby tooth"]),
    Rule("trauma", ["jaw", "broken jaw", "can't close my mouth", "car accident", "hit in the face"]),
]

EMERGENT_SCRIPT = "I'm connecting you to a clinician right now. Please stay on the line."

_CLASSIFY_SYSTEM = """You triage dental phone complaints. Classify the caller's description as exactly
one of: URGENT, ROUTINE. Never output EMERGENT — that level is decided by fixed rules elsewhere, not by you.
URGENT: significant pain, a lost crown/filling with sensitivity, a fractured tooth with a sharp edge, or
similar problems that should be seen same or next day but show no airway, uncontrolled bleeding, avulsion,
or facial trauma signs. ROUTINE: cleanings, recall, cosmetic questions, or anything not urgent.
Respond with ONLY a JSON object: {"level": "URGENT"|"ROUTINE", "rationale": "<one short sentence>"}"""


@dataclass
class Triage:
    level: str  # EMERGENT | URGENT | ROUTINE
    matched_rule: str
    decided_by: str  # rule | llm
    instruction: str


async def classify_urgency(conversation_id: str, symptoms_description: str) -> Triage:
    text = symptoms_description.lower()
    for rule in EMERGENT_RULES:
        if rule.matches(text):
            store.add_triage_event(conversation_id, symptoms_description, "EMERGENT", rule.id, "rule")
            return Triage(
                level="EMERGENT",
                matched_rule=rule.id,
                decided_by="rule",
                instruction=(
                    f"Say exactly: \"{EMERGENT_SCRIPT}\" Then stop talking and call transfer_to_human "
                    "with target on_call_clinical. Do not call any booking tool for the rest of this "
                    "conversation."
                ),
            )

    client = _get_client()
    resp = await client.messages.create(
        model=TRIAGE_MODEL,
        max_tokens=200,
        system=_CLASSIFY_SYSTEM,
        messages=[{"role": "user", "content": symptoms_description}],
    )
    raw = resp.content[0].text.strip()
    try:
        parsed = json.loads(raw)
        level = parsed.get("level", "ROUTINE").upper()
    except (json.JSONDecodeError, AttributeError):
        level = "ROUTINE"

    needs_human = False
    if level not in ("URGENT", "ROUTINE"):
        # The model tried to say EMERGENT (or something invalid) — downgrade per policy.
        level = "URGENT"
        needs_human = True

    store.add_triage_event(conversation_id, symptoms_description, level, "llm", "llm")
    if needs_human:
        store.flag_needs_human(conversation_id)

    if level == "URGENT":
        instruction = (
            "This is URGENT, not an emergency. Book into the same or next available limited-exam "
            "urgent slot (appointment type D0140) rather than a routine slot, and let the caller know "
            "the practice manager will be notified."
        )
    else:
        instruction = "This is ROUTINE. Proceed with normal booking."

    return Triage(level=level, matched_rule="llm", decided_by="llm", instruction=instruction)
