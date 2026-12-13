"""A router's SNMP side on localhost: a real SNMP v3 responder (pysnmp), behind a relay that
can go silent, or have another router (the same one restarted) put in its place."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import threading
import time
from dataclasses import dataclass
from typing import Self

from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import cmdrsp, context
from pysnmp.proto import rfc1902, rfc1905
from pysnmp.smi.error import GenError
from pysnmp.smi.instrum import AbstractMibInstrumController

USER = "example"
PASSWORD = "snmp-example-password"
ENGINE_ID = bytes.fromhex("8000000001020304")


@dataclass
class Port:
    name: str
    bytes_in: int
    bytes_out: int
    errors_in: int = 0
    errors_out: int = 0


def table(ports: dict[int, Port]) -> dict[tuple[int, ...], object]:
    """IF-MIB's rows for the ports, the 32-bit counters included, which wrap."""
    rows = {}
    for index, port in ports.items():
        for oid, value in {
            (1, 3, 6, 1, 2, 1, 2, 2, 1, 1): rfc1902.Integer32(index),
            (1, 3, 6, 1, 2, 1, 2, 2, 1, 2): rfc1902.OctetString(port.name),
            (1, 3, 6, 1, 2, 1, 2, 2, 1, 10): rfc1902.Counter32(port.bytes_in % 2**32),
            (1, 3, 6, 1, 2, 1, 2, 2, 1, 14): rfc1902.Counter32(port.errors_in),
            (1, 3, 6, 1, 2, 1, 2, 2, 1, 16): rfc1902.Counter32(port.bytes_out % 2**32),
            (1, 3, 6, 1, 2, 1, 2, 2, 1, 20): rfc1902.Counter32(port.errors_out),
            (1, 3, 6, 1, 2, 1, 31, 1, 1, 1, 1): rfc1902.OctetString(port.name),
            (1, 3, 6, 1, 2, 1, 31, 1, 1, 1, 6): rfc1902.Counter64(port.bytes_in),
            (1, 3, 6, 1, 2, 1, 31, 1, 1, 1, 10): rfc1902.Counter64(port.bytes_out),
        }.items():
            rows[(*oid, index)] = value
    return rows


class _Mib(AbstractMibInstrumController):
    def __init__(self, router: SnmpRouter) -> None:
        self.router = router

    def read_variables(self, *asked, **_context):
        if self.router.refuses:
            raise GenError
        rows = self.router.rows()
        return [(name, rows.get(tuple(name), rfc1905.noSuchInstance)) for name, _ in asked]

    def read_next_variables(self, *asked, **_context):
        rows = self.router.rows()
        found = []
        for name, _ in asked:
            following = min((oid for oid in rows if oid > tuple(name)), default=None)
            found.append((name, rfc1905.endOfMibView) if following is None
                         else (rfc1902.ObjectName(following), rows[following]))  # fmt: skip
        return found


class SnmpRouter:
    """`ports` may be changed while it runs. `missing` are columns, by the end of their
    oid, it doesn't have: (31, 1, 1, 1, 6). `refuses` makes it answer a question for
    figures with an error (genErr)."""

    def __init__(self, ports: dict[int, Port], boots: int = 1) -> None:
        self.ports = ports
        self.missing: set[tuple[int, ...]] = set()
        self.refuses = False
        self.boots = boots
        self.port = 0
        self._ready = threading.Event()
        self._failed: BaseException | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def rows(self):
        return {oid: v for oid, v in table(self.ports).items()
                if not any(oid[6:-1] == column for column in self.missing)}  # fmt: skip

    def __enter__(self) -> Self:
        self._thread.start()
        assert self._ready.wait(10), "the SNMP responder didn't start"
        if self._failed:
            raise self._failed
        return self

    def __exit__(self, *_) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)

    def _serve(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._open())
        except BaseException as err:  # noqa: BLE001 - handed to the test
            self._failed = err
            self._ready.set()
            return
        self._ready.set()
        self._loop.run_forever()
        self._engine.close_dispatcher()
        self._loop.run_until_complete(asyncio.sleep(0))

    async def _open(self) -> None:
        self._engine = snmp = engine.SnmpEngine(rfc1902.OctetString(ENGINE_ID))
        (boots,) = snmp.get_mib_builder().import_symbols("__SNMP-FRAMEWORK-MIB", "snmpEngineBoots")
        boots.syntax = boots.syntax.clone(self.boots)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        transport = udp.UdpAsyncioTransport().open_server_mode(("127.0.0.1", self.port))
        config.add_transport(snmp, udp.DOMAIN_NAME, transport)
        config.add_v3_user(snmp, USER, config.USM_AUTH_HMAC96_SHA, PASSWORD, config.USM_PRIV_CFB128_AES, PASSWORD)
        config.add_vacm_user(snmp, 3, USER, "authPriv", (1, 3, 6, 1, 2, 1))
        served = context.SnmpContext(snmp)
        served.unregister_context_name(b"")
        served.register_context_name(b"", _Mib(self))
        for responder in (cmdrsp.GetCommandResponder, cmdrsp.NextCommandResponder, cmdrsp.BulkCommandResponder):
            responder(snmp, served)
        await asyncio.sleep(0.05)  # the transport opens in a task of its own


class Relay:
    """The address the service is given. `behind` is the router that answers there."""

    def __init__(self, behind: SnmpRouter) -> None:
        self.behind = behind
        self.silent = False
        self.delay = 0.0  # seconds before each answer is passed on
        self._front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._front.bind(("127.0.0.1", 0))
        self._front.settimeout(0.1)
        self.port = self._front.getsockname()[1]
        self._open = True
        self._thread = threading.Thread(target=self._pass_on, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_) -> None:
        self._open = False
        self._thread.join(5)
        self._front.close()

    def _pass_on(self) -> None:
        while self._open:
            with contextlib.suppress(TimeoutError):
                packet, client = self._front.recvfrom(65535)
                if self.silent:
                    continue
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as back:
                    back.settimeout(0.5)
                    back.sendto(packet, ("127.0.0.1", self.behind.port))
                    answer = back.recv(65535)
                    time.sleep(self.delay)
                    self._front.sendto(answer, client)
