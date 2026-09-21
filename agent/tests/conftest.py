"""Session-wide test scaffolding.

agent.py imports two real LiveKit plugin packages at module load time
(`livekit.plugins.silero`, `livekit.plugins.anthropic`) that are never installed for tests — the
real packages pull in a VAD model and a live Anthropic client, neither of which any test here
should ever touch. Fake stand-ins are registered in sys.modules *before* `import agent` runs
anywhere, so the import itself never tries to load a real model. The base `livekit-agents` package
(no extras) IS installed for real, so tests get the SDK's actual JobContext/AgentSession/
CloseReason/CloseEvent shapes rather than a hand-rolled guess at them — the `patched_agent` fixture
below additionally replaces every plugin constructor and AgentSession itself on a per-test basis,
so no test ever loads a real model or touches the network even indirectly.

agent.py also calls `store.init_db()` at import time. DATA_DIR is pointed at a fresh temp
directory before that first import, so tests never touch a developer's real squawkvoice.db. Tests
don't get a fresh database each: they get a fresh, randomly generated conversation id instead
(every store function is keyed by conversation id), which is enough isolation and avoids having to
reload agent/store/dental_agent between tests.

agent.py/store.py/dental_agent.py use bare top-level imports (`import store`, not
`from agent import store`) and aren't a package (no agent/__init__.py), so agent/ itself is put on
sys.path explicitly here rather than relying on how pytest happens to be invoked (`pytest` vs
`python -m pytest` put different directories on sys.path by default).
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import types
import uuid
from pathlib import Path
from typing import Optional

import pytest

pytest_plugins: list[str] = []

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _install_fake_plugin_packages() -> None:
    if "livekit.plugins.silero" in sys.modules:
        return

    fake_silero = types.ModuleType("livekit.plugins.silero")

    class _ImportTimeFakeVAD:
        @classmethod
        def load(cls, *_a, **_k):
            return None

    fake_silero.VAD = _ImportTimeFakeVAD

    fake_anthropic = types.ModuleType("livekit.plugins.anthropic")

    class _ImportTimeFakeLLM:
        def __init__(self, *_a, **_k):
            pass

    fake_anthropic.LLM = _ImportTimeFakeLLM

    fake_plugins_pkg = types.ModuleType("livekit.plugins")
    fake_plugins_pkg.silero = fake_silero
    fake_plugins_pkg.anthropic = fake_anthropic

    sys.modules["livekit.plugins"] = fake_plugins_pkg
    sys.modules["livekit.plugins.silero"] = fake_silero
    sys.modules["livekit.plugins.anthropic"] = fake_anthropic


_install_fake_plugin_packages()
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="squawkvoice-test-"))

import agent  # noqa: E402
import dental_agent  # noqa: E402
import email_notify  # noqa: E402
import gcal  # noqa: E402
import sms  # noqa: E402
import store  # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))
from fakes import (  # noqa: E402
    FakeAgentSession,
    FakeAnthropicPluginModule,
    FakeInferenceModule,
    FakeJobContext,
    FakeSileroModule,
)


@pytest.fixture
def no_external_services(monkeypatch):
    """Fails loudly if any test path reaches for a real Twilio/SMTP/Google Calendar call. None of
    the cleanup scenarios in this suite ever book an appointment, so none of them should reach
    these — this fixture turns a silent real call into a hard test failure instead."""

    def _forbidden(name):
        def _raise(*_a, **_k):
            raise AssertionError(f"{name} must not be called from a cleanup test")

        return _raise

    monkeypatch.setattr(sms, "send_sms", _forbidden("sms.send_sms"))
    monkeypatch.setattr(email_notify, "send_email", _forbidden("email_notify.send_email"))
    monkeypatch.setattr(gcal, "create_event", _forbidden("gcal.create_event"))


@pytest.fixture
def patched_agent(monkeypatch, no_external_services):
    """Replaces every plugin constructor agent.entrypoint() calls (VAD.load, inference.STT/TTS,
    anthropic.LLM) and AgentSession itself with fakes, so entrypoint() runs for real with no model
    load, no LiveKit connection, and no network I/O anywhere in the call. Returns the list of
    FakeAgentSession instances constructed so far (entrypoint() only ever constructs one per call,
    so tests read `patched_agent[-1]` for the current one)."""
    created: list[FakeAgentSession] = []

    class _FakeAgentSessionFactory:
        def __call__(self, *_a, **_k):
            session = FakeAgentSession()
            created.append(session)
            return session

    monkeypatch.setattr(agent, "silero", FakeSileroModule)
    monkeypatch.setattr(agent, "anthropic", FakeAnthropicPluginModule)
    monkeypatch.setattr(agent, "inference", FakeInferenceModule)
    monkeypatch.setattr(agent, "AgentSession", _FakeAgentSessionFactory())

    return created


@pytest.fixture
def make_ctx():
    def _make(room_name: Optional[str] = None) -> FakeJobContext:
        return FakeJobContext(room_name or f"room-{uuid.uuid4().hex}")

    return _make


class RunningCall:
    """What a test gets back from the `running_call` fixture: everything needed to drive a call
    that's already past its greeting, without exposing agent.entrypoint()'s internals directly."""

    def __init__(self, ctx, session, watchdog_task):
        self.ctx = ctx
        self.session = session
        self.watchdog_task = watchdog_task
        self.conversation_id = ctx.room.name
        # FrontDeskAgent stashes the same SharedState instance agent.py's entrypoint() built,
        # which is the only handle a test has on shared.on_ended (agent.py's `_hangup` closure) —
        # entrypoint() never returns or otherwise exposes it directly.
        self.shared = session.started_with["agent"].shared


@pytest.fixture
async def running_call(patched_agent, make_ctx):
    ctx = make_ctx()
    tasks_before = set(asyncio.all_tasks())
    await agent.entrypoint(ctx)
    session = patched_agent[-1]
    new_tasks = set(asyncio.all_tasks()) - tasks_before
    assert len(new_tasks) == 1, f"expected exactly one background task (the watchdog), got {new_tasks}"
    watchdog_task = new_tasks.pop()

    call = RunningCall(ctx, session, watchdog_task)
    try:
        yield call
    finally:
        # Always let the job's shutdown callback run so a still-sleeping watchdog task from this
        # call doesn't leak into the next test — harmless if the call already ended cleanly, since
        # _on_shutdown only records an outcome when one isn't already set.
        await ctx.fire_shutdown()
        if not watchdog_task.done():
            watchdog_task.cancel()
        try:
            await watchdog_task
        except (asyncio.CancelledError, Exception):
            pass
