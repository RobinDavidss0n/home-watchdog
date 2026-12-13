"""Readings as the service gives them, one every 5 seconds, and what came out of the Watch."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from internet_watch.model import LIMITED, Counters, DetailRow, Reading, Spell
from internet_watch.watch import Watch, WatchSettings

SETTINGS = WatchSettings(loss_percent=10, full_line_mbps=900, pings_per_minute=120)
NOON = datetime(2027, 3, 14, 12, 0, tzinfo=UTC)
FIVE_SECONDS = timedelta(seconds=5)


def at(clock: str) -> datetime:
    """The moment on the tests' day: at("12:05") or at("12:05:10")."""
    hours, minutes, *seconds = (int(part) for part in clock.split(":"))
    return NOON.replace(hour=hours, minute=minutes, second=seconds[0] if seconds else 0)


class Recorder:
    """A Publisher that remembers what it was given."""

    def __init__(self) -> None:
        self.rows: list[tuple[DetailRow, int | None]] = []
        self.lists: list[tuple[list[Spell], int]] = []

    def figures(self, row: DetailRow, port_errors: int | None) -> None:
        self.rows.append((row, port_errors))

    def spells(self, recent, last_week: int) -> None:
        self.lists.append((list(recent), last_week))

    @property
    def latest(self) -> tuple[list[Spell], int]:
        """The latest list of spells, and how many the last week."""
        assert self.lists, "no spells were published"
        return self.lists[-1]

    @property
    def limited(self) -> bool | None:
        """Whether a limited spell runs, by the latest list. None before the first one."""
        if not self.lists:
            return None
        return any(spell.kind == LIMITED and spell.running for spell in self.lists[-1][0])


class Feed:
    """Gives a Watch readings from `start` on, after a quiet minute before it (so the
    traffic is known from `start`) unless `quiet_first` is False. Rates are Mbit/s."""

    def __init__(self, watch: Watch, start: datetime = NOON, quiet_first: bool = True) -> None:
        self.watch = watch
        self.line_in, self.line_out, self.line_errors = 7_000_000_000_000, 900_000_000_000, 3
        self.pc_in, self.pc_out, self.pc_errors = 400_000_000_000, 5_000_000_000_000, 2
        self.at = start
        if quiet_first:
            self.at -= timedelta(minutes=1)
            self.minute()

    def ports(self) -> dict[str, Counters]:
        return {
            "line": Counters(self.line_in, self.line_out, self.line_errors),
            "pc": Counters(self.pc_in, self.pc_out, self.pc_errors),
        }

    def reading(self, pings=None, down=50.0, up=5.0, pc_down=40.0, pc_up=4.0, snmp=True) -> None:
        """The next 5 seconds."""
        self.at += FIVE_SECONDS
        self.line_in += five_seconds_of(down)
        self.line_out += five_seconds_of(up)
        self.pc_out += five_seconds_of(pc_down)
        self.pc_in += five_seconds_of(pc_up)
        if pings is None:
            pings = {target: [6.0] * 10 for target in ("gateway", "internet_1", "internet_2")}
        self.watch.take(Reading(self.at, pings, self.ports() if snmp else None))

    def minute(
        self, lost=(0, 0), gateway_lost=0, sent=120, down=50.0, up=5.0, pc_down=40.0, pc_up=4.0, snmp=True, silent=()
    ) -> None:
        """The next minute: `lost` pings to the two internet targets and `gateway_lost` to the
        gateway out of the `sent` ones (a number, or one per target, the gateway first). A rate is
        a number, or six of them, one per 10 seconds. `silent` are the seconds of readings the
        router didn't answer, of 5 to 60."""
        sent = (sent,) * 3 if isinstance(sent, int) else sent
        answers = {
            target: [None] * gone + [6.0] * (count - gone)
            for target, count, gone in zip(
                ("gateway", "internet_1", "internet_2"), sent, (gateway_lost, *lost), strict=True
            )
        }
        rates = [six(down), six(up), six(pc_down), six(pc_up)]
        for number in range(12):
            part = {t: a[len(a) * number // 12 : len(a) * (number + 1) // 12] for t, a in answers.items()}
            answered = snmp and 5 * (number + 1) not in silent
            self.reading(part, *(rate[number // 2] for rate in rates), snmp=answered)

    def minutes(self, count: int, **figures) -> None:
        for _ in range(count):
            self.minute(**figures)

    def pause(self, length: timedelta) -> None:
        """No readings for so long, while the counters stand still."""
        self.at += length


def six(rate):
    return rate if isinstance(rate, list) else [rate] * 6


def five_seconds_of(mbps: float) -> int:
    return round(mbps * 1_000_000 * 5 / 8)


def only(items):
    """The one thing in a list that should hold one."""
    assert len(items) == 1
    return items[0]


def told(spells: list[Spell]) -> list[tuple[str, str, str, bool]]:
    """Spells in short, with the times of day: ("limited", "12:00", "12:03", False)."""
    return [(s.kind, f"{s.start:%H:%M}", f"{s.end:%H:%M}", s.running) for s in spells]


def table(folder, sql: str) -> list[dict]:
    """The rows a query gives, from the file itself as anyone else would read it."""
    files = list(folder.glob("minutes.sqlite"))
    if not files:
        return []
    db = sqlite3.connect(f"file:{files[0]}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in db.execute(sql)]
    finally:
        db.close()


def stored_minutes(folder) -> dict[str, dict]:
    """The minutes table by time of day, such as "12:00"."""
    return {row["time"][11:16]: row for row in table(folder, "select * from minutes order by time")}


def stored_minute(folder, time: str) -> dict:
    minutes = stored_minutes(folder)
    assert time in minutes
    return minutes[time]
