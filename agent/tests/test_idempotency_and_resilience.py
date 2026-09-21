"""Scenarios 5, 6, 7 from tasks/livekit-session-cleanup.md: cleanup must be idempotent
(first-writer-wins, not last-writer-wins), and a persistence failure partway through cleanup must
never be allowed to block room deletion.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid

from livekit.agents import ChatMessage
from livekit.agents.voice.events import ConversationItemAddedEvent, ErrorEvent, LLMError

import agent
import dental_agent
import store

from _util import wait_until


# ─── 5. Idempotent first-writer-wins outcome behavior ──────────────────────


def test_end_conversation_is_first_writer_wins():
    """Simulates two cleanup paths racing for the same call (e.g. the watchdog and a normal
    completion both deciding the call is over at nearly the same time) by calling
    store.end_conversation twice with different outcomes. Whichever recorded the outcome first
    must be what sticks — a later write must not clobber it."""
    conversation_id = f"conv-{uuid.uuid4().hex}"
    store.create_conversation(conversation_id)

    store.end_conversation(conversation_id, "answered", "First cleanup path won the race.")
    store.end_conversation(conversation_id, "callback", "Second cleanup path arrived late.")

    assert store.conversation_outcome(conversation_id) == "answered", (
        "the first recorded outcome must win — a later cleanup attempt overwrote it instead"
    )


# ─── 6. Room deletion even when outcome persistence fails ─────────────────


async def test_room_deleted_despite_outcome_persistence_failure(running_call, monkeypatch):
    """dental_agent._do_end_conversation records the outcome via store.end_conversation before
    scheduling shared.on_ended() (the closure that actually deletes the room). If persisting the
    outcome fails, the room must still be deleted — a caller shouldn't stay connected to a room
    forever just because a database write failed."""
    call = running_call
    original_end_conversation = store.end_conversation
    call_count = {"n": 0}

    def _raise_once_then_delegate(*a, **k):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise RuntimeError("simulated outcome-persistence failure")
        return original_end_conversation(*a, **k)

    monkeypatch.setattr(store, "end_conversation", _raise_once_then_delegate)

    with contextlib.suppress(Exception):
        dental_agent._do_end_conversation(call.shared, "answered", "Caller's question was resolved.")

    cleaned_up = await wait_until(lambda: call.ctx.delete_room_calls >= 1, timeout=1.0)
    assert cleaned_up, "the room must be deleted even when store.end_conversation raises"


# ─── 7. Room deletion even when needs-human persistence fails ─────────────


async def test_watchdog_deletes_room_despite_needs_human_persistence_failure(
    patched_agent, make_ctx, monkeypatch
):
    """The max-duration watchdog calls store.flag_needs_human() before store.end_conversation()
    and before deleting the room. A failure flagging needs-human must not prevent the force-ended
    call's room from being deleted — that's exactly the stuck-session case the watchdog exists to
    catch, so it must be the most robust cleanup path, not the most fragile one."""
    monkeypatch.setattr(agent, "MAX_CALL_DURATION_SECONDS", 0.05)

    def _raise_on_flag_needs_human(*_a, **_k):
        raise RuntimeError("simulated needs-human-persistence failure")

    monkeypatch.setattr(store, "flag_needs_human", _raise_on_flag_needs_human)

    ctx = make_ctx()
    tasks_before = set(asyncio.all_tasks())
    await agent.entrypoint(ctx)
    watchdog_task = (set(asyncio.all_tasks()) - tasks_before).pop()

    try:
        cleaned_up = await wait_until(lambda: ctx.delete_room_calls >= 1, timeout=1.0)
        assert cleaned_up, "the watchdog must delete the room even when flag_needs_human raises"
    finally:
        if not watchdog_task.done():
            watchdog_task.cancel()
        with contextlib.suppress(BaseException):
            await watchdog_task


async def test_llm_exhausted_flow_deletes_room_despite_needs_human_persistence_failure(
    running_call, monkeypatch
):
    """Same failure mode as above, but via the LLM-exhausted callback path (_on_llm_exhausted),
    which also calls store.flag_needs_human() before ending the call and deleting the room."""
    call = running_call

    def _raise_on_flag_needs_human(*_a, **_k):
        raise RuntimeError("simulated needs-human-persistence failure")

    monkeypatch.setattr(store, "flag_needs_human", _raise_on_flag_needs_human)

    error_event = ErrorEvent(
        error=LLMError(timestamp=time.time(), label="anthropic", error=RuntimeError("exhausted"), recoverable=False),
        source=object(),
    )
    call.session.emit("error", error_event)
    await asyncio.sleep(0.05)
    call.session.emit(
        "conversation_item_added",
        ConversationItemAddedEvent(item=ChatMessage(role="user", content=["555-0100"])),
    )

    cleaned_up = await wait_until(lambda: call.ctx.delete_room_calls >= 1, timeout=2.0)
    assert cleaned_up, "the LLM-exhausted flow must delete the room even when flag_needs_human raises"
