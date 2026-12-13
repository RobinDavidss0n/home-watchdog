"""A real log of an hour with a limited line and a cut one, put through the Watch.

fixtures/loss-log.csv has a line per 30 seconds or so (40 while nothing answered), each 50
pings to each target over the 25 seconds from its time. Here a line's pings all go to the minute its
time is in, at the first reading after it. The log has no traffic, so the line is
given 40 Mbit/s throughout.

Worked out by hand from the rule (a minute is limited when both targets lose at least 10 %,
an outage when both lose all; five clean minutes in a row end a spell). Loss per minute, as
the first target's / the second's, each the mean of the minute's lines; minutes not listed
lost under 3 % to both.

    22:58   3 /  7   clean
    22:59  14 / 10   LIMITED starts, the second target at exactly 10 %
    23:00   2 /  1   clean 1
    23:01  33 / 34   bad
    23:02  23 / 31   bad
    23:03  46 / 42   bad
    23:04  45 / 51   bad
    23:05  24 / 25   bad
    23:06  26 / 15   bad
    23:07  16 /  7   clean 1 (the second target under 10 %)
    23:08   0 /  0   clean 2
    23:09   6 /  8   clean 3
    23:10   3 /  3   clean 4
    23:11  50 / 50   bad: a line without loss, and the first one that lost everything (23:11:39)
    23:12 to 23:20 100 / 100   OUTAGE starts and the limited spell ends, at 23:12
    23:21   0 /  0   the outage ends, at 23:21
    23:22  11 / 13   LIMITED starts
    23:23   2 /  2   clean 1
    23:24, 25, 26    clean 2, 3, 4
    23:27   5 /  6   clean 5: ended, at 23:23
    23:32  24 / 25   LIMITED starts
    23:33  40 / 60   bad
    23:34  33 / 35   bad
    23:35   6 / 10   clean 1 (the first target under 10 %)
    23:36   0 /  0   clean 2
    23:37  26 / 21   bad
    23:38  43 / 42   bad
    23:39 to 23:43   clean 1 to 5: ended, at 23:39
    23:45   8 / 14   clean (the first target under 10 %): starts nothing
    23:46  11 /  9   clean (the second target under 10 %): starts nothing
    23:47  47 / 47   LIMITED starts
    23:48  22 / 32   bad
    23:49, 50, 51    clean 1, 2, 3
    23:52  28 / 25   bad
    23:53  42 / 41   bad
    23:54  25 / 23   bad
    23:55 to 23:59   clean 1 to 5: ended, at 23:55

A minute's own loss is the mean of its two figures, and every minute within a spell has 100
pings per target, so a limited spell's mean is the mean of its minutes':
    22:59 to 23:12   12, 1.5, 33.5, 27, 44, 48, 24.5, 20.5, 11.5, 0, 7, 3, 50 = 282.5 / 13
    23:22 to 23:23   12
    23:32 to 23:39   24.5, 50, 34, 8, 0, 23.5, 42.5 = 182.5 / 7
    23:47 to 23:55   47, 27, 0, 0, 0, 26.5, 41.5, 24 = 166 / 8
"""

from __future__ import annotations

import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from feed import Feed

from internet_watch.watch import Watch, WatchSettings

LOG = Path(__file__).parent / "fixtures" / "loss-log.csv"


def pings_of(line: dict) -> dict[str, list[float | None]]:
    """A line's 50 pings per target."""
    pings = {}
    for target in ("gateway", "internet_1", "internet_2"):
        lost = round(float(line[f"{target}_loss"]) / 2)  # a ping is 2 %
        pings[target] = [None] * lost + [6.0] * (50 - lost)
    return pings


def replay(feed: Feed) -> None:
    with LOG.open(newline="") as file:
        lines = [(datetime.fromisoformat(line["time"]).replace(tzinfo=UTC), line) for line in csv.DictReader(file)]
    while lines:
        pings = {}
        if lines[0][0] < feed.at + timedelta(seconds=5):
            pings = pings_of(lines.pop(0)[1])
        feed.reading(pings, down=40, pc_down=30)


def test_the_spells_of_a_real_evening(store, publisher):
    settings = WatchSettings(loss_percent=10, full_line_mbps=900, pings_per_minute=100)  # two lines a minute
    watch = Watch(settings, store, publisher)
    replay(Feed(watch, start=datetime(2000, 1, 1, 22, 54, tzinfo=UTC), quiet_first=False))

    assert [
        (s.kind, f"{s.start:%d %H:%M}", f"{s.end:%d %H:%M}", s.running, s.worst_loss, s.mean_loss)
        for s in store.spells()
    ] == [
        ("limited", "01 22:59", "01 23:12", False, pytest.approx(50), pytest.approx(282.5 / 13)),
        ("outage", "01 23:12", "01 23:21", False, pytest.approx(100), pytest.approx(100)),
        ("limited", "01 23:22", "01 23:23", False, pytest.approx(12), pytest.approx(12)),
        ("limited", "01 23:32", "01 23:39", False, pytest.approx(50), pytest.approx(182.5 / 7)),
        ("limited", "01 23:47", "01 23:55", False, pytest.approx(47), pytest.approx(166 / 8)),
    ]
    assert {(s.down_max, s.down_mean, s.pc_share) for s in store.spells()} == {(40.0, 40.0, 75.0)}
