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
ended it, its end is the end of its last bad minute. Its figures are over the judged minutes up
to then, clean ones included: one that isn't judged, or is no minute at all, is stored as any
other but is in none of them.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import astuple, dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum
from typing import Protocol

from .figures import loss_percent, mbps, mean_loss
from .model import (
    GATEWAY,
    INTERNET,
    LIMITED,
    LINE,
    OUTAGE,
    PC,
    TARGETS,
    Counters,
    DetailRow,
    Minute,
    Pings,
    Reading,
    Spell,
    Traffic,
)
from .store import Store

log = logging.getLogger(__name__)

ROW = timedelta(seconds=10)
MINUTE = timedelta(minutes=1)
ROWS_PER_MINUTE = MINUTE // ROW
CLEAN_MINUTES_TO_END = 5
LEFT_ALONE = timedelta(minutes=10)
RECENT_SPELLS = 10
WEEK = timedelta(days=7)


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
        self._settings = settings
        self._store = store
        self._publisher = publisher
        self._last_reading: datetime | None = None
        self._open_row: _OpenRow | None = None
        self._row_end = _RowEnd(None, None)  # of the row closed last
        self._rows: list[DetailRow] = []  # the open minute's closed ones
        self._running: _RunningSpell | None = None
        found = store.running_spell()
        if found is not None:
            self._take_up(*found)

    def take(self, reading: Reading) -> None:
        """The next reading. One that isn't later than the one before (the clock was set
        back) is logged and dropped."""
        first = self._last_reading is None
        if not first and reading.at <= self._last_reading:
            log.warning("dropped the reading of %s: the one before was of %s", reading.at, self._last_reading)
            return
        self._last_reading = reading.at
        row_start = _row_holding(reading.at)

        # What no reading came at the end of.
        if self._open_row is not None and self._open_row.start != row_start:
            self._close_row(None)
        minute_closed = bool(self._rows) and _minute_of(self._rows[0]) != _minute_start(row_start)
        if minute_closed:
            self._close_minute()
        left_alone = self._running is not None and reading.at - self._running.judged_until > LEFT_ALONE
        if left_alone:
            self._end_spell()

        if self._open_row is None:
            self._open_row = _OpenRow(row_start)
        self._open_row.add(reading.pings)
        if reading.at == row_start + ROW:
            self._close_row(reading.ports)
            if reading.at == _minute_start(row_start) + MINUTE:
                self._close_minute()
                minute_closed = True

        if first or minute_closed or left_alone:
            self._publish_spells()

    def _take_up(self, spell: Spell, minutes: Sequence[Minute]) -> None:
        """`minutes` are those stored since its start."""
        judged = [minute for minute in minutes if _judge(minute, self._settings) is not _Verdict.NONE]
        self._running = _RunningSpell.taken_up(spell, [minute for minute in judged if minute.start < spell.end])
        for minute in judged:
            if minute.start >= spell.end:
                self._weigh(minute)

    def _close_row(self, ports: dict[str, Counters] | None) -> None:
        """`ports` are the counters at the row's end."""
        start, before = self._open_row.start, self._row_end
        traffic = _traffic(before.ports, ports) if before.at == start else None
        row = DetailRow(start, {target: _summed(self._open_row.pings[target]) for target in TARGETS}, traffic)
        self._open_row = None
        self._row_end = _RowEnd(start + ROW, ports)
        self._rows.append(row)
        self._store.add_row(row)
        self._publisher.figures(row, None if traffic is None else ports[LINE].errors + ports[PC].errors)

    def _close_minute(self) -> None:
        minute = _minute(self._rows)
        self._rows = []
        self._store.add_minute(minute)
        self._weigh(minute)

    def _weigh(self, minute: Minute) -> None:
        """What the next minute means for the spells."""
        verdict = _judge(minute, self._settings)
        if verdict is _Verdict.NONE:
            return
        running = self._running
        if running is not None:
            if verdict.value == running.spell.kind:
                running.add_bad(minute)
                self._store.save_spell(running.spell)
            elif verdict is _Verdict.CLEAN and running.spell.kind == LIMITED:
                running.add_clean(minute)
                if len(running.clean) == CLEAN_MINUTES_TO_END:
                    self._end_spell()
            else:
                self._end_spell()
        if self._running is None and (
            verdict is _Verdict.OUTAGE or (verdict is _Verdict.LIMITED and minute.traffic is not None)
        ):
            self._running = _RunningSpell.started(verdict.value, minute)
            self._store.save_spell(self._running.spell)

    def _end_spell(self) -> None:
        self._store.save_spell(replace(self._running.spell, running=False))
        self._running = None

    def _publish_spells(self) -> None:
        newest_first = self._store.spells()[::-1]
        week_ago = self._last_reading - WEEK
        self._publisher.spells(
            newest_first[:RECENT_SPELLS], sum(week_ago <= spell.start <= self._last_reading for spell in newest_first)
        )


