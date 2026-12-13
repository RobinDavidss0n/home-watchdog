"""The 10-second rows and the minutes."""

from __future__ import annotations

from datetime import timedelta

import pytest
from feed import NOON, SETTINGS, Feed, at, only, stored_minute, stored_minutes

from internet_watch.model import Counters, DetailRow, Pings, Reading, Traffic
from internet_watch.watch import Watch

MB = 1_000_000


@pytest.fixture
def feed(store, publisher) -> Feed:
    return Feed(Watch(SETTINGS, store, publisher))


def rows_from(publisher, start) -> list[DetailRow]:
    return [row for row, _ in publisher.rows if row.start >= start]


def test_a_row_sums_its_two_readings(feed, publisher):
    feed.line_errors += 1
    feed.pc_errors += 2
    feed.reading({"gateway": [0.4, 0.6], "internet_1": [6.0, None, 9.0], "internet_2": [None, None]},
                 down=40, up=8, pc_down=32, pc_up=1.6)  # fmt: skip
    feed.reading({"gateway": [0.5], "internet_1": [3.0], "internet_2": [None]}, down=80, up=8, pc_down=64, pc_up=1.6)

    # 40 Mbit/s is 25 MB in 5 seconds. The counters start at 3 and 2 errors.
    assert [entry for entry in publisher.rows if entry[0].start >= NOON] == [(
        DetailRow(
            NOON,
            {
                "gateway": Pings(3, 0, pytest.approx(0.5)),
                "internet_1": Pings(4, 1, pytest.approx(6.0)),
                "internet_2": Pings(3, 3, None),
            },
            Traffic(line_down=75 * MB, line_up=10 * MB, line_errors=1, pc_down=60 * MB, pc_up=2 * MB, pc_errors=2),
        ),
        3 + 2 + 1 + 2,
    )]  # fmt: skip


def test_a_row_closes_with_the_reading_at_its_end_and_not_before(feed, publisher):
    feed.reading()
    assert rows_from(publisher, NOON) == []
    feed.reading()
    assert [row.start for row in rows_from(publisher, NOON)] == [NOON]
    feed.reading()
    assert [row.start for row in rows_from(publisher, NOON)] == [NOON]


def test_a_row_closes_with_a_later_reading_when_the_one_at_its_end_is_missing(feed, publisher):
    feed.reading({"internet_1": [6.0]})  # 12:00:05
    feed.pause(timedelta(seconds=5))
    feed.reading({"internet_1": [7.0, 7.0]})  # 12:00:15
    feed.reading({"internet_1": [8.0]})  # 12:00:20
    rows = rows_from(publisher, NOON)
    assert len(rows) == 2
    first, second = rows
    assert (first.start, first.pings["internet_1"], first.traffic) == (NOON, Pings(1, 0, 6.0), None)
    # Its own end was read, but not the end of the row before.
    assert (second.start, second.pings["internet_1"], second.traffic) == (at("12:00:10"), Pings(3, 0, 22 / 3), None)


def test_a_target_without_pings_has_sent_none(feed, publisher):
    feed.reading({"internet_1": [6.0]})
    feed.reading({"gateway": []})
    row = only(rows_from(publisher, NOON))
    assert row.pings == {"gateway": Pings(0, 0, None), "internet_1": Pings(1, 0, 6.0), "internet_2": Pings(0, 0, None)}


def test_rows_are_kept_in_the_days_file(feed, tmp_path):
    feed.reading({"internet_1": [6.0]}, down=40)
    feed.reading({"internet_1": [None]}, down=40)
    file = tmp_path / "data/detail/internet-2027-03-14.csv"
    assert file.exists()
    lines = file.read_text().splitlines()
    assert lines[-1].split(",")[:7] == ["2027-03-14T12:00:00Z", "0", "0", "", "2", "1", "6.0"]
    assert lines[-1].split(",")[10] == str(50 * MB)


# --- When the traffic is known ------------------------------------------------------


def known(publisher, start=NOON) -> list[bool]:
    return [row.traffic is not None for row in rows_from(publisher, start)]


def test_the_first_row_after_a_start_has_no_traffic(store, publisher):
    feed = Feed(Watch(SETTINGS, store, publisher), quiet_first=False)
    for _ in range(4):
        feed.reading()
    assert known(publisher) == [False, True]
    assert [errors for _, errors in publisher.rows] == [None, 5]


def test_a_silent_router_leaves_the_rows_it_touches_without_traffic_and_keeps_their_pings(feed, publisher):
    feed.minute(lost=(12, 12), silent={20})
    assert known(publisher) == [True, False, False, True, True, True]
    assert [row.pings["internet_1"].sent for row in rows_from(publisher, NOON)] == [20] * 6
    assert [errors for row, errors in publisher.rows if row.start >= NOON] == [5, None, None, 5, 5, 5]


def test_a_counter_that_went_back_gives_no_traffic_for_that_row_only(feed, publisher, tmp_path):
    feed.reading()
    feed.reading()
    feed.line_in = feed.line_out = feed.pc_in = feed.pc_out = 1000  # the router restarted
    feed.line_errors = feed.pc_errors = 0
    for _ in range(10):
        feed.reading(down=40)
    assert known(publisher) == [True, False, True, True, True, True]
    assert rows_from(publisher, NOON)[2].traffic.line_down == 50 * MB
    minute = stored_minute(tmp_path / "data", "12:00")
    assert (minute["line_down_bytes"], minute["down_max_mbps"], minute["internet_1_sent"]) == (None, None, 120)


