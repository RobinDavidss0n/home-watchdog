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

import sys
from collections.abc import Sequence

SPELL_CSV_COLUMNS = (
    "kind", "start", "end", "minutes", "worst_loss_percent", "mean_loss_percent",
    "down_max_mbps", "down_mean_mbps", "up_max_mbps", "up_mean_mbps", "pc_share_percent", "errors",
)  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    """`argv` without the program's name; None: the process's own."""
    return 0


if __name__ == "__main__":
    sys.exit(main())
