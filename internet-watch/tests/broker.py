"""A small MQTT 3.1.1 broker on localhost: it takes connections and messages, and remembers
them per connection. It holds no subscriptions and, like a broker restarted without
persistence, no retained messages."""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Self

CONNECT, PUBLISH, PINGREQ, DISCONNECT = 1, 3, 12, 14


@dataclass
class Message:
    topic: str
    payload: str
    retain: bool


@dataclass
class Connection:
    client_id: str
    username: str | None
    password: str | None
    will: Message | None
    messages: list[Message] = field(default_factory=list)
    said_goodbye: bool = False  # a DISCONNECT came, so the will isn't sent

    @property
    def latest(self) -> dict[str, str]:
        return {message.topic: message.payload for message in self.messages}


class Broker:
    """`refuse` makes it refuse every login."""

    def __init__(self, port: int = 0, refuse: bool = False) -> None:
        self.refuse = refuse
        self.connections: list[Connection] = []
        self._sockets: list[socket.socket] = []
        self._listener = socket.create_server(("127.0.0.1", port))
        self.port = self._listener.getsockname()[1]

    def __enter__(self) -> Self:
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def __exit__(self, *_) -> None:
        # shutdown wakes the accept; close alone leaves the port taken until then.
        with contextlib.suppress(OSError):
            self._listener.shutdown(socket.SHUT_RDWR)
        self._listener.close()
        self.drop()

    def drop(self) -> None:
        """Cuts every connection."""
        for sock in self._sockets:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
        self._sockets.clear()

    def _accept(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                sock, _ = self._listener.accept()
                self._sockets.append(sock)
                threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock: socket.socket) -> None:
        connection = None
        with contextlib.suppress(OSError, EOFError), sock, sock.makefile("rb") as stream:
            while True:
                kind, flags, body = _packet(stream)
                if kind == CONNECT:
                    connection = _connection(body)
                    self.connections.append(connection)
                    sock.sendall(bytes([0x20, 2, 0, 5 if self.refuse else 0]))
                    if self.refuse:
                        return
                elif kind == PUBLISH:
                    topic, rest = _text(body)
                    if flags & 0b110:  # QoS 1: it wants an answer
                        sock.sendall(bytes([0x40, 2]) + rest[:2])
                        rest = rest[2:]
                    connection.messages.append(Message(topic, rest.decode(), bool(flags & 1)))
                elif kind == PINGREQ:
                    sock.sendall(bytes([0xD0, 0]))
                elif kind == DISCONNECT:
                    connection.said_goodbye = True
                    return


def _packet(stream) -> tuple[int, int, bytes]:
    first = _read(stream, 1)[0]
    length = shift = 0
    while True:
        byte = _read(stream, 1)[0]
        length |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return first >> 4, first & 15, _read(stream, length)


def _read(stream, count: int) -> bytes:
    data = stream.read(count)
    if len(data) < count:
        raise EOFError
    return data


def _text(data: bytes) -> tuple[str, bytes]:
    length = int.from_bytes(data[:2])
    return data[2 : 2 + length].decode(), data[2 + length :]


def _connection(body: bytes) -> Connection:
    _, rest = _text(body)  # "MQTT"
    flags = rest[1]
    client_id, rest = _text(rest[4:])
    will = username = password = None
    if flags & 0b100:
        topic, rest = _text(rest)
        payload, rest = _text(rest)
        will = Message(topic, payload, bool(flags & 0b100000))
    if flags & 0b10000000:
        username, rest = _text(rest)
    if flags & 0b1000000:
        password, rest = _text(rest)
    return Connection(client_id, username, password, will)


def until(condition: Callable[[], object], seconds: float = 10) -> bool:
    """Waits until the condition holds; whether it came to."""
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True
