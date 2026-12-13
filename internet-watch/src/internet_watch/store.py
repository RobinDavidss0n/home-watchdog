"""What is kept on disk, under one folder:

    minutes.sqlite                  for good: the tables minutes and spells
    detail/internet-YYYY-MM-DD.csv  a row per 10 seconds, a file per UTC day
    detail/long-term.toml           the package's rule for archiving detail/, copied at each start

Times are text, UTC: 2027-03-14T12:00:00Z. Reply times (_ms) are in ms, to a thousandth. What
isn't known is NULL, or empty in a file.

A detail file starts with the header in DETAIL_COLUMNS. Its modification time is set to its
newest row's time, since the archive sorts the files by that and a day's last row is
written the day after. A half-written last line (the machine stopped) is cut off before the
next row is added.

Table minutes: MINUTE_COLUMNS, time being the minute's start and the primary key. Table
spells: SPELL_COLUMNS, start being the primary key.

**Trouble with the disk never reaches the caller.** A row, minute or spell that can't be
written is kept in memory, and written in order when the next one is. Of what waits only the
newest 8640 rows and 1440 minutes, a day's, are kept, the one being added among them; and every
spell, as last saved. It is logged once when it starts and once when it is over. The folder not being there or
the disk being full at the start is no different. Spells found in a database that could only be opened
later join the list, one still running as ended: nobody took it up.

**A broken database** (not SQLite, or damaged) is put aside at the start, and when it is opened
again after trouble, as minutes-broken-20270314T120000Z.sqlite, the time being `now`, and a new
one is started; a -wal, -shm or -journal left beside it must not reach the new one. It is logged
as an error. A new one started while the service runs, the old one being broken or gone, gets
every spell, but not the minutes of before. So once the service has restarted too, the figures
of a spell that was running then are added up from the minutes stored since.

**A `detail/` that is gone** is made again at the next try, with the archive's rule in it.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import sqlite3
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import astuple, replace
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

from .model import TARGETS, DetailRow, Minute, Pings, Spell, Traffic
from .trouble import Trouble

log = logging.getLogger(__name__)

DATABASE = "minutes.sqlite"
ARCHIVE_RULE = "long-term.toml"
ROWS_KEPT_WAITING = 8640
MINUTES_KEPT_WAITING = 1440
LOCK_WAIT_SECONDS = 1  # for a reader to finish; what can't be written then waits for the next minute

DETAIL_COLUMNS = (
    "time",
    "gateway_sent", "gateway_lost", "gateway_ms",
    "internet_1_sent", "internet_1_lost", "internet_1_ms",
    "internet_2_sent", "internet_2_lost", "internet_2_ms",
    "line_down_bytes", "line_up_bytes", "line_errors",
    "pc_down_bytes", "pc_up_bytes", "pc_errors",
)  # fmt: skip

MINUTE_COLUMNS = (*DETAIL_COLUMNS, "down_max_mbps", "up_max_mbps")

# end is the last bad minute's also while the spell runs; running is 1 or 0.
SPELL_COLUMNS = (
    "kind", "start", "end", "running", "worst_loss_percent", "mean_loss_percent",
    "down_max_mbps", "down_mean_mbps", "up_max_mbps", "up_mean_mbps", "pc_share_percent", "errors",
)  # fmt: skip


class StoreError(Exception):
    """The store can't be read; the text says why, for the user."""


def utc_now() -> datetime:
    return datetime.now(UTC)


class Store:
    def __init__(self, folder: Path, now: Callable[[], datetime] = utc_now) -> None:
        """Opens the store, making what is missing."""
        self._day_files = _DayFiles(folder / "detail")
        self._database = _Database(folder / DATABASE, now)

    def add_row(self, row: DetailRow) -> None:
        """Adds a row to its day's file."""
        self._day_files.add(row)

    def add_minute(self, minute: Minute) -> None:
        """Adds a minute to the database."""
        self._database.add_minute(minute)

    def save_spell(self, spell: Spell) -> None:
        """Adds the spell, or replaces the one with the same start."""
        self._database.save_spell(spell)

    def spells(self) -> list[Spell]:
        """Every spell, oldest first."""
        return self._database.spells()

    def running_spell(self) -> tuple[Spell, list[Minute]] | None:
        """The spell that was running when the service stopped, with every stored minute
        from its start on, oldest first: which of them were clean follows from the rule."""
        running = next((spell for spell in reversed(self.spells()) if spell.running), None)
        return None if running is None else (running, self._database.minutes_since(running.start))

    def close(self) -> None:
        """Closes the database."""
        self._database.close()