# --- Rows and minutes ----------------------------------------------------------------


@dataclass
class _OpenRow:
    start: datetime
    pings: dict[str, list[float | None]] = field(default_factory=lambda: {target: [] for target in TARGETS})

    def add(self, pings: dict[str, list[float | None]]) -> None:
        for target, answers in pings.items():
            self.pings[target] += answers


@dataclass(frozen=True)
class _RowEnd:
    at: datetime | None
    ports: dict[str, Counters] | None  # the counters then, None when they weren't read


def _row_holding(at: datetime) -> datetime:
    """The start of the row that holds the moment just before `at`."""
    before = at - timedelta(microseconds=1)
    return before.replace(second=before.second - before.second % ROW.seconds, microsecond=0)


def _minute_start(at: datetime) -> datetime:
    return at.replace(second=0, microsecond=0)


def _minute_of(row: DetailRow) -> datetime:
    return _minute_start(row.start)


def _summed(answers: list[float | None]) -> Pings:
    times = [ms for ms in answers if ms is not None]
    return Pings(len(answers), len(answers) - len(times), sum(times) / len(times) if times else None)


def _added(parts: Sequence[Pings]) -> Pings:
    """The pings of several periods as one's."""
    answered = [(part.sent - part.lost, part.ms) for part in parts if part.ms is not None]
    replies = sum(count for count, _ in answered)
    ms = sum(count * ms for count, ms in answered) / replies if replies else None
    return Pings(sum(part.sent for part in parts), sum(part.lost for part in parts), ms)


def _traffic(before: dict[str, Counters] | None, after: dict[str, Counters] | None) -> Traffic | None:
    """What went between two looks at the counters, None when it isn't known."""
    if before is None or after is None:
        return None
    line, pc = (
        [new - old for old, new in zip(astuple(before[port]), astuple(after[port]), strict=True)] for port in (LINE, PC)
    )
    if min(*line, *pc) < 0:
        return None
    line_in, line_out, line_errors = line
    pc_in, pc_out, pc_errors = pc
    # The line's port receives what comes to the house, the PC's port what the PC sends.
    return Traffic(
        line_down=line_in, line_up=line_out, line_errors=line_errors, pc_down=pc_out, pc_up=pc_in, pc_errors=pc_errors
    )


def _minute(rows: Sequence[DetailRow]) -> Minute:
    pings = {target: _added([row.pings[target] for row in rows]) for target in TARGETS}
    traffics = [row.traffic for row in rows if row.traffic is not None]
    if len(traffics) < ROWS_PER_MINUTE:
        return Minute(_minute_of(rows[0]), pings, None, None, None)
    return Minute(
        _minute_of(rows[0]),
        pings,
        Traffic(*(sum(figures) for figures in zip(*map(astuple, traffics), strict=True))),
        down_max=mbps(max(traffic.line_down for traffic in traffics), ROW),
        up_max=mbps(max(traffic.line_up for traffic in traffics), ROW),
    )


# --- The rule ------------------------------------------------------------------------


