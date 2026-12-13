"""The service stopped and started again: a new Watch on a new Store in the same folder."""

from __future__ import annotations

from datetime import timedelta

import pytest
from feed import SETTINGS, Feed, Recorder, only, stored_minutes, told

from internet_watch.store import Store
from internet_watch.watch import Watch

BAD = {"lost": (42, 42)}
CLEAN = {"lost": (0, 0)}
DOWN = {"lost": (120, 120)}


class Service:
    """Runs on a folder; `restart` is a stop and a start, with nothing kept in memory."""

    def __init__(self, folder) -> None:
        self.folder = folder
        self.store = Store(folder)
        self.publisher = Recorder()
        self.feed = Feed(Watch(SETTINGS, self.store, self.publisher))

    def restart(self, away: timedelta) -> None:
        self.store.close()
        self.store = Store(self.folder)
        self.publisher = Recorder()
        self.feed.watch = Watch(SETTINGS, self.store, self.publisher)
        self.feed.pause(away)

    @property
    def spells(self):
        return told(self.store.spells())


@pytest.fixture
def service(tmp_path):
    running = Service(tmp_path / "data")
    yield running
    running.store.close()


def test_a_spell_goes_on_after_a_restart_and_ends_after_five_clean_minutes_in_all(service):
    service.feed.minutes(2, **BAD)
    service.feed.minutes(3, **CLEAN)
    service.restart(away=timedelta(minutes=1))
    service.feed.minute(**CLEAN)
    assert service.spells == [("limited", "12:00", "12:02", True)]
    assert service.publisher.limited is True
    service.feed.minute(**CLEAN)
    assert service.spells == [("limited", "12:00", "12:02", False)]


def test_a_running_spell_is_published_at_the_first_reading_after_a_restart(service):
    service.feed.minute(**BAD)
    service.restart(away=timedelta(minutes=1))
    assert service.publisher.lists == []
    service.feed.reading()
    recent, last_week = service.publisher.latest
    assert (told(recent), last_week) == ([("limited", "12:00", "12:01", True)], 1)


def test_loss_after_a_restart_carries_the_spell_on_with_its_figures(service):
    service.feed.minute(lost=(60, 60), down=100)  # 50 %
    service.restart(away=timedelta(minutes=1))
    service.feed.minute(lost=(12, 12), down=40)  # 10 %, traffic not known yet
    service.feed.minute(lost=(36, 36), down=50)  # 30 %
    spell = only(service.store.spells())
    assert told([spell]) == [("limited", "12:00", "12:04", True)]
    assert (spell.worst_loss, spell.mean_loss) == (pytest.approx(50), pytest.approx(30))
    assert (spell.down_max, spell.down_mean) == (pytest.approx(100), pytest.approx(75))


@pytest.mark.parametrize("restart_after", [2, 3], ids=["before the next bad minute", "after it"])
@pytest.mark.parametrize(
    "unjudged",
    [
        pytest.param({"lost": (59, 59), "sent": 59}, id="too few pings"),
        pytest.param({"lost": (120, 120), "gateway_lost": 120}, id="the gateway silent"),
    ],
)
def test_a_minute_that_isnt_judged_is_in_none_of_a_spells_figures_after_a_restart_either(
    unjudged, restart_after, service
):
    minutes = [
        {"lost": (12, 24), "down": 50, "up": 5, "pc_down": 40},  # 10 and 20 %
        {**unjudged, "down": 800, "up": 90, "pc_down": 8},
        {"lost": (60, 36), "snmp": False},  # 50 and 30 %
        {"lost": (12, 12), "snmp": False},
    ]
    for minute in minutes[:restart_after]:
        service.feed.line_errors += 2
        service.feed.minute(**minute)
    service.restart(away=timedelta(0))
    for minute in minutes[restart_after:]:
        service.feed.minute(**minute)

    spell = only(service.store.spells())
    assert told([spell]) == [("limited", "12:00", "12:04", True)]
    assert (spell.worst_loss, spell.mean_loss) == (pytest.approx(40), pytest.approx(100 * 156 / 720))
    assert (spell.down_max, spell.down_mean) == (pytest.approx(50), pytest.approx(50))
    assert (spell.up_max, spell.up_mean) == (pytest.approx(5), pytest.approx(5))
    assert (spell.pc_share, spell.errors) == (pytest.approx(80), 2)


def test_an_outage_goes_on_after_a_restart(service):
    service.feed.minutes(2, **DOWN)
    service.restart(away=timedelta(minutes=2))
    service.feed.minute(**DOWN)
    assert service.spells == [("outage", "12:00", "12:05", True)]
    service.feed.minute(**CLEAN)
    assert service.spells == [("outage", "12:00", "12:05", False)]


@pytest.mark.parametrize(
    ("away", "still_running"),
    [
        # The first reading is 5 seconds after the time away. The last minute ended 12:03.
        pytest.param(timedelta(minutes=9, seconds=55), True, id="10 minutes"),
        pytest.param(timedelta(minutes=10), False, id="over 10 minutes"),
        pytest.param(timedelta(days=3), False, id="days"),
    ],
)
def test_a_spell_whose_last_minute_is_old_at_the_start_ended_at_its_last_bad_minute(away, still_running, service):
    service.feed.minutes(2, **BAD)
    service.feed.minute(**CLEAN)
    service.restart(away)
    service.feed.reading()
    assert service.spells == [("limited", "12:00", "12:02", still_running)]
    assert service.publisher.limited is still_running


def test_a_spell_that_had_ended_stays_ended(service):
    service.feed.minute(**BAD)
    service.feed.minutes(5, **CLEAN)
    service.restart(away=timedelta(minutes=1))
    service.feed.minutes(2, **BAD)
    assert service.spells == [("limited", "12:00", "12:01", False), ("limited", "12:08", "12:09", True)]


def test_a_restart_within_a_minute_leaves_a_stored_part_of_it(service):
    for _ in range(5):
        service.feed.reading()
    service.restart(away=timedelta(seconds=10))  # the next reading is 12:00:40
    for _ in range(5):
        service.feed.reading()
    stored = stored_minutes(service.folder)
    assert {time: row["internet_1_sent"] for time, row in stored.items()} == {"11:59": 120, "12:00": 50}
    day = (service.folder / "detail/internet-2027-03-14.csv").read_text().splitlines()
    assert [line[11:19] for line in day if line.startswith("2027-03-14T12")] == [
        "12:00:00", "12:00:10", "12:00:30", "12:00:40", "12:00:50",
    ]  # fmt: skip
    assert sum(line.startswith("time,") for line in day) == 1
