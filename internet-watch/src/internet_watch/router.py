"""Reads the router's port counters over SNMP v3 (SHA, AES-128), with pysnmp."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field

from pysnmp.hlapi.v3arch.asyncio import (
    USM_AUTH_HMAC96_SHA,
    USM_PRIV_CFB128_AES,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    UsmUserData,
    bulk_cmd,
    get_cmd,
)
from pysnmp.proto.errind import RequestTimedOut
from pysnmp.proto.rfc1905 import EndOfMibView, NoSuchInstance, NoSuchObject

from .model import LINE, PC, Counters
from .trouble import Trouble

log = logging.getLogger(__name__)

# Columns of IF-MIB, by number: pysnmp doesn't come with that MIB.
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
IF_HC_IN_OCTETS = "1.3.6.1.2.1.31.1.1.1.6"
IF_HC_OUT_OCTETS = "1.3.6.1.2.1.31.1.1.1.10"
IF_IN_ERRORS = "1.3.6.1.2.1.2.2.1.14"
IF_OUT_ERRORS = "1.3.6.1.2.1.2.2.1.20"
COLUMNS = (IF_NAME, IF_HC_IN_OCTETS, IF_HC_OUT_OCTETS, IF_IN_ERRORS, IF_OUT_ERRORS)

# SNMP v3's own limits: pysnmp or the router refuses a login past them at every read.
LONGEST_USERNAME_BYTES = 32
SHORTEST_PASSWORD = 8

READ_TIMEOUT_SECONDS = 3.5  # for a whole read, however many answers it takes
NAMES_PER_ANSWER = 25
NO_VALUE = (NoSuchObject, NoSuchInstance, EndOfMibView)


@dataclass(frozen=True)
class RouterSettings:
    host: str
    username: str
    password: str = field(repr=False)  # for both signing and encryption
    line: str  # the ports' interface names
    pc: str
    port: int = 161
    timeout_seconds: float = 1.5  # for an answer; asked twice before giving up


class Router:
    """The ports are found by name in IF-MIB's ifName, at the first read and after a failed
    one. Their figures are ifHCInOctets and ifHCOutOctets (64 bits), and ifInErrors plus
    ifOutErrors. Nothing is asked before the first read."""

    def __init__(self, settings: RouterSettings) -> None:
        self._settings = settings
        # pysnmp works only in an event loop. This one runs while a read does.
        self._loop = asyncio.new_event_loop()
        self._session: _Session | None = None
        self._trouble = Trouble(log, over="the router is read again")

    def read(self) -> dict[str, Counters] | None:
        """The counters of LINE and PC, all from one request. None when the router doesn't
        answer, refuses the login, lacks a port by that name, or lacks one of the figures.
        Never raises, and is back within 4 seconds whatever happens.

        Each read asks for the ports' names along with the figures: when a name is no longer
        the port's (the router restarted and numbered its ports anew), the read gives None and
        the next one finds the ports again, so another port's counters never pass for these.

        A failure is logged once, with why, when it starts or its reason changes, and once
        when the router is read again. The password is never logged."""
        try:
            counters = self._loop.run_until_complete(asyncio.wait_for(self._read(), READ_TIMEOUT_SECONDS))
        except TimeoutError:
            self._failed("it doesn't answer, or too slowly")
        except _ReadError as err:
            self._failed(str(err))
        except Exception as err:  # noqa: BLE001 - whatever pysnmp raises, the pings must go on
            self._failed(f"{type(err).__name__}: {err}")
        else:
            self._trouble.gone()
            return counters
        return None

    def close(self) -> None:
        self._end_session()
        self._loop.close()

    async def _read(self) -> dict[str, Counters]:
        if self._session is None:
            self._session = await _Session.opened(self._settings)
        return await self._session.read()

    def _failed(self, why: str) -> None:
        self._trouble.met(f"can't read the router's counters: {why}")
        self._end_session()

    def _end_session(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None


class _ReadError(Exception):
    """Why a read gave nothing."""


class _Session:
    """What is learnt from the router: its SNMP engine's identity and clock (in pysnmp's engine)
    and the ports' numbers. None of it outlives a failed read, so a router that came back as
    another is met as new."""

    def __init__(self, settings: RouterSettings, target: UdpTransportTarget) -> None:
        self._ports = {LINE: settings.line, PC: settings.pc}  # names
        self._numbers: dict[str, int] | None = None
        self._engine = SnmpEngine()
        self._asking = (
            self._engine,
            UsmUserData(
                settings.username,
                authKey=settings.password,
                privKey=settings.password,
                authProtocol=USM_AUTH_HMAC96_SHA,
                privProtocol=USM_PRIV_CFB128_AES,
            ),
            target,
            ContextData(),
        )

    @classmethod
    async def opened(cls, settings: RouterSettings) -> _Session:
        address = (settings.host, settings.port)
        return cls(settings, await UdpTransportTarget.create(address, timeout=settings.timeout_seconds, retries=1))

    def close(self) -> None:
        self._engine.close_dispatcher()

    async def read(self) -> dict[str, Counters]:
        if self._numbers is None:
            self._numbers = await self._found()
        asked = [f"{column}.{self._numbers[port]}" for port in self._ports for column in COLUMNS]
        answer = _values(await get_cmd(*self._asking, *map(_asked_for, asked), lookupMib=False))
        values = [value for _, value in answer]
        each = len(COLUMNS)
        return {port: _counters(name, values[n * each :][:each]) for n, (port, name) in enumerate(self._ports.items())}

    async def _found(self) -> dict[str, int]:
        """The ports' numbers."""
        numbers = {name: number async for number, name in self._names()}
        for name in self._ports.values():
            if name not in numbers:
                raise _ReadError(f"it has no port called {name}")
        return {port: numbers[name] for port, name in self._ports.items()}

    async def _names(self) -> AsyncIterator[tuple[int, str]]:
        """Every port's number and name."""
        last = IF_NAME
        while True:
            answer = _values(await bulk_cmd(*self._asking, 0, NAMES_PER_ANSWER, _asked_for(last), lookupMib=False))
            for oid, value in answer:
                column, _, number = str(oid).rpartition(".")
                if column != IF_NAME or isinstance(value, NO_VALUE):
                    return
                yield int(number), _text(value)
                last = str(oid)
            if not answer:
                return


def _asked_for(oid: str) -> ObjectType:
    return ObjectType(ObjectIdentity(oid))


def _values(answer: tuple) -> Sequence[tuple]:
    """The (oid, value) pairs in what pysnmp gave."""
    failure, status, _, pairs = answer
    if isinstance(failure, RequestTimedOut):
        raise TimeoutError
    if failure:
        raise _ReadError(str(failure))
    if status:
        raise _ReadError(f"it refused the question: {status.prettyPrint()}")
    return pairs


def _text(value: object) -> str:
    return bytes(value).decode(errors="replace")


def _counters(name: str, values: Sequence[object]) -> Counters:
    """Of the port by that name, from the values of COLUMNS at its number."""
    if isinstance(values[0], NO_VALUE) or _text(values[0]) != name:
        raise _ReadError(f"{name} isn't where it was among its ports")
    if any(isinstance(value, NO_VALUE) for value in values):
        raise _ReadError(f"it lacks one of the counters of {name}")
    _, bytes_in, bytes_out, errors_in, errors_out = values
    return Counters(int(bytes_in), int(bytes_out), int(errors_in) + int(errors_out))