@pytest.mark.parametrize("counter", ["line_in", "line_out", "line_errors", "pc_in", "pc_out", "pc_errors"])
def test_any_one_counter_going_back_is_enough(counter, feed, publisher):
    feed.line_errors = feed.pc_errors = 9
    feed.reading()
    feed.reading()
    setattr(feed, counter, 0)
    feed.reading(down=0, up=0, pc_down=0, pc_up=0)
    feed.reading(down=0, up=0, pc_down=0, pc_up=0)
    assert known(publisher) == [True, False]


def test_a_64_bit_counter_that_wraps_gives_no_traffic_for_that_row_only(feed, publisher):
    feed.line_in = 2**64 - 1000
    feed.reading(down=0)
    feed.reading(down=0)
    feed.line_in = 50 * MB - 1000
    for _ in range(4):
        feed.reading(down=40)
    assert known(publisher)[1:] == [False, True]


@pytest.mark.parametrize(
    "gap", [timedelta(seconds=30), timedelta(hours=1), timedelta(hours=30)], ids=["30 s", "an hour", "30 hours"]
)
def test_a_gap_between_readings_never_gives_traffic_and_makes_no_rows(gap, store, publisher):
    watch = Watch(SETTINGS, store, publisher)
    counters = {"line": Counters(0, 0, 0), "pc": Counters(0, 0, 0)}
    later = {"line": Counters(500 * MB, 0, 0), "pc": Counters(0, 0, 0)}
    watch.take(Reading(NOON, {}, counters))
    watch.take(Reading(NOON + timedelta(seconds=10), {}, counters))
    watch.take(Reading(NOON + timedelta(seconds=10) + gap, {}, later))
    watch.take(Reading(NOON + timedelta(seconds=20) + gap, {}, later))
    rows = rows_from(publisher, NOON)
    assert [(row.start - NOON, row.traffic is not None) for row in rows] == [
        (timedelta(0), True),
        (gap, False),
        (gap + timedelta(seconds=10), True),
    ]


def test_a_reading_that_isnt_later_than_the_last_is_dropped(feed, publisher, caplog):
    feed.reading({"internet_1": [6.0]})
    feed.watch.take(Reading(feed.at, {"internet_1": [None] * 10}, feed.ports()))
    feed.watch.take(Reading(feed.at - timedelta(minutes=30), {"internet_1": [None] * 10}, feed.ports()))
    feed.reading({"internet_1": [8.0]})
    row = only(rows_from(publisher, NOON))
    assert (row.pings["internet_1"], row.traffic is not None) == (Pings(2, 0, 7.0), True)
    assert len([record for record in caplog.records if record.levelname == "WARNING"]) == 2


# --- Minutes --------------------------------------------------------------------------


def test_a_minute_is_its_rows_summed_with_the_highest_rate_each_way(feed, tmp_path):
    feed.line_errors += 4
    feed.pc_errors += 1
    for number in range(12):
        # Two thirds of the replies are in the first two rows: the mean is over replies, not rows.
        pings = [3.0] * 10 if number < 4 else [9.0] * 2 + [None] * 3 if number < 8 else [9.0] * 3
        feed.reading({"gateway": [0.5], "internet_1": pings, "internet_2": [None]},
                     down=80 if number in (4, 5) else 40, up=16 if number == 11 else 8, pc_down=8, pc_up=1.6)  # fmt: skip

    assert stored_minute(tmp_path / "data", "12:00") == {
        "time": "2027-03-14T12:00:00Z",
        "gateway_sent": 12, "gateway_lost": 0, "gateway_ms": pytest.approx(0.5),
        "internet_1_sent": 72, "internet_1_lost": 12, "internet_1_ms": pytest.approx((40 * 3 + 20 * 9) / 60),
        "internet_2_sent": 12, "internet_2_lost": 12, "internet_2_ms": None,
        "line_down_bytes": 350 * MB, "line_up_bytes": 65 * MB, "line_errors": 4,
        "pc_down_bytes": 60 * MB, "pc_up_bytes": 12 * MB, "pc_errors": 1,
        "down_max_mbps": pytest.approx(80), "up_max_mbps": pytest.approx(12),
    }  # fmt: skip


def test_a_minute_closes_with_the_reading_at_its_end(feed, tmp_path):
    for _ in range(11):
        feed.reading()
    assert list(stored_minutes(tmp_path / "data")) == ["11:59"]
    feed.reading()
    assert list(stored_minutes(tmp_path / "data")) == ["11:59", "12:00"]


def test_minutes_without_readings_are_not_stored_and_a_half_one_is(feed, tmp_path):
    for _ in range(6):
        feed.reading()
    feed.pause(timedelta(minutes=3))
    for _ in range(6):
        feed.reading()
    minutes = stored_minutes(tmp_path / "data")
    assert {time: row["internet_1_sent"] for time, row in minutes.items()} == {"11:59": 120, "12:00": 60, "12:03": 60}
    # Half the traffic isn't the minute's.
    assert [row["line_down_bytes"] for row in minutes.values()] == [None, None, None]
