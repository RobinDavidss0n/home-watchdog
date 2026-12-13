"""Wires the parts together and keeps time.

Every whole 5 seconds the router is read; the pings sent before that moment are settled
2 seconds later, and then both go to the Watch as one Reading at that moment. A read takes 4
seconds at most, so no moment is missed while the router is silent."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import datetime

from .config import Config

READING_SECONDS = 5


def ticks(now: Callable[[], datetime], sleep: Callable[[float], bool]) -> Iterator[datetime]:
    """The moments to read at: waits for each whole 5 seconds of the clock and gives it, exactly
    (no microseconds). Never the same one twice, also when a sleep ends a little early. When
    the caller was busy past some, they are skipped, not caught up. Ends when
    `sleep(seconds)` returns True: the service is stopping (threading.Event.wait)."""
    return iter(())


def run(config: Config, stop: threading.Event) -> None:
    """Runs until `stop` is set, then says offline to Home Assistant and closes everything."""