def read_spells(folder: Path, since: datetime | None = None) -> list[Spell]:
    """The spells that started at `since` or later, oldest first, for another process while
    the service may be writing. Only reads: it makes, moves and changes nothing. Raises StoreError
    when there is no database, or it can't be read."""
    path = folder.absolute() / DATABASE
    if not path.exists():
        raise StoreError(f"there is no {path}")
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            spells = _stored_spells(db)
    except sqlite3.Error as err:
        raise StoreError(f"{path} can't be read: {err}") from err
    return [spell for spell in spells if since is None or spell.start >= since]


@contextmanager
def _trouble_stays_here(trouble: Trouble, reason: str) -> Iterator[None]:
    """What the disk or the database refuses is logged and goes no further."""
    try:
        yield
    except (OSError, sqlite3.Error) as err:
        trouble.met(reason, err)
    else:
        trouble.gone()


# --- The day files ----------------------------------------------------------------------


class _DayFiles:
    """`detail/`. A row goes into its file as that stands on the disk, opened anew each time:
    nothing is remembered about it that a stop or a failed write could have made untrue."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._ready = False  # the folder is there, with the archive's rule in it
        self._waiting: deque[DetailRow] = deque(maxlen=ROWS_KEPT_WAITING)
        self._trouble = Trouble(log, over=f"the files in {folder} are written again")
        self._write()

    def add(self, row: DetailRow) -> None:
        self._waiting.append(row)
        self._write()

    def _write(self) -> None:
        with _trouble_stays_here(self._trouble, f"can't write the files in {self._folder}"):
            ready, self._ready = self._ready, False  # after any trouble: the folder may be what is gone
            if not ready:
                self._make_ready()
            while self._waiting:
                row = self._waiting[0]
                path = self._folder / f"internet-{row.start:%Y-%m-%d}.csv"
                _add_line(path, _line((_text(row.start), *_figures(row))))
                # Written: whatever fails from here on, it isn't to be written again.
                self._waiting.popleft()
                os.utime(path, (row.start.timestamp(), row.start.timestamp()))
            self._ready = True

    def _make_ready(self) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        # Put in place whole, since the archive tool may read it at any moment.
        new = self._folder / f"{ARCHIVE_RULE}.new"
        new.write_bytes((files(__package__) / ARCHIVE_RULE).read_bytes())
        new.replace(self._folder / ARCHIVE_RULE)


def _add_line(path: Path, line: str) -> None:
    """Adds it after the file's last whole line, or after the header when there is none."""
    with path.open("ab+") as file:
        length = file.seek(0, os.SEEK_END)
        file.seek(max(0, length - 1))
        if file.read(1) != b"\n":
            file.seek(0)
            length = file.read().rfind(b"\n") + 1
            file.truncate(length)
        file.write((line if length else _line(DETAIL_COLUMNS) + line).encode())


def _line(cells: Sequence[object]) -> str:
    """A CSV line, with None as an empty cell."""
    text = io.StringIO()
    csv.writer(text, lineterminator="\n").writerow(cells)
    return text.getvalue()


# --- The database -----------------------------------------------------------------------


