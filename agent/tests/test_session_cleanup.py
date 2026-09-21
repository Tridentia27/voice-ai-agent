"""Unit tests for the LiveKit session-cleanup behavior in agent/agent.py and the atomic
end_conversation guard in agent/store.py (see tasks/livekit-session-cleanup.md).

Scope is intentionally narrow — implementation-focused unit tests only, no broader acceptance
harness (a separate effort owns contract/acceptance coverage). Everything here runs against a
throwaway temp sqlite DB (see conftest.py) and fakes for JobContext/AgentSession/the STT-TTS-LLM-
VAD constructors entrypoint() builds inline — no real LiveKit, Anthropic, or Twilio calls, and no
real phone calls or SMS are ever made.
"""

import asyncio
import uuid

import pytest

import agent as agent_module
import store
from livekit.agents.voice.events import CloseEvent, CloseReason


class FakeEmitter:
    """Minimal stand-in for AgentSession's pyee-style EventEmitter — supports both the decorator
    form (`@session.on("close")`) and the direct-call form (`session.on("event", handler)`) that
    agent.py actually uses, plus `.off()`."""

    def __init__(self):
        self._listeners: dict[str, list] = {}

    def on(self, event, f=None):
        def _register(fn):
            self._listeners.setdefault(event, []).append(fn)
            return fn

        return _register(f) if f is not None else _register

    def off(self, event, f):
        self._listeners.get(event, []).remove(f)

    def emit(self, event, arg):
        for fn in list(self._listeners.get(event, ())):
            fn(arg)


class FakeAgentSession(FakeEmitter):
    async def start(self, *, agent, room):
        pass

    async def say(self, *args, **kwargs):
        pass

    async def wait_for_idle(self):
        pass


class FakeRoom:
    def __init__(self, name):
        self.name = name


class FakeJobContext:
    def __init__(self, room_name):
        self.room = FakeRoom(room_name)
        self.delete_room_calls = 0
        self.shutdown_callback = None

    async def connect(self):
        pass

    async def delete_room(self, room_name=None):
        self.delete_room_calls += 1

    def add_shutdown_callback(self, cb):
        self.shutdown_callback = cb


@pytest.fixture
def sessions(monkeypatch):
    """Patches AgentSession plus the real STT/TTS/LLM/VAD constructors entrypoint() builds inline
    (their keyword arguments are evaluated eagerly even though AgentSession itself is faked, so
    left unpatched they'd try to load a real VAD model / construct real provider clients). Returns
    the list of FakeAgentSession instances entrypoint() creates — one per call started."""
    created: list[FakeAgentSession] = []

    class _Session(FakeAgentSession):
        def __init__(self, **kwargs):
            super().__init__()
            created.append(self)

    monkeypatch.setattr(agent_module, "AgentSession", _Session)
    monkeypatch.setattr(agent_module.silero.VAD, "load", staticmethod(lambda *a, **kw: object()))
    monkeypatch.setattr(agent_module.inference, "STT", staticmethod(lambda **kw: object()))
    monkeypatch.setattr(agent_module.inference, "TTS", staticmethod(lambda **kw: object()))
    monkeypatch.setattr(agent_module.anthropic, "LLM", staticmethod(lambda **kw: object()))
    return created


async def _start_call(sessions) -> tuple[FakeJobContext, FakeAgentSession, str]:
    """Runs the real entrypoint() through session.start()/greeting/add_shutdown_callback (all
    faked/no-op past AgentSession), then hands back the fake ctx/session so a test can drive the
    real close/shutdown handlers agent.py registers."""
    conversation_id = f"call-test-{uuid.uuid4().hex[:8]}"
    ctx = FakeJobContext(conversation_id)
    await agent_module.entrypoint(ctx)
    return ctx, sessions[-1], conversation_id


async def _wait_until(predicate, timeout: float = 2.0, interval: float = 0.02) -> bool:
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while True:
        if predicate():
            return True
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(interval)


