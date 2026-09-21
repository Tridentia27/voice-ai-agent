"""Scenarios 10, 11 from tasks/livekit-session-cleanup.md: no real LiveKit/Twilio/SMS/calendar/
network call may ever happen from a cleanup path, and nothing cleanup logs — including a formatted
exception traceback, not just the bare log message — may contain patient data or credentials.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

import agent
import dental_agent
import email_notify
import gcal
import sms
import store

from fakes import FakeAnthropicPluginModule, FakeInferenceModule, FakeSileroModule
from _util import wait_until

SENSITIVE_MARKERS = [
    "Zorlaxian",  # patient first name
    "Qwibberstone",  # patient last name
    "1990-01-01",  # date of birth
    "+16175551234",  # mobile phone
    "zorlaxian@example.com",  # email
    "the caller described crushing chest pain and a lost molar visible via webcam",  # transcript
    "sk-fake-CREDENTIALMARKERXYZ789",  # credential/token shape
]


# ─── 10. No real LiveKit, Twilio, SMS, calendar, or network calls ─────────


def test_external_service_guard_actually_blocks_real_calls(no_external_services):
    """Confirms the guard every other test in this suite runs under actually intercepts a call to
    each real external-service entry point, rather than silently no-op'ing — i.e. that a cleanup
    path which accidentally reached one of these would be caught, not missed."""
    with pytest.raises(AssertionError):
        sms.send_sms("+15550000000", "should never really send")
    with pytest.raises(AssertionError):
        email_notify.send_email("nobody@example.com", "subject", "body")
    with pytest.raises(AssertionError):
        gcal.create_event(
            refresh_token="fake",
            summary="s",
            description="d",
            location="l",
            start_iso="2024-01-01T00:00:00",
            end_iso="2024-01-01T01:00:00",
        )


async def test_running_call_never_touches_real_plugin_constructors(running_call):
    """agent.entrypoint() must go through the fakes for every plugin constructor it calls
    (VAD.load, inference.STT/TTS, anthropic.LLM) — this asserts the module-level names it actually
    used during this call are still the test fakes, not whatever real package might exist."""
    assert agent.silero is FakeSileroModule
    assert agent.anthropic is FakeAnthropicPluginModule
    assert agent.inference is FakeInferenceModule


# ─── 11. Privacy-safe logging, including formatted exception output ──────


def _inject_sensitive_state(conversation_id: str, shared) -> None:
    patient = store.create_patient(
        "Zorlaxian", "Qwibberstone", "1990-01-01", "+16175551234", "zorlaxian@example.com"
    )
    store.set_conversation_patient(conversation_id, patient["patient_id"])
    shared.matched_patient_id = patient["patient_id"]
    shared.caller_name = "Zorlaxian"
    store.add_turn(
        conversation_id, "caller", "the caller described crushing chest pain and a lost molar visible via webcam"
    )


def _assert_no_sensitive_markers(records) -> None:
    formatter = logging.Formatter()
    formatted = "\n".join(formatter.format(r) for r in records)
    for marker in SENSITIVE_MARKERS:
        assert marker not in formatted, f"log output leaked sensitive marker: {marker!r}\n---\n{formatted}"


async def test_normal_completion_failure_logging_has_no_sensitive_data(running_call, monkeypatch, caplog):
    """Forces ctx.delete_room() to raise during the normal-completion hangup path (_hangup logs
    that failure with exc_info=True) while patient data, a transcript line, and a credential-shaped
    token are all present in state the failing code has access to — and checks the *formatted*
    record (message + exception traceback), not just record.message/record.args, since exc_info
    formatting is exactly where a stray str(exception) or repr() could leak one of these."""
    call = running_call
    _inject_sensitive_state(call.conversation_id, call.shared)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "sk-fake-CREDENTIALMARKERXYZ789")
    call.ctx.delete_room_raises = RuntimeError("simulated delete_room failure")

    caplog.set_level(logging.DEBUG)
    dental_agent._do_end_conversation(call.shared, "answered", "Caller's question was resolved.")
    await wait_until(lambda: call.ctx.delete_room_calls >= 1, timeout=1.0)
    await asyncio.sleep(0.05)

    _assert_no_sensitive_markers(caplog.records)


async def test_watchdog_failure_logging_has_no_sensitive_data(patched_agent, make_ctx, monkeypatch, caplog):
    """Same check as above, but for the max-duration watchdog's own failure logging (it logs both
    a 'force-ending as a safeguard' warning and, separately, a delete_room failure with
    exc_info=True)."""
    monkeypatch.setattr(agent, "MAX_CALL_DURATION_SECONDS", 0.05)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "sk-fake-CREDENTIALMARKERXYZ789")
    ctx = make_ctx()
    ctx.delete_room_raises = RuntimeError("simulated delete_room failure")

    caplog.set_level(logging.DEBUG)
    tasks_before = set(asyncio.all_tasks())
    await agent.entrypoint(ctx)
    session = patched_agent[-1]
    watchdog_task = (set(asyncio.all_tasks()) - tasks_before).pop()
    shared = session.started_with["agent"].shared
    _inject_sensitive_state(ctx.room.name, shared)

    try:
        await wait_until(lambda: ctx.delete_room_calls >= 1, timeout=1.0)
        await asyncio.sleep(0.05)
        _assert_no_sensitive_markers(caplog.records)
    finally:
        if not watchdog_task.done():
            watchdog_task.cancel()
        try:
            await watchdog_task
        except (asyncio.CancelledError, Exception):
            pass
