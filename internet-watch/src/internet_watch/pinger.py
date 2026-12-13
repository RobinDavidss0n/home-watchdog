"""Pings the targets, twice a second each, over an ICMP datagram socket (no root needed where
the system's net.ipv4.ping_group_range allows it, as Docker and Ubuntu do)."""

from __future__ import annotations

import socket
import time
from collections.abc import Callable, Mapping

PINGS_PER_SECOND = 2
REPLY_TIMEOUT_SECONDS = 2.0


def open_socket() -> socket.socket:
    """The non-blocking socket a Pinger uses."""
    return socket.socket()


class Pinger:
    """`start` runs `step` in a thread of its own, woken by the socket or when the next
    ping is due, so reply times are right whatever else the service does.

    Of the socket it uses sendto(packet, (address, 0)), recvfrom(size), which raises
    BlockingIOError when there is nothing more, and, in the thread only, fileno(). The system
    puts its own identifier in the packets, so a reply is told by its sequence number (16 bits,
    so it starts over every few hours) and its sender. `clock` is seconds that only go
    forward."""

    def __init__(
        self, targets: Mapping[str, str], sock: socket.socket, clock: Callable[[], float] = time.monotonic
    ) -> None:
        """`targets` is name → IPv4 address."""

    def step(self) -> None:
        """Takes in the replies that have come, and sends each target the ping now due, the
        first at the first step. Never waits. Pings whose time passed without a step (the
        machine was paused) aren't sent afterwards: after a pause one goes out, and then
        twice a second again. An error from the socket is the ping's: it counts as lost."""

    def results(self, until: float) -> dict[str, list[float | None]]:
        """Per target the pings sent before `until` (on the clock) and not handed out before,
        in the order sent: the reply time in ms, None for one that got no reply within
        REPLY_TIMEOUT_SECONDS, also when a reply came later. To be called when `until` is
        that long ago. Safe to call while the thread runs."""
        return {}

    def start(self) -> None:
        """Starts the thread."""

    def stop(self) -> None:
        """Ends the thread and closes the socket."""
