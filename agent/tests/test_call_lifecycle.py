"""Scenarios 1, 2, 3, 4, 12 from tasks/livekit-session-cleanup.md: every way a call can end must
close the room, and the existing successful-call path must keep working unchanged.

These drive agent.entrypoint() itself (via the fakes in tests/fakes.py and the `running_call`
fixture in conftest.py) rather than re-implementing its cleanup logic, so a test only passes if
agent.py's actual code produces the externally observable effect (room deleted, outcome recorded).
"""

from __future__ import annotations

import asyncio
import time

from livekit.agents import ChatMessage
from livekit.agents.voice.events import (
    CloseEvent,
    CloseReason,
    ConversationItemAddedEvent,
    ErrorEvent,
    LLMError,
)

import agent
import dental_agent
import store

from _util import wait_until as _wait_until


# ─── 1. Normal completion cleanup ──────────────────────────────────────────


async def test_normal_completion_deletes_room_and_records_outcome(running_call):
    call = running_call
    dental_agent._do_end_conversation(call.shared, "answered", "Caller's question was resolved.")

    assert await _wait_until(lambda: call.ctx.delete_room_calls >= 1)
    assert store.conversation_outcome(call.conversation_id) == "answered"
    assert call.ctx.delete_room_calls == 1


# ─── 12. Existing successful call behavior remains unchanged ──────────────


async def test_greeting_is_spoken_before_any_cleanup(running_call):
    call = running_call
    assert call.session.say_calls, "the fixed greeting should already have been spoken"
    first_text, first_allow_interruptions = call.session.say_calls[0]
    assert "Meridian Dental Brookline" in first_text
    assert first_allow_interruptions is False
    assert call.ctx.delete_room_calls == 0


async def test_successful_call_ends_with_exactly_one_room_deletion(running_call):
    call = running_call
    dental_agent._do_end_conversation(call.shared, "booked", "Booked a cleaning.")
    assert await _wait_until(lambda: call.ctx.delete_room_calls >= 1)
    await asyncio.sleep(0.1)  # let anything else in flight settle
    assert call.ctx.delete_room_calls == 1
    assert store.conversation_outcome(call.conversation_id) == "booked"


# ─── 2. Prompt participant-disconnection cleanup ───────────────────────────


async def test_participant_disconnect_close_event_cleans_up_promptly(running_call):
    """A caller hanging up is signalled by the SDK closing the session with
    CloseReason.PARTICIPANT_DISCONNECTED — this must be handled immediately, not left to the
    20-minute watchdog or to the job's own shutdown callback (both of which this test deliberately
    never triggers)."""
    call = running_call

    call.session.emit("close", CloseEvent(reason=CloseReason.PARTICIPANT_DISCONNECTED))

    cleaned_up_promptly = await _wait_until(
        lambda: call.ctx.delete_room_calls >= 1 and store.conversation_outcome(call.conversation_id) is not None,
        timeout=1.0,
    )
    assert cleaned_up_promptly, (
        "room deletion and outcome recording should follow directly from the "
        "PARTICIPANT_DISCONNECTED close event, without needing the watchdog or job shutdown"
    )
    assert call.ctx.delete_room_calls == 1


# ─── 3. Unrecoverable session-error cleanup ────────────────────────────────


async def test_unrecoverable_llm_error_runs_callback_flow_and_cleans_up(running_call):
    """The existing LLM-specific fallback: a non-recoverable LLMError on the 'error' event speaks
    a fixed apology, captures whatever the caller says next, then ends the call."""
    call = running_call

    error_event = ErrorEvent(
        error=LLMError(timestamp=time.time(), label="anthropic", error=RuntimeError("exhausted"), recoverable=False),
        source=object(),
    )
    call.session.emit("error", error_event)

    # Let the scheduled _on_llm_exhausted task actually start and register its own
    # conversation_item_added listener before we simulate the caller's reply.
    await asyncio.sleep(0.05)
    call.session.emit(
        "conversation_item_added",
        ConversationItemAddedEvent(item=ChatMessage(role="user", content=["555-0100"])),
    )

    assert await _wait_until(lambda: call.ctx.delete_room_calls >= 1, timeout=3.0)
    assert store.conversation_outcome(call.conversation_id) == "callback"
    assert call.ctx.delete_room_calls == 1


async def test_generic_unrecoverable_close_error_cleans_up(running_call):
    """A close event with CloseReason.ERROR covers unrecoverable STT/TTS/session failures that
    never go through the LLM-specific 'error' event / _on_llm_exhausted callback flow at all —
    this must still end the call and delete the room."""
    call = running_call

    call.session.emit("close", CloseEvent(reason=CloseReason.ERROR))

    cleaned_up = await _wait_until(
        lambda: call.ctx.delete_room_calls >= 1 and store.conversation_outcome(call.conversation_id) is not None,
        timeout=1.0,
    )
    assert cleaned_up, "a generic unrecoverable session error should still trigger room deletion and an outcome"


# ─── 4. Maximum-duration cleanup ───────────────────────────────────────────


async def test_max_duration_watchdog_force_ends_the_call(patched_agent, make_ctx, monkeypatch):
    monkeypatch.setattr(agent, "MAX_CALL_DURATION_SECONDS", 0.05)

    ctx = make_ctx()
    tasks_before = set(asyncio.all_tasks())
    await agent.entrypoint(ctx)
    session = patched_agent[-1]
    watchdog_task = (set(asyncio.all_tasks()) - tasks_before).pop()
    conversation_id = ctx.room.name

    try:
        assert await _wait_until(lambda: ctx.delete_room_calls >= 1, timeout=2.0)
        assert store.conversation_outcome(conversation_id) == "callback"
        with store._conn() as c:  # direct row check: no public getter for needs_human exists
            row = c.execute("SELECT needs_human FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        assert row["needs_human"] == 1
        assert ctx.delete_room_calls == 1
    finally:
        if not watchdog_task.done():
            watchdog_task.cancel()
        try:
            await watchdog_task
        except (asyncio.CancelledError, Exception):
            pass
