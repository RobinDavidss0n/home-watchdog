"""The figures the parts hand each other. Shapes only, no logic.

Every moment is an aware datetime in UTC. Rates are in Mbit/s (1 Mbit = 1 000 000 bits)
and losses in percent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

GATEWAY = "gateway"
INTERNET = ("internet_1", "internet_2")
TARGETS = (GATEWAY, *INTERNET)

LINE, PC = "line", "pc"

LIMITED, OUTAGE = "limited", "outage"


@dataclass(frozen=True)
class Counters:
    """A router port's counters, as they stand. `bytes_in` is what the port received:
    the line's is download, the PC port's is what the PC sent (its upload)."""

    bytes_in: int
    bytes_out: int
    errors: int  # received and sent ones together


@dataclass(frozen=True)
class Reading:
    """One look at the line. `at` is a whole 5 seconds (12:00:05), when the counters
    were read. `pings` holds, per target, the reply time in ms of each ping sent since the
    reading before and before `at`, None for a lost one; a target without any may be left
    out. `ports` has LINE and PC, or is None when the router didn't answer."""

    at: datetime
    pings: dict[str, list[float | None]]
    ports: dict[str, Counters] | None


@dataclass(frozen=True)
class Pings:
    """One target's pings in a period. `ms` is the mean reply time of those answered,
    None when none was."""

    sent: int
    lost: int
    ms: float | None


@dataclass(frozen=True)
class Traffic:
    """Bytes and new errors in a period, seen from the house: down is towards it."""

    line_down: int
    line_up: int
    line_errors: int
    pc_down: int
    pc_up: int
    pc_errors: int


@dataclass(frozen=True)
class DetailRow:
    """10 seconds from `start` (12:00:00, 12:00:10, ...). `pings` has all of TARGETS.
    `traffic` is None when it isn't known."""

    start: datetime
    pings: dict[str, Pings]
    traffic: Traffic | None


@dataclass(frozen=True)
class Minute:
    """A wall-clock minute from `start`: its rows summed, `ms` being the mean of all the
    minute's replies. `down_max` and `up_max` are the line's highest 10-second rate each
    way; None, as `traffic`, when the traffic isn't known."""

    start: datetime
    pings: dict[str, Pings]
    traffic: Traffic | None
    down_max: float | None
    up_max: float | None


@dataclass(frozen=True)
class Spell:
    """A stretch when the line was LIMITED or in OUTAGE, from the start of its first bad
    minute to the end of its last one (so far, while `running`).

    The figures are over every judged minute from start to end, also the clean ones between
    bad ones, but neither those after the last bad one nor any that isn't judged. A minute's
    loss is the mean of the two internet targets' losses: `worst_loss` is the highest
    minute's, `mean_loss` the two targets' lost pings out of those sent. The rates are the
    line's, the mean one over the minutes whose traffic is known. `pc_share` is the PC's
    download in percent of the line's, None when nothing was downloaded; it can pass 100,
    since traffic inside the house goes through the PC's port too. `errors` is new errors on
    both ports. Rates, share and errors are None when no judged minute's traffic is known."""

    kind: str
    start: datetime
    end: datetime
    running: bool
    worst_loss: float
    mean_loss: float
    down_max: float | None
    down_mean: float | None
    up_max: float | None
    up_mean: float | None
    pc_share: float | None
    errors: int | None
