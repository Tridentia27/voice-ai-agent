"""Fakes standing in for the LiveKit primitives agent.py touches directly, so tests can drive
agent.entrypoint() for real without ever constructing a real Room/JobContext/AgentSession or
loading a real VAD/LLM/STT/TTS plugin.

FakeAgentSession subclasses the SDK's own EventEmitter (livekit.rtc), so `.on`/`.off`/`.emit`
behave exactly like production and tests can emit the SDK's real ConversationItemAddedEvent /
ErrorEvent / CloseEvent instances — only the transport (audio, network, model inference) is fake.
"""

from __future__ import annotations

import asyncio
import types
from typing import Awaitable, Callable, Optional

from livekit import rtc


class FakeJobContext:
    """Stands in for livekit.agents.JobContext — exposes only the surface agent.entrypoint()
    actually touches: `.connect()`, `.room.name`, `.delete_room()`, `.add_shutdown_callback()`."""

    def __init__(self, room_name: str):
        self.room = types.SimpleNamespace(name=room_name)
        self.delete_room_calls: int = 0
        self.delete_room_call_times: list[float] = []
        self.delete_room_raises: Optional[BaseException] = None
        self._shutdown_callbacks: list[Callable[[], Awaitable[None]]] = []

    async def connect(self) -> None:
        return None

    async def delete_room(self) -> None:
        self.delete_room_calls += 1
        self.delete_room_call_times.append(asyncio.get_event_loop().time())
        if self.delete_room_raises is not None:
            raise self.delete_room_raises

    def add_shutdown_callback(self, callback: Callable[[], Awaitable[None]]) -> None:
        self._shutdown_callbacks.append(callback)

    async def fire_shutdown(self) -> None:
        """Simulates LiveKit invoking every registered shutdown callback — the general job
        shutdown fallback, distinct from a mid-call participant-disconnect close event."""
        for callback in list(self._shutdown_callbacks):
            await callback()


class FakeAgentSession(rtc.EventEmitter):
    """Stands in for livekit.agents.AgentSession."""

    def __init__(self):
        super().__init__()
        self.say_calls: list[tuple[str, bool]] = []
        self.started_with: Optional[dict] = None
        self.wait_for_idle_delay: float = 0.0
        self.wait_for_idle_raises: Optional[BaseException] = None

    async def start(self, *, agent, room) -> None:
        self.started_with = {"agent": agent, "room": room}

    async def say(self, text: str, allow_interruptions: bool = True) -> None:
        self.say_calls.append((text, allow_interruptions))

    async def wait_for_idle(self) -> None:
        if self.wait_for_idle_raises is not None:
            raise self.wait_for_idle_raises
        if self.wait_for_idle_delay:
            await asyncio.sleep(self.wait_for_idle_delay)


class FakeSileroVAD:
    @classmethod
    def load(cls, *_a, **_k):
        return None  # never inspected — AgentSession itself is replaced by FakeAgentSession


class FakeSileroModule:
    VAD = FakeSileroVAD


class FakeAnthropicLLM:
    def __init__(self, *_a, **_k):
        pass


class FakeAnthropicPluginModule:
    LLM = FakeAnthropicLLM


class FakeInferenceSTT:
    def __init__(self, *_a, **_k):
        pass


class FakeInferenceTTS:
    def __init__(self, *_a, **_k):
        pass


class FakeInferenceModule:
    STT = FakeInferenceSTT
    TTS = FakeInferenceTTS