class _Database:
    """`minutes.sqlite`. All spells are in memory as well: the list is asked for every minute,
    and has to be right also while the disk is in trouble."""

    def __init__(self, path: Path, now: Callable[[], datetime]) -> None:
        self._path = path
        self._now = now
        self._db: sqlite3.Connection | None = None  # None: to be opened at the next write
        self._spells: dict[datetime, Spell] = {}  # by their start
        self._unsaved: set[datetime] = set()  # the spells that wait, by their start
        self._waiting: deque[Minute] = deque(maxlen=MINUTES_KEPT_WAITING)
        self._trouble = Trouble(log, over=f"{path} is written again")
        with self._reaching_it():
            self._db = self._opened()
            self._spells = {spell.start: spell for spell in _stored_spells(self._db)}

    def add_minute(self, minute: Minute) -> None:
        self._waiting.append(minute)
        self._write()

    def save_spell(self, spell: Spell) -> None:
        self._spells[spell.start] = spell
        self._unsaved.add(spell.start)
        self._write()

    def spells(self) -> list[Spell]:
        return [self._spells[start] for start in sorted(self._spells)]

    def minutes_since(self, start: datetime) -> list[Minute]:
        stored = []
        if self._db is not None:
            with self._reaching_it():
                rows = self._db.execute("select * from minutes where time >= ? order by time", (_text(start),))
                stored = [_minute_from(row) for row in rows]
        return stored + [minute for minute in self._waiting if minute.start >= start]

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    @contextmanager
    def _reaching_it(self) -> Iterator[None]:
        """The connection is given up after any trouble: some of it (the file replaced, the disk
        gone and back) lasts as long as the connection does."""
        with _trouble_stays_here(self._trouble, f"can't write {self._path}"):
            try:
                yield
            except OSError, sqlite3.Error:
                self.close()
                raise

    def _write(self) -> None:
        """Writes all that waits, or none of it."""
        with self._reaching_it():
            if self._db is None:
                self._db = self._opened()
                self._compare_spells()
            with self._db:
                self._db.executemany(_insert("minutes", MINUTE_COLUMNS), map(_minute_row, self._waiting))
                self._db.executemany(
                    _insert("spells", SPELL_COLUMNS), (_spell_row(self._spells[start]) for start in self._unsaved)
                )
            self._waiting.clear()
            self._unsaved.clear()

    def _compare_spells(self) -> None:
        """Makes the spells in memory and those in a database opened while the service runs the
        same: a new one, the old one being lost, has none of them, and one that couldn't be opened
        at the start has some nobody knew of. One of those that was running was taken up by no one,
        so none but this would ever end it."""
        stored = {spell.start: spell for spell in _stored_spells(self._db)}
        for start in stored.keys() - self._spells.keys():
            self._spells[start] = replace(stored[start], running=False)
        self._unsaved = {start for start, spell in self._spells.items() if stored.get(start) != spell}

    def _opened(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        broken = self._whats_broken()
        if broken is not None:
            self._put_aside(broken)
        db = sqlite3.connect(self._path, timeout=LOCK_WAIT_SECONDS)
        try:
            for table, columns, key in (("minutes", MINUTE_COLUMNS, "time"), ("spells", SPELL_COLUMNS, "start")):
                described = ", ".join(f'"{column}" {_type(column)}' for column in columns)
                db.execute(f"create table if not exists {table} ({described}, primary key ({key})) without rowid")
        except sqlite3.Error:
            db.close()
            raise
        return db

    def _whats_broken(self) -> str | None:
        try:
            with closing(sqlite3.connect(self._path, timeout=LOCK_WAIT_SECONDS)) as db:
                (found,) = db.execute("pragma quick_check(1)").fetchone()
        except sqlite3.DatabaseError as err:
            # The low byte is the kind of error. Others (a full disk, a lock) may pass.
            if err.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
                return str(err)
            raise
        return None if found == "ok" else found

    def _put_aside(self, why: str) -> None:
        aside = self._path.with_name(f"{self._path.stem}-broken-{self._now():%Y%m%dT%H%M%SZ}.sqlite")
        # The database itself last: stopped halfway, the next start finds it broken still, and
        # nothing of it is left for the new one to take for its own.
        for ending in ("-wal", "-shm", "-journal", ""):
            file = Path(f"{self._path}{ending}")
            if file.exists():
                file.rename(f"{aside}{ending}")
        log.error("%s is broken (%s): it was put aside as %s, and a new one started", self._path, why, aside.name)


def _type(column: str) -> str:
    if column in ("time", "kind", "start", "end"):
        return "text"
    return "real" if column.endswith(("_ms", "_mbps", "_percent")) else "integer"


def _insert(table: str, columns: Sequence[str]) -> str:
    # A start can come twice: the same minute again after the clock was set back.
    return f"insert or replace into {table} values ({', '.join('?' * len(columns))})"


def _stored_spells(db: sqlite3.Connection) -> list[Spell]:
    """Oldest first."""
    return [
        Spell(kind, _moment(start), _moment(end), bool(running), *figures)
        for kind, start, end, running, *figures in db.execute("select * from spells order by start")
    ]


def _spell_row(spell: Spell) -> tuple:
    kind, start, end, *rest = astuple(spell)
    return (kind, _text(start), _text(end), *rest)


def _minute_row(minute: Minute) -> tuple:
    return (_text(minute.start), *_figures(minute), minute.down_max, minute.up_max)


def _minute_from(row: tuple) -> Minute:
    time, *figures, down_max, up_max = row
    pings = {target: Pings(*figures[3 * n : 3 * n + 3]) for n, target in enumerate(TARGETS)}
    traffic = figures[3 * len(TARGETS) :]
    return Minute(_moment(time), pings, None if None in traffic else Traffic(*traffic), down_max, up_max)


# --- As both write them --------------------------------------------------------------------


def _figures(period: DetailRow | Minute) -> list[float | int | None]:
    """In the order of DETAIL_COLUMNS, after the time."""
    cells = []
    for target in TARGETS:
        pings = period.pings[target]
        cells += [pings.sent, pings.lost, None if pings.ms is None else round(pings.ms, 3)]
    return cells + ([None] * 6 if period.traffic is None else list(astuple(period.traffic)))


def _text(moment: datetime) -> str:
    return f"{moment:%Y-%m-%dT%H:%M:%SZ}"


def _moment(text: str) -> datetime:
    return datetime.fromisoformat(text)
