"""The core: readings in, figures and spells out. No I/O, clock or thread of its own.

A reading belongs to the 10-second row and the wall-clock minute that hold the moment just
before its `at`: 12:00:10 is the last one of the row from 12:00:00. A row or minute closes
as soon as a reading at or past its end has come, and goes to the store and then the
publisher. Time with no reading in it gives no row and no minute. What isn't closed when
the service stops is dropped.

**Traffic.** A row's is the difference between the counters at its end and at the end of
the row before. It isn't known when either wasn't read (the router silent, a start, a gap)
or when any counter is lower than before (the router restarted). A minute's is known when
all six of its rows' are.

**The rule.** A minute is judged only when every target got at least half of its pings sent.
Then it is, with `loss_percent` and `full_line_mbps` from the settings:
- *outage*: no ping to either internet target answered, and the gateway answers.
- *clean*: loss under `loss_percent` to at least one internet target, or a direction's
  highest 10-second rate over `full_line_mbps`.
- *limited*: the rest, when the gateway answers and, for the first minute of a spell, the
  traffic is known. A running spell goes on by the loss alone.
- no minute at all: what is left. It neither carries on a spell nor counts as clean.
The gateway answers when its own loss is under `loss_percent`: above that the fault is
nearer than the line (the gateway restarting).

**Spells.** A limited spell ends at the fifth clean minute in a row; a minute that isn't
judged, or wasn't measured, doesn't break the row. It ends too when an outage starts. An
outage ends at the first judged minute that isn't one, and loss from that minute on is a new
limited spell. Either ends when the service's last judged minute ended over 10 minutes before
a reading's `at` (the service or the gateway was away), also right after a start. Whatever
ended it, its end is the end of its last bad minute.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from .model import DetailRow, Reading, Spell
from .store import Store


@dataclass(frozen=True)
class WatchSettings:
    loss_percent: float = 10
    full_line_mbps: float = 900
    pings_per_minute: int = 120  # sent to each target


class Publisher(Protocol):
    """Where the figures go (Home Assistant: ha.HaPublisher)."""

    def figures(self, row: DetailRow, port_errors: int | None) -> None:
        """Every closed row. `port_errors` is the two ports' error counters added up, as they
        stand at the row's end; None when the row's traffic is."""

    def spells(self, recent: Sequence[Spell], last_week: int) -> None:
        """At the first reading, and after every closed minute and every spell that ended.
        `recent` is the last 10 spells of both kinds, newest first, so a running one is
        first. `last_week` is how many, of all, started in the 7 days before the reading."""


class Watch:
    def __init__(self, settings: WatchSettings, store: Store, publisher: Publisher) -> None:
        """Takes up the spell the store says was running. Nothing is published yet."""

    def take(self, reading: Reading) -> None:
        """The next reading. One that isn't later than the one before (the clock was set
        back) is logged and dropped."""
