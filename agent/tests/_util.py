"""Small helpers shared across the cleanup test modules."""

from __future__ import annotations

import asyncio
import time
from typing import Callable


async def wait_until(predicate: Callable[[], bool], timeout: float = 2.0, interval: float = 0.02) -> bool:
    """Polls `predicate` until it's true or `timeout` elapses. Used instead of a fixed sleep so
    tests are both fast (return as soon as the condition holds) and not flaky under load."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return predicate()
