"""Pings the targets, twice a second each, over an ICMP datagram socket (no root needed where
the system's net.ipv4.ping_group_range allows it, as Docker and Ubuntu do)."""

from __future__ import annotations

import itertools
import logging
import select
import socket
import struct
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .trouble import Trouble

log = logging.getLogger(__name__)

PINGS_PER_SECOND = 2
REPLY_TIMEOUT_SECONDS = 2.0

SECONDS_BETWEEN_PINGS = 1 / PINGS_PER_SECOND
ECHO_REQUEST, ECHO_REPLY = 8, 0
HEADER = struct.Struct("!BBHHH")  # type, code, checksum, identifier, sequence number
PAYLOAD = b"internet-watch".ljust(56, b".")  # as long as ping's
LARGEST_PACKET = 65535


def open_socket() -> socket.socket:
    """The non-blocking socket a Pinger uses."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
    except PermissionError as err:
        raise PermissionError(
            err.errno, "this system doesn't let this user ping (see its net.ipv4.ping_group_range)"
        ) from err
    sock.setblocking(False)
    return sock


@dataclass
class _Ping:
    address: str
    sequence: int
    sent_at: float
    ms: float | None = None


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
        self._targets = dict(targets)
        self._sock = sock
        self._clock = clock
        self._sequences = (number % 2**16 for number in itertools.count())
        self._next_due = clock()
        self._lock = threading.Lock()  # over the two below
        self._pings: dict[str, deque[_Ping]] = {name: deque() for name in targets}  # those not handed out yet
        self._unanswered: dict[int, _Ping] = {}  # those of them, by sequence number
        self._send_trouble = {name: Trouble(log, over=f"pings to {name} go out again") for name in targets}
        self._thread = threading.Thread(target=self._run, name="pinger", daemon=True)
        self._stopping = False
        self._ended_by: Exception | None = None

    def step(self) -> None:
        """Takes in the replies that have come, and sends each target the ping now due, the
        first at the first step. Never waits. Pings whose time passed without a step (the
        machine was paused) aren't sent afterwards: after a pause one goes out, and then
        twice a second again. An error from the socket is the ping's: it counts as lost."""
        with self._lock:
            self._take_replies()
            now = self._clock()
            if now >= self._next_due:
                missed = now >= self._next_due + SECONDS_BETWEEN_PINGS
                self._next_due = (now if missed else self._next_due) + SECONDS_BETWEEN_PINGS
                for name, address in self._targets.items():
                    self._send(name, address)

    def results(self, until: float) -> dict[str, list[float | None]]:
        """Per target the pings sent before `until` (on the clock) and not handed out before,
        in the order sent: the reply time in ms, None for one that got no reply within
        REPLY_TIMEOUT_SECONDS, also when a reply came later. To be called when `until` is
        that long ago. Safe to call while the thread runs. Raises RuntimeError when the thread
        has ended by an error: without it every figure would be missing from then on."""
        if self._ended_by is not None:
            raise RuntimeError("the pinging has stopped") from self._ended_by
        with self._lock:
            return {name: self._handed_out(pings, until) for name, pings in self._pings.items()}

    def start(self) -> None:
        """Starts the thread."""
        self._thread.start()

    def stop(self) -> None:
        """Ends the thread and closes the socket."""
        self._stopping = True
        if self._thread.is_alive():
            self._thread.join()
        self._sock.close()

    def _run(self) -> None:
        try:
            while not self._stopping:
                self.step()
                # At most the time between two pings, so stop needn't wake it.
                select.select([self._sock], [], [], max(0, self._next_due - self._clock()))
        except Exception as err:  # noqa: BLE001 - handed to whoever asks for the results
            self._ended_by = err

    def _send(self, name: str, address: str) -> None:
        ping = _Ping(address, next(self._sequences), self._clock())
        self._pings[name].append(ping)
        self._unanswered[ping.sequence] = ping
        try:
            self._sock.sendto(_echo_request(ping.sequence), (address, 0))
        except OSError as err:  # no route, say: the ping is lost, as it would be on the way
            self._send_trouble[name].met(f"can't send pings to {name}", err)
        else:
            self._send_trouble[name].gone()

    def _take_replies(self) -> None:
        while True:
            try:
                packet, (sender, _) = self._sock.recvfrom(LARGEST_PACKET)
            except BlockingIOError:
                return
            except OSError as err:  # an earlier ping's, which stays unanswered
                log.debug("error while receiving: %s", err)
                return
            now = self._clock()
            if len(packet) < HEADER.size:
                continue
            kind, _, _, _, sequence = HEADER.unpack_from(packet)
            ping = self._unanswered.get(sequence)
            if kind != ECHO_REPLY or ping is None or ping.address != sender:
                continue
            del self._unanswered[sequence]
            waited = now - ping.sent_at
            if waited <= REPLY_TIMEOUT_SECONDS:
                ping.ms = waited * 1000

    def _handed_out(self, pings: deque[_Ping], until: float) -> list[float | None]:
        answers = []
        while pings and pings[0].sent_at < until:
            ping = pings.popleft()
            self._unanswered.pop(ping.sequence, None)
            answers.append(ping.ms)
        return answers


def _echo_request(sequence: int) -> bytes:
    unsummed = HEADER.pack(ECHO_REQUEST, 0, 0, 0, sequence) + PAYLOAD
    return HEADER.pack(ECHO_REQUEST, 0, _checksum(unsummed), 0, sequence) + PAYLOAD


def _checksum(packet: bytes) -> int:
    """RFC 1071's, of a packet of even length."""
    total = sum(word for (word,) in struct.iter_unpack("!H", packet))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF
