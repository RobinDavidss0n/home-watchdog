"""Reads the router's port counters over SNMP v3 (SHA, AES-128), with pysnmp."""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import Counters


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
        pass

    def read(self) -> dict[str, Counters] | None:
        """The counters of LINE and PC, all from one request. None when the router doesn't
        answer, refuses the login, lacks a port by that name, or lacks one of the figures.
        Never raises, and is back within 4 seconds whatever happens.

        Each read asks for the ports' names along with the figures: when a name is no longer
        the port's (the router restarted and numbered its ports anew), the read gives None and
        the next one finds the ports again, so another port's counters never pass for these.

        A failure is logged once, with why, when it starts or its reason changes, and once
        when the router is read again. The password is never logged."""
        return None
