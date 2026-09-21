"""Scenarios 8, 9 from tasks/livekit-session-cleanup.md: process shutdown must wait for cleanup
work that's still in flight, and must cancel (and await the cancellation of) cleanup work that's
still stuck after a bounded timeout — never returning while leaving a call half-cleaned-up, and
never hanging forever either.
"""

from __future__ import annotations

import asyncio
import contextlib
import time

import dental_agent
from livekit.agents.voice.events import ErrorEvent, LLMError

from _util import wait_until


# ─── 8. Shutdown waits for active cleanup tasks ────────────────────────────


async def test_shutdown_waits_for_an_in_flight_cleanup_task(running_call):
    """dental_agent._do_end_conversation schedules shared.on_ended() (agent.py's `_hangup`
    closure) as a background task rather than awaiting it directly. _hangup itself first awaits
    session.wait_for_idle() before deleting the room. If the job's shutdown callback fires while
    that task is still mid-flight (wait_for_idle hasn't returned yet), shutdown must wait for it
    to actually finish — and thus for the room to actually be deleted — rather than returning
    immediately and leaving cleanup to complete (or not) in the background after the job process
    itself considers itself done."""
    call = running_call
    call.session.wait_for_idle_delay = 0.3

    tasks_before = set(asyncio.all_tasks())
    dental_agent._do_end_conversation(call.shared, "answered", "Caller's question was resolved.")
    cleanup_task = (set(asyncio.all_tasks()) - tasks_before).pop()

    # Give the cleanup task a moment to actually start (and enter its wait_for_idle sleep) before
    # the job's own shutdown fires — this is what makes it "active" rather than not-yet-scheduled.
    await asyncio.sleep(0.05)
    assert not cleanup_task.done()

    await call.ctx.fire_shutdown()

    assert cleanup_task.done(), (
        "the job's shutdown callback returned while the in-flight cleanup task (still inside "
        "wait_for_idle) had not yet finished"
    )
    assert call.ctx.delete_room_calls == 1, "the room must be deleted by the time shutdown completes"


# ─── 9. Cancellation and awaiting of cleanup tasks after timeout ──────────


async def test_shutdown_cancels_and_awaits_a_stuck_cleanup_task(running_call):
    """A cleanup task that never naturally finishes (session.wait_for_idle() hangs) must not be
    allowed to block shutdown forever, and must not be left running unsupervised in the
    background either — shutdown should cancel it after a bounded timeout and await that
    cancellation, and the room must still end up deleted."""
    call = running_call
    call.session.wait_for_idle_delay = 3600  # "never" finishes on its own within any test timeout

    tasks_before = set(asyncio.all_tasks())
    dental_agent._do_end_conversation(call.shared, "answered", "Caller's question was resolved.")
    cleanup_task = (set(asyncio.all_tasks()) - tasks_before).pop()
    await asyncio.sleep(0.05)

    try:
        # Bounded from the test's side too, so a shutdown implementation with no timeout logic at
        # all fails this test promptly instead of hanging the whole suite.
        await asyncio.wait_for(call.ctx.fire_shutdown(), timeout=5.0)

        task_resolved = await wait_until(lambda: cleanup_task.done(), timeout=1.0)
        assert task_resolved, (
            "shutdown must cancel a cleanup task that's still stuck after its own bounded "
            "timeout, and await the cancellation, rather than leaving it running in the background"
        )
        assert call.ctx.delete_room_calls >= 1, "the room must still be deleted on the forced/cancelled path"
    finally:
        if not cleanup_task.done():
            cleanup_task.cancel()
        with contextlib.suppress(BaseException):
            await cleanup_task


# ─── LLM-exhausted cleanup task is tracked and shutdown-safe ──────────────


async def test_shutdown_cancels_and_awaits_an_in_flight_llm_exhausted_task(running_call):
    """_on_error (agent.py) spawns _on_llm_exhausted via _spawn_cleanup rather than a raw
    create_task, so it must be visible to _cleanup_tasks well before it ever reaches _hangup() at
    the very end of its own body — otherwise shutdown could independently record "abandoned"
    while this task was still about to record "callback" for the same call. This drives it into
    its callback-number flow and deliberately never supplies a caller reply, so it's still
    waiting inside the 15s got_reply timeout (well short of ever reaching _hangup()) when shutdown
    fires. Confirms shutdown either waits for it or cancels-and-awaits it (no task left running
    unsupervised in the background, no leaked pending task), and that the room is still reclaimed
    even though this task never reached its own normal delete_room() path."""
    call = running_call

    tasks_before = set(asyncio.all_tasks())
    error_event = ErrorEvent(
        error=LLMError(timestamp=time.time(), label="anthropic", error=RuntimeError("exhausted"), recoverable=False),
        source=object(),
    )
    call.session.emit("error", error_event)
    new_tasks = set(asyncio.all_tasks()) - tasks_before
    assert len(new_tasks) == 1, f"expected exactly one new task (the LLM-exhausted cleanup), got {new_tasks}"
    cleanup_task = new_tasks.pop()

    # Give it a moment to actually start and enter its got_reply wait before shutdown fires — this
    # is what makes it "in flight" rather than not-yet-scheduled.
    await asyncio.sleep(0.05)
    assert not cleanup_task.done()

    # Bounded from the test's side too, so a regression back to an untracked task (which shutdown
    # would never wait for or cancel) fails this test promptly instead of hanging the suite.
    await asyncio.wait_for(call.ctx.fire_shutdown(), timeout=5.0)

    task_resolved = await wait_until(lambda: cleanup_task.done(), timeout=1.0)
    assert task_resolved, (
        "shutdown must wait for, or cancel and await, the LLM-exhausted cleanup task rather than "
        "leaving it running unsupervised in the background"
    )
    assert call.ctx.delete_room_calls >= 1, (
        "the room must still be reclaimed even though this task was cancelled before reaching "
        "its own normal shared.on_ended()/_hangup() delete_room() path"
    )