@pytest.mark.asyncio
async def test_end_conversation_atomic_idempotency():
    conversation_id = f"call-test-{uuid.uuid4().hex[:8]}"
    store.create_conversation(conversation_id)

    first = store.end_conversation(conversation_id, "answered", "First summary.")
    second = store.end_conversation(conversation_id, "abandoned", "Second summary should not apply.")

    assert first is True
    assert second is False
    assert store.conversation_outcome(conversation_id) == "answered"
    with store._conn() as c:
        row = c.execute("SELECT summary FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    assert row["summary"] == "First summary."


@pytest.mark.asyncio
async def test_participant_disconnect_marks_abandoned_and_deletes_room(sessions):
    ctx, session, conversation_id = await _start_call(sessions)

    session.emit("close", CloseEvent(reason=CloseReason.PARTICIPANT_DISCONNECTED))

    assert await _wait_until(lambda: store.conversation_outcome(conversation_id) is not None)
    assert store.conversation_outcome(conversation_id) == "abandoned"
    assert ctx.delete_room_calls == 1

    await ctx.shutdown_callback()  # cancels the watchdog task so it doesn't leak into other tests


@pytest.mark.asyncio
async def test_error_close_flags_needs_human_and_deletes_room(sessions):
    ctx, session, conversation_id = await _start_call(sessions)

    session.emit("close", CloseEvent(reason=CloseReason.ERROR))

    assert await _wait_until(lambda: store.conversation_outcome(conversation_id) is not None)
    assert store.conversation_outcome(conversation_id) == "callback"
    assert ctx.delete_room_calls == 1
    with store._conn() as c:
        row = c.execute("SELECT needs_human FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    assert row["needs_human"] == 1

    await ctx.shutdown_callback()


@pytest.mark.asyncio
async def test_room_deletion_not_gated_on_outcome_write_winning_the_race(sessions):
    """A conversation another path already closed must still get its room deleted, and the
    ERROR path must not flag_needs_human for a race it lost (preserved decisions #5)."""
    ctx, session, conversation_id = await _start_call(sessions)
    store.end_conversation(conversation_id, "answered", "Model ended the call normally first.")

    session.emit("close", CloseEvent(reason=CloseReason.ERROR))

    assert await _wait_until(lambda: ctx.delete_room_calls >= 1)
    assert store.conversation_outcome(conversation_id) == "answered"  # untouched by the losing ERROR path
    with store._conn() as c:
        row = c.execute("SELECT needs_human FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    assert row["needs_human"] == 0

    await ctx.shutdown_callback()


@pytest.mark.asyncio
async def test_room_deletion_not_gated_on_flag_needs_human_succeeding(sessions, monkeypatch):
    """A failure in flag_needs_human() must not prevent ctx.delete_room() from being attempted."""
    ctx, session, conversation_id = await _start_call(sessions)

    def _boom(_conversation_id):
        raise RuntimeError("simulated flag_needs_human failure")

    monkeypatch.setattr(store, "flag_needs_human", _boom)

    session.emit("close", CloseEvent(reason=CloseReason.ERROR))

    assert await _wait_until(lambda: ctx.delete_room_calls >= 1)
    # end_conversation itself already succeeded and won the race before flag_needs_human blew up
    assert store.conversation_outcome(conversation_id) == "callback"

    await ctx.shutdown_callback()


@pytest.mark.asyncio
async def test_shutdown_bounds_wait_and_cancels_a_hung_cleanup_task(sessions, monkeypatch):
    """A cleanup task still in flight at shutdown must be waited on up to a bound, then cancelled
    and awaited (not left dangling), and shutdown must still complete promptly."""
    monkeypatch.setattr(agent_module, "SESSION_CLEANUP_SHUTDOWN_TIMEOUT_SECONDS", 0.05)
    ctx, session, conversation_id = await _start_call(sessions)

    cancelled = asyncio.Event()

    async def _hanging_delete_room(room_name=None):
        ctx.delete_room_calls += 1
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    ctx.delete_room = _hanging_delete_room

    session.emit("close", CloseEvent(reason=CloseReason.PARTICIPANT_DISCONNECTED))
    await asyncio.sleep(0)  # let the cleanup task start and reach the hanging delete_room call

    await asyncio.wait_for(ctx.shutdown_callback(), timeout=2.0)

    assert cancelled.is_set()
    # the outcome write (which happens before the hanging delete_room call in the try/finally)
    # already landed, so _on_shutdown's own fallback correctly sees it as non-None and leaves it
    assert store.conversation_outcome(conversation_id) == "abandoned"


@pytest.mark.asyncio
async def test_job_shutdown_still_closes_an_unclosed_conversation(sessions):
    """No close event at all (e.g. the caller's participant vanished in a way that tears the
    job down directly) — the existing _on_shutdown backstop must still mark it abandoned."""
    ctx, _session, conversation_id = await _start_call(sessions)

    await ctx.shutdown_callback()

    assert store.conversation_outcome(conversation_id) == "abandoned"
