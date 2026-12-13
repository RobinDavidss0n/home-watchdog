"""What is kept on disk, under one folder:

    minutes.sqlite                  for good: the tables minutes and spells
    detail/internet-YYYY-MM-DD.csv  a row per 10 seconds, a file per UTC day
    detail/long-term.toml           the package's rule for archiving detail/, copied at each start

Times are text, UTC: 2027-03-14T12:00:00Z. What isn't known is NULL, or empty in a file.

A detail file starts with the header in DETAIL_COLUMNS. Its modification time is set to its
newest row's time, since the archive sorts the files by that and a day's last row is
written the day after. A half-written last line (the machine stopped) is cut off before the
next row is added.

Table minutes: DETAIL_COLUMNS, with time as the minute's start and the primary key, then
down_max_mbps and up_max_mbps. Table spells: SPELL_COLUMNS, start being the primary key.

**Trouble with the disk never reaches the caller.** A row, minute or spell that can't be
written is kept in memory, and written in order when the next one is. Of what waits only the
newest 8640 rows and 1440 minutes, a day's, are kept, the one being added among them; and every
spell, as last saved. It is logged once when it starts and once when it is over. The folder not being there or
the disk being full at the start is no different.

**A broken database** (not SQLite, or damaged) is put aside at the start as
minutes-broken-20270314T120000Z.sqlite, the time being `now`, and a new one is started; a
-wal, -shm or -journal left beside it must not reach the new one. It is logged as an error.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .model import DetailRow, Minute, Spell

DETAIL_COLUMNS = (
    "time",
    "gateway_sent", "gateway_lost", "gateway_ms",
    "internet_1_sent", "internet_1_lost", "internet_1_ms",
    "internet_2_sent", "internet_2_lost", "internet_2_ms",
    "line_down_bytes", "line_up_bytes", "line_errors",
    "pc_down_bytes", "pc_up_bytes", "pc_errors",
)  # fmt: skip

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

    def add_row(self, row: DetailRow) -> None:
        """Adds a row to its day's file."""

    def add_minute(self, minute: Minute) -> None:
        """Adds a minute to the database."""

    def save_spell(self, spell: Spell) -> None:
        """Adds the spell, or replaces the one with the same start."""

    def spells(self) -> list[Spell]:
        """Every spell, oldest first."""
        return []

    def running_spell(self) -> tuple[Spell, list[Minute]] | None:
        """The spell that was running when the service stopped, with every stored minute
        from its start on, oldest first: which of them were clean follows from the rule."""
        return None

    def close(self) -> None:
        """Closes the database."""


def read_spells(folder: Path, since: datetime | None = None) -> list[Spell]:
    """The spells that started at `since` or later, oldest first, for another process while
    the service may be writing. Only reads: it makes, moves and changes nothing. Raises StoreError
    when there is no database, or it can't be read."""
    return []
