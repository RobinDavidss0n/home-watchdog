"""A real log of another evening, with its traffic, put through the Watch: a line held at about
51 Mbit/s, a router that restarted and then was cut from the line, and ten minutes later a line
that ran free for a few minutes.

fixtures/evening-loss.csv is as loss-log.csv (see test_replay.py): 50 pings per line and target, all
put in the minute the line's time is in. fixtures/evening-traffic.csv has the two ports' byte
counters, read every 5 seconds or a little more, less what they stood at on its first line; the router's
restart set them to zero. A line without figures is a read the router didn't answer. The reading at each
whole 5 seconds gets the newest line by then, so now and then a row covers a second more or less
than its 10. The log has no error counters, so they stand at 0.

Worked out by hand from the rule, as in test_replay.py. Loss per minute as the first
target's / the second's, and, where it matters, the highest rate over 10 seconds, in Mbit/s. The
gateway lost nothing but where it says so.

    20:36  18 / 26   bad, but the first readings came during it: the traffic isn't known, nothing starts
    20:37  23 / 17   LIMITED starts
    20:38  18 / 16   bad
    20:39  17 / 19   bad
    20:40  19 / 18   bad
    20:41  14 / 15   bad
    20:42   5 /  3   clean 1
    20:43  17 / 19   bad
    20:44  15 / 14   bad
    20:45  16 / 12   bad
    20:46  31 / 36   bad
    20:47 100 / 100  the router restarts. The gateway lost 100 %: no minute at all (one line of pings)
    20:48  50 / 53   the gateway lost 42 %, and the traffic isn't known: no minute at all
    20:49  30 / 32   at 1011 down: a full line, clean 1. The first minute since the restart whose traffic is known
    20:50   9 /  9   clean 2. One read wasn't answered: the traffic isn't known
    20:51  21 / 24   bad
    20:52  29 / 17   bad, at 625 up
    20:53   0 /  0   clean 1, at 779 up
    20:54   0 /  0   clean 2
    20:55   2 /  2   clean 3
    20:56   3 /  3   clean 4
    20:57  19 / 18   bad: one clean minute short of the end
    20:58 to 21:09 100 / 100   OUTAGE starts and the limited spell ends, at 20:58. The gateway answers all
    21:10   4 /  4   the outage ends, at 21:10
    21:11  15 / 17   LIMITED starts, at 668 down
    21:12 to 21:26   bad, at 51 to 57 down: 18 / 14, 13 / 21, 22 / 15, 16 / 16, 19 / 16, 15 / 17, 18 / 14, 23 / 14,
                     20 / 19, 18 / 27, 20 / 21, 12 / 14, 21 / 16, 15 / 17, 16 / 15
    21:27  39 / 42   at 1085 down: clean 1
    21:28  51 / 37   at 992 down: clean 2
    21:29  36 / 29   at 997 down: clean 3
    21:30  29 / 24   at 988 down: clean 4
    21:31  17 / 12   bad, at 52 down: one clean minute short of the end
    21:32 to 21:37   bad, at 51 to 56 down: 24 / 22, 20 / 25, 13 / 17, 18 / 24, 15 / 16, 16 / 14
    21:38   7 /  1   clean 1
    21:39 to 21:42   0 / 0   clean 2 to 5: ended, at 21:38

The full line changes no spell this evening, only which minutes are bad, so the test looks at those too.

The spells' figures, over all their minutes, the clean ones between bad ones included, but not those that were
no minute at all:

    20:37 to 20:58, 21 minutes, 19 of them counted: 20:47 and 20:48, the router's restart, are not. The highest
        loss is 20:46's, 33.5. 38 lines of pings lost 562 % together, a line being the mean of its two
        targets. The traffic is known in 18 minutes (not in 20:50): 8 104 469 826 bytes down, 3 887 898 506 up,
        8 002 189 497 to the PC. Highest over 10 seconds: 1 263 780 801 bytes down from 20:49:00, 974 199 861 up
        from 20:53:20.
    20:58 to 21:10, 12 minutes: 961 262 bytes down, the last of them before 20:58:10, and 87 675 up, none to
        the PC.
    21:11 to 21:38, 27 minutes. The highest loss is 21:28's, 44. 54 lines lost 1094 % together. All the
        traffic is known: 34 130 188 726 bytes down, 1 716 780 398 up, 33 699 074 866 to the PC. Highest:
        1 355 857 439 bytes down from 21:27:40, 54 387 809 up from then too.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from feed import told
from logs import lines_of, pings_before

from internet_watch.model import Counters, Reading
from internet_watch.watch import Watch, WatchSettings


def ports_of(line: dict[str, str]) -> dict[str, Counters] | None:
    """What a line of the traffic log says the router answered."""
    if not line["line_in"]:
        return None
    return {port: Counters(int(line[f"{port}_in"]), int(line[f"{port}_out"]), 0) for port in ("line", "pc")}


def mbps(count: int, seconds: int) -> object:
    return pytest.approx(count * 8 / 1_000_000 / seconds)


def minutes(*stretches: tuple[str, str]) -> list[str]:
    """Every minute of the stretches, their last ones included."""
    found = []
    for first, last in stretches:
        moment = datetime.strptime(first, "%H:%M")
        while f"{moment:%H:%M}" <= last:
            found.append(f"{moment:%H:%M}")
            moment += timedelta(minutes=1)
    return found


def test_the_spells_of_an_evening_with_its_traffic(store, publisher):
    settings = WatchSettings(loss_percent=10, full_line_mbps=900, pings_per_minute=100)  # two lines a minute
    watch = Watch(settings, store, publisher)
    losses, traffic = lines_of("evening-loss.csv"), lines_of("evening-traffic.csv")
    bad = []  # the minutes a spell was said to run to the end of
    moment = datetime(2000, 1, 1, 20, 36, 40, tzinfo=UTC)
    while moment < datetime(2000, 1, 1, 21, 43, tzinfo=UTC):
        moment += timedelta(seconds=5)
        while len(traffic) > 1 and traffic[1][0] <= moment:
            traffic.pop(0)
        watch.take(Reading(moment, pings_before(moment, losses), ports_of(traffic[0][1])))
        if any(spell.running and spell.end == moment for spell in publisher.latest[0]):
            bad.append(f"{moment - timedelta(minutes=1):%H:%M}")

    assert bad == minutes(
        ("20:37", "20:41"), ("20:43", "20:46"), ("20:51", "20:52"), ("20:57", "21:09"), ("21:11", "21:26"),
        ("21:31", "21:37"),
    )  # fmt: skip
    assert told(store.spells()) == [
        ("limited", "20:37", "20:58", False),
        ("outage", "20:58", "21:10", False),
        ("limited", "21:11", "21:38", False),
    ]
    first, outage, second = store.spells()
    assert (first.worst_loss, first.mean_loss) == (pytest.approx(33.5), pytest.approx(562 / 38))
    assert (first.down_max, first.up_max) == (mbps(1_263_780_801, 10), mbps(974_199_861, 10))
    assert (first.down_mean, first.up_mean) == (mbps(8_104_469_826, 18 * 60), mbps(3_887_898_506, 18 * 60))
    assert first.pc_share == pytest.approx(100 * 8_002_189_497 / 8_104_469_826)

    assert (outage.worst_loss, outage.mean_loss) == (pytest.approx(100), pytest.approx(100))
    assert (outage.down_max, outage.up_max) == (mbps(961_262, 10), mbps(87_675, 10))
    assert (outage.down_mean, outage.up_mean, outage.pc_share) == (mbps(961_262, 12 * 60), mbps(87_675, 12 * 60), 0)

    assert (second.worst_loss, second.mean_loss) == (pytest.approx(44), pytest.approx(1094 / 54))
    assert (second.down_max, second.up_max) == (mbps(1_355_857_439, 10), mbps(54_387_809, 10))
    assert (second.down_mean, second.up_mean) == (mbps(34_130_188_726, 27 * 60), mbps(1_716_780_398, 27 * 60))
    assert second.pc_share == pytest.approx(100 * 33_699_074_866 / 34_130_188_726)
    assert {spell.errors for spell in store.spells()} == {0}
