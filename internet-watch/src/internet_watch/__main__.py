"""The command line.

    internet-watch run <config> [--log-level LEVEL]
    internet-watch spells <config> [--csv] [--since YYYY-MM-DD]

`run` is the service; SIGTERM and SIGINT stop it, with exit code 0.

`spells` prints the spells, oldest first, with times in the settings' time zone. --since
keeps those that started on that day there or later. The table has a header line and a line
per spell, cells parted by two spaces or more:

    Kind  Start  End  Minutes  Worst loss %  Mean loss %  Down max  Down mean  Up max  Up mean  PC share %  Errors

with times as 2027-10-31 02:30 CEST, End "ongoing" for a running one, "-" for what isn't
known, and Mbit/s and percent with one decimal. Without spells it prints "No spells.".
--csv prints the same as CSV: SPELL_CSV_COLUMNS, times as 2027-10-31T02:30:00+02:00, and
empty for a running one's end and for what isn't known; without spells only the header. Minutes are those that
really passed, also over a clock change.

Exit code 2 for settings that can't be used and for a wrong command line, 1 when the store
can't be read, each with a line on stderr that says why.
"""

from __future__ import annotations

import argparse
import csv
import logging
import signal
import sys
import threading
from collections.abc import Sequence
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from . import service
from .config import ConfigError, load, load_for_spells
from .figures import shown
from .model import Spell
from .store import StoreError, read_spells

SPELL_CSV_COLUMNS = (
    "kind", "start", "end", "minutes", "worst_loss_percent", "mean_loss_percent",
    "down_max_mbps", "down_mean_mbps", "up_max_mbps", "up_mean_mbps", "pc_share_percent", "errors",
)  # fmt: skip


SPELL_TABLE_HEADER = (
    "Kind", "Start", "End", "Minutes", "Worst loss %", "Mean loss %",
    "Down max", "Down mean", "Up max", "Up mean", "PC share %", "Errors",
)  # fmt: skip
TEXT_COLUMNS = 3  # the first ones, to the left in the table; figures are to the right


def main(argv: Sequence[str] | None = None) -> int:
    """`argv` without the program's name; None: the process's own."""
    args = _arguments(argv)
    try:
        return args.command(args)
    except ConfigError as err:
        return _failed(2, err)
    except StoreError as err:
        return _failed(1, err)


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="internet-watch", description="Measures an internet line, and keeps the spells when it is limited or down."
    )
    commands = parser.add_subparsers(required=True, metavar="run | spells")

    run = commands.add_parser("run", help="the service")
    run.set_defaults(command=_run)
    run.add_argument("config", type=Path, help="the settings, a TOML file")
    run.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))

    spells = commands.add_parser("spells", help="prints the spells, oldest first")
    spells.set_defaults(command=_spells)
    spells.add_argument("config", type=Path, help="the settings, a TOML file")
    spells.add_argument("--csv", action="store_true", help="as CSV instead of a table")
    spells.add_argument("--since", type=_day, metavar="YYYY-MM-DD", help="only those that started on this day or later")
    return parser.parse_args(argv)


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"{text!r} isn't a day like 2027-03-01") from err


def _failed(code: int, why: Exception) -> int:
    print(f"internet-watch: {why}", file=sys.stderr)
    return code


def _run(args: argparse.Namespace) -> int:
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    config = load(args.config)
    stop = threading.Event()

    def on_signal(*_) -> None:
        # In a thread: set takes the lock that a wait, which the signal may have cut into, holds at times.
        threading.Thread(target=stop.set).start()

    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, on_signal)
    service.run(config, stop)
    return 0


def _spells(args: argparse.Namespace) -> int:
    config = load_for_spells(args.config)
    since = args.since and datetime.combine(args.since, time(), config.time_zone)
    spells = read_spells(config.folder, since)
    if args.csv:
        out = csv.writer(sys.stdout, lineterminator="\n")
        out.writerow(SPELL_CSV_COLUMNS)
        out.writerows(_csv_cells(spell, config.time_zone) for spell in spells)
    elif spells:
        _print_table([SPELL_TABLE_HEADER, *(_table_cells(spell, config.time_zone) for spell in spells)])
    else:
        print("No spells.")
    return 0


def _csv_cells(spell: Spell, zone: ZoneInfo) -> list[object]:
    """None is an empty cell."""
    end = None if spell.running else spell.end.astimezone(zone).isoformat()
    return [spell.kind, spell.start.astimezone(zone).isoformat(), end, *shown(spell).values()]


def _table_cells(spell: Spell, zone: ZoneInfo) -> list[str]:
    start, end = (f"{moment.astimezone(zone):%Y-%m-%d %H:%M %Z}" for moment in (spell.start, spell.end))
    figures = ("-" if figure is None else str(figure) for figure in shown(spell).values())
    return [spell.kind, start, "ongoing" if spell.running else end, *figures]


def _print_table(lines: Sequence[Sequence[str]]) -> None:
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    for line in lines:
        cells = [
            cell.ljust(width) if number < TEXT_COLUMNS else cell.rjust(width)
            for number, (cell, width) in enumerate(zip(line, widths, strict=True))
        ]
        print("  ".join(cells))


if __name__ == "__main__":
    sys.exit(main())