class _Verdict(Enum):
    """What a minute is. The bad ones are the kinds of spell."""

    OUTAGE = OUTAGE
    LIMITED = LIMITED
    CLEAN = "clean"
    NONE = "none"  # it isn't judged, or is no minute at all


def _judge(minute: Minute, settings: WatchSettings) -> _Verdict:
    """By the loss alone: that a first limited minute's traffic must be known is for whoever
    starts a spell."""
    if any(2 * pings.sent < settings.pings_per_minute for pings in minute.pings.values()):
        return _Verdict.NONE
    gateway_answers = loss_percent(minute.pings[GATEWAY]) < settings.loss_percent
    internet = [minute.pings[target] for target in INTERNET]
    if gateway_answers and all(pings.lost == pings.sent for pings in internet):
        return _Verdict.OUTAGE
    full = minute.traffic is not None and max(minute.down_max, minute.up_max) > settings.full_line_mbps
    if full or any(loss_percent(pings) < settings.loss_percent for pings in internet):
        return _Verdict.CLEAN
    return _Verdict.LIMITED if gateway_answers else _Verdict.NONE


# --- A running spell --------------------------------------------------------------------


class _RunningSpell:
    """`spell` is the spell up to its last bad minute, as the store has it."""

    def __init__(self, spell: Spell) -> None:
        self.spell = spell
        self.judged_until = spell.end
        self.clean: list[Minute] = []  # those since the last bad one: the spell's too once another follows
        self._sums = _Sums()  # over the judged minutes in `spell`

    @classmethod
    def started(cls, kind: str, minute: Minute) -> _RunningSpell:
        running = cls(Spell(kind, minute.start, minute.start, True, 0, 0, *[None] * 6))
        running.add_bad(minute)
        return running

    @classmethod
    def taken_up(cls, spell: Spell, minutes: Sequence[Minute]) -> _RunningSpell:
        """One from the store, with its judged minutes up to its end."""
        running = cls(spell)
        for minute in minutes:
            running._sums.add(minute)
        return running

    def add_clean(self, minute: Minute) -> None:
        self.clean.append(minute)
        self.judged_until = minute.start + MINUTE

    def add_bad(self, minute: Minute) -> None:
        for one in (*self.clean, minute):
            self._sums.add(one)
        self.clean = []
        self.judged_until = minute.start + MINUTE
        self.spell = self._sums.spell(self.spell.kind, self.spell.start, end=minute.start + MINUTE)


class _Sums:
    """A running spell's judged minutes added up, so a long spell's needn't be kept."""

    def __init__(self) -> None:
        self._worst_loss = 0.0
        self._internet = Pings(0, 0, None)
        self._with_traffic = 0  # minutes
        self._traffic = Traffic(0, 0, 0, 0, 0, 0)
        self._down_max = self._up_max = 0.0

    def add(self, minute: Minute) -> None:
        internet = [minute.pings[target] for target in INTERNET]
        self._worst_loss = max(self._worst_loss, mean_loss(*internet))
        self._internet = _added([self._internet, *internet])
        if minute.traffic is not None:
            self._with_traffic += 1
            self._traffic = Traffic(*map(sum, zip(astuple(self._traffic), astuple(minute.traffic), strict=True)))
            self._down_max = max(self._down_max, minute.down_max)
            self._up_max = max(self._up_max, minute.up_max)

    def spell(self, kind: str, start: datetime, end: datetime) -> Spell:
        """The running spell they make."""
        spell = Spell(kind, start, end, True, self._worst_loss, loss_percent(self._internet), *[None] * 6)
        if not self._with_traffic:
            return spell
        length, traffic = self._with_traffic * MINUTE, self._traffic
        return replace(
            spell,
            down_max=self._down_max,
            down_mean=mbps(traffic.line_down, length),
            up_max=self._up_max,
            up_mean=mbps(traffic.line_up, length),
            pc_share=100 * traffic.pc_down / traffic.line_down if traffic.line_down else None,
            errors=traffic.line_errors + traffic.pc_errors,
        )
