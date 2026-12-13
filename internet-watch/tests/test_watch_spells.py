"""Spells over several minutes: what carries them on, what ends them, and what is kept."""

from __future__ import annotations

from datetime import timedelta

import pytest
from feed import NOON, SETTINGS, Feed, at, only, stored_minute, stored_minutes, told

from internet_watch.model import Spell
from internet_watch.watch import Watch

BAD = {"lost": (42, 42)}  # 35 %
CLEAN = {"lost": (0, 0)}
DOWN = {"lost": (120, 120)}
ROUTER_AWAY = {"lost": (120, 120), "gateway_lost": 120, "snmp": False}


@pytest.fixture
def feed(store, publisher) -> Feed:
    return Feed(Watch(SETTINGS, store, publisher))


# --- What ends a limited spell ----------------------------------------------------


def test_a_spell_runs_through_four_clean_minutes_and_ends_at_the_fifth(feed, store, publisher):
    feed.minutes(3, **BAD)
    feed.minutes(4, **CLEAN)
    assert told(store.spells()) == [("limited", "12:00", "12:03", True)]
    assert publisher.limited is True

    feed.minute(**CLEAN)
    assert told(store.spells()) == [("limited", "12:00", "12:03", False)]
    assert publisher.limited is False


def test_loss_after_four_clean_minutes_carries_the_spell_on(feed, store):
    feed.minute(**BAD)
    feed.minutes(4, **CLEAN)
    feed.minute(**BAD)
    feed.minutes(4, **CLEAN)
    assert told(store.spells()) == [("limited", "12:00", "12:06", True)]


def test_loss_after_five_clean_minutes_is_a_new_spell(feed, store):
    feed.minute(**BAD)
    feed.minutes(5, **CLEAN)
    feed.minute(**BAD)
    assert told(store.spells()) == [("limited", "12:00", "12:01", False), ("limited", "12:06", "12:07", True)]


@pytest.mark.parametrize(
    "clean",
    [
        pytest.param({"lost": (42, 11)}, id="under 10 % to one of the two"),
        pytest.param({"lost": (42, 42), "down": [50, 950, 50, 50, 50, 50]}, id="35 %, but over 900 down"),
        pytest.param({"lost": (42, 42), "up": 950}, id="35 %, but over 900 up"),
        pytest.param({"lost": (0, 0), "snmp": False}, id="no loss, traffic unknown"),
        pytest.param({"lost": (0, 0), "gateway_lost": 120}, id="no loss, only the gateway doesn't answer pings"),
    ],
)
def test_a_minute_is_clean_with(clean, feed, store):
    feed.minute(**BAD)
    feed.minutes(4, **clean)
    assert told(store.spells()) == [("limited", "12:00", "12:01", True)]
    feed.minute(**clean)
    assert told(store.spells()) == [("limited", "12:00", "12:01", False)]


def test_a_running_spell_goes_on_by_the_loss_alone_while_the_router_is_silent(feed, store):
    feed.minute(**BAD)
    feed.minutes(7, **BAD, snmp=False)
    assert told(store.spells()) == [("limited", "12:00", "12:08", True)]


def test_a_spell_starts_at_the_first_minute_whose_traffic_is_known(feed, store):
    feed.minutes(2, **BAD, snmp=False)
    feed.minute(**BAD)  # the first row has no counters from before it
    assert store.spells() == []
    feed.minute(**BAD)
    assert told(store.spells()) == [("limited", "12:03", "12:04", True)]


@pytest.mark.parametrize(
    "unjudged",
    [
        pytest.param({"lost": (20, 20), "sent": 59}, id="too few pings"),
        pytest.param(ROUTER_AWAY, id="the gateway silent"),
    ],
)
def test_a_minute_that_isnt_judged_counts_neither_as_bad_nor_as_clean(unjudged, feed, store):
    feed.minute(**BAD)
    feed.minutes(2, **CLEAN)
    feed.minutes(3, **unjudged)
    feed.minutes(2, **CLEAN)
    assert told(store.spells()) == [("limited", "12:00", "12:01", True)]
    feed.minute(**CLEAN)
    assert told(store.spells()) == [("limited", "12:00", "12:01", False)]


# --- Outages ---------------------------------------------------------------------


def test_an_outage_ends_with_the_first_minute_that_has_an_answer(feed, store, publisher):
    feed.minutes(2, **DOWN)
    assert told(store.spells()) == [("outage", "12:00", "12:02", True)]
    feed.minute(**CLEAN)
    assert told(store.spells()) == [("outage", "12:00", "12:02", False)]
    assert publisher.limited is False


def test_a_limited_spell_ends_where_an_outage_starts_and_loss_after_it_is_a_new_spell(feed, store, publisher):
    feed.minutes(2, **BAD)
    feed.minute(**DOWN)
    assert told(store.spells()) == [("limited", "12:00", "12:02", False), ("outage", "12:02", "12:03", True)]
    assert publisher.limited is False

    feed.minute(**BAD)
    assert told(store.spells()) == [
        ("limited", "12:00", "12:02", False),
        ("outage", "12:02", "12:03", False),
        ("limited", "12:03", "12:04", True),
    ]
    assert publisher.limited is True


def test_a_limited_spell_that_was_clearing_up_before_an_outage_ends_at_its_last_bad_minute(feed, store):
    feed.minute(**BAD)
    feed.minutes(3, **CLEAN)
    feed.minute(**DOWN)
    assert told(store.spells()) == [("limited", "12:00", "12:01", False), ("outage", "12:04", "12:05", True)]


def test_loss_after_an_outage_with_the_traffic_unknown_starts_nothing(feed, store):
    feed.minute(**DOWN)
    feed.minute(**BAD, snmp=False)
    assert told(store.spells()) == [("outage", "12:00", "12:01", False)]


def test_an_outage_goes_on_over_a_minute_when_the_gateway_is_silent_too(feed, store):
    feed.minute(**DOWN)
    feed.minute(**ROUTER_AWAY)
    feed.minute(**DOWN)
    assert told(store.spells()) == [("outage", "12:00", "12:03", True)]


# --- Away for more than 10 minutes --------------------------------------------------


@pytest.mark.parametrize(("bad", "kind"), [(BAD, "limited"), (DOWN, "outage")])
def test_a_spell_ends_once_no_minute_has_been_judged_for_over_10_minutes(bad, kind, feed, store, publisher):
    feed.minutes(2, **bad)
    feed.minutes(10, **ROUTER_AWAY)  # to 12:12:00
    assert told(store.spells()) == [(kind, "12:00", "12:02", True)]
    feed.reading(snmp=False)
    assert told(store.spells()) == [(kind, "12:00", "12:02", False)]
    assert told(publisher.latest[0]) == [(kind, "12:00", "12:02", False)]


def test_loss_after_a_pause_of_10_minutes_is_the_same_spell_and_after_a_longer_one_a_new(feed, store):
    feed.minutes(2, **BAD)
    feed.pause(timedelta(minutes=9))
    feed.minutes(2, **BAD)  # 12:11 and 12:12
    assert told(store.spells()) == [("limited", "12:00", "12:13", True)]
    feed.pause(timedelta(minutes=11))
    feed.minutes(2, **BAD)  # 12:24, whose first row has no counters before it, and 12:25
    assert told(store.spells()) == [("limited", "12:00", "12:13", False), ("limited", "12:25", "12:26", True)]


# --- What is kept of a spell -----------------------------------------------------------


def test_a_spell_keeps_its_loss_traffic_the_pcs_share_and_the_errors(feed, store, publisher):
    feed.line_errors += 2
    feed.minute(lost=(12, 24), down=50, up=5, pc_down=40)  # 10 and 20 %
    feed.minute(lost=(0, 0), down=110, up=5, pc_down=100)
    feed.pc_errors += 1
    feed.minute(lost=(60, 36), down=[20, 20, 20, 20, 20, 80], up=[5, 5, 5, 5, 5, 11], pc_down=10)  # 50 and 30 %
    running = store.spells()
    feed.line_errors += 50
    feed.minutes(5, lost=(0, 0), down=300, up=30, pc_down=5)  # after its last bad minute: not its figures

    expected = Spell(
        kind="limited",
        start=NOON,
        end=at("12:03"),
        running=True,
        worst_loss=pytest.approx(40),  # the third minute
        mean_loss=pytest.approx(100 * 132 / 720),  # lost of sent, to both
        down_max=pytest.approx(110),
        down_mean=pytest.approx((50 + 110 + 30) / 3),
        up_max=pytest.approx(11),
        up_mean=pytest.approx((5 + 5 + 6) / 3),
        pc_share=pytest.approx(100 * 150 / 190),
        errors=3,
    )
    assert running == [expected]
    ended = Spell(**{**vars(expected), "running": False})
    assert store.spells() == [ended]
    assert publisher.latest[0] == [ended]


def test_a_spells_rates_are_over_the_minutes_whose_traffic_is_known(feed, store):
    feed.minute(**BAD, down=50, up=5, pc_down=25)
    feed.minute(**BAD, down=800, snmp=False)
    feed.minute(**BAD, down=800)  # its first row isn't known, so it isn't either
    feed.minute(**BAD, down=70, up=7, pc_down=35)
    spell = only(store.spells())
    assert (spell.down_max, spell.up_max) == (pytest.approx(70), pytest.approx(7))
    assert (spell.down_mean, spell.up_mean) == (pytest.approx(60), pytest.approx(6))
    assert spell.pc_share == pytest.approx(50)


def test_an_outage_with_the_router_silent_has_no_traffic_figures(feed, store):
    feed.minute(**DOWN, snmp=False)
    assert store.spells() == [
        Spell("outage", NOON, at("12:01"), True, 100, 100, None, None, None, None, None, None)
    ]  # fmt: skip


def test_an_outage_without_any_download_has_no_pc_share(feed, store):
    feed.minute(**DOWN, down=0, up=0, pc_down=0)
    assert store.spells() == [Spell("outage", NOON, at("12:01"), True, 100, 100, 0, 0, 0, 0, None, 0)]


@pytest.mark.parametrize(
    "unjudged",
    [
        pytest.param({"lost": (59, 59), "sent": 59}, id="too few pings"),
        pytest.param({"lost": (120, 59), "sent": (120, 120, 59)}, id="too few to one target"),
        pytest.param({"lost": (120, 120), "gateway_lost": 120}, id="the gateway silent"),
        pytest.param({"lost": (90, 90), "gateway_lost": 12}, id="10 % lost to the gateway too"),
    ],
)
def test_a_minute_that_isnt_judged_is_in_none_of_a_spells_figures(unjudged, feed, store, publisher, tmp_path):
    feed.line_errors += 2
    feed.minute(lost=(12, 24), down=50, up=5, pc_down=40)  # 10 and 20 %
    feed.minute(lost=(0, 0), down=110, up=8, pc_down=100)  # clean: it counts
    feed.line_errors += 50
    feed.pc_errors += 50
    feed.minute(**unjudged, down=800, up=90, pc_down=8)
    feed.pc_errors += 1
    feed.minute(lost=(60, 36), down=20, up=5, pc_down=10)  # 50 and 30 %

    expected = Spell(
        kind="limited",
        start=NOON,
        end=at("12:04"),
        running=True,
        worst_loss=pytest.approx(40),  # the last minute
        mean_loss=pytest.approx(100 * 132 / 720),  # of three minutes
        down_max=pytest.approx(110),
        down_mean=pytest.approx((50 + 110 + 20) / 3),
        up_max=pytest.approx(8),
        up_mean=pytest.approx((5 + 8 + 5) / 3),
        pc_share=pytest.approx(100 * 150 / 180),
        errors=3,
    )
    assert store.spells() == [expected]
    assert publisher.latest[0] == [expected]
    # It is kept where the minutes and the rows are.
    minute = stored_minute(tmp_path / "data", "12:02")
    assert (minute["line_down_bytes"], minute["pc_errors"]) == (6_000_000_000, 50)
    day = (tmp_path / "data/detail/internet-2027-03-14.csv").read_text()
    assert day.count("\n2027-03-14T12:02:") == 6


def test_a_minute_that_isnt_judged_is_in_none_of_an_outages_figures(feed, store):
    feed.minute(**DOWN, down=0, up=0, pc_down=0)
    feed.line_errors += 50
    feed.minute(lost=(59, 59), sent=59, down=800, up=90, pc_down=8)
    feed.minute(**DOWN, down=0, up=0, pc_down=0)
    assert store.spells() == [Spell("outage", NOON, at("12:03"), True, 100, 100, 0, 0, 0, 0, None, 0)]


def test_a_spell_whose_only_known_traffic_is_of_a_minute_that_isnt_judged_has_no_traffic_figures(feed, store):
    feed.minute(**DOWN, snmp=False)
    feed.minutes(2, lost=(59, 59), sent=59)  # the first one's traffic isn't known yet
    feed.minute(**DOWN, snmp=False)
    assert store.spells() == [
        Spell("outage", NOON, at("12:04"), True, 100, 100, None, None, None, None, None, None)
    ]  # fmt: skip


# --- What is published -------------------------------------------------------------------


def a_spell(start, **changed) -> Spell:
    figures = {
        "kind": "limited", "start": start, "end": start + timedelta(minutes=2), "running": False, "worst_loss": 35.0, "mean_loss": 30.0,
        "down_max": 60.0, "down_mean": 40.0, "up_max": 9.0, "up_mean": 5.0, "pc_share": 80.0, "errors": 0,
    }  # fmt: skip
    return Spell(**{**figures, **changed})


def test_the_last_ten_spells_are_published_newest_first_from_the_first_reading(store, publisher):
    earlier = [a_spell(NOON - timedelta(days=12 - n), kind=("outage", "limited")[n % 2]) for n in range(12)]
    for spell in earlier:
        store.save_spell(spell)

    feed = Feed(Watch(SETTINGS, store, publisher), quiet_first=False)
    assert publisher.lists == []
    feed.reading()
    recent, _ = publisher.latest
    assert recent == earlier[:1:-1]

    feed.minutes(2, **BAD)  # the first one's traffic isn't known yet
    recent, _ = publisher.latest
    assert told(recent[:1]) == [("limited", "12:01", "12:02", True)]
    assert recent[1:] == earlier[:2:-1]


def test_the_count_is_of_all_spells_that_started_in_the_last_7_days(store, publisher):
    week = timedelta(days=7)
    for n in range(12):
        store.save_spell(a_spell(NOON - week + timedelta(hours=1 + n)))
    store.save_spell(a_spell(NOON - week + timedelta(seconds=70), kind="outage"))
    store.save_spell(a_spell(NOON - week - timedelta(seconds=10), end=NOON - week + timedelta(minutes=5)))

    feed = Feed(Watch(SETTINGS, store, publisher), quiet_first=False)
    feed.reading()
    assert publisher.latest[1] == 13
    feed.minute()  # to 12:01:05
    assert publisher.latest[1] == 13
    feed.minute()  # the outage is over 7 days back, without anything new
    assert publisher.latest[1] == 12


def test_a_clean_start_publishes_that_nothing_is_limited(store, publisher, tmp_path):
    feed = Feed(Watch(SETTINGS, store, publisher), quiet_first=False)
    feed.reading()
    assert publisher.lists == [([], 0)]
    feed.minutes(2)
    assert publisher.latest == ([], 0)
    assert list(stored_minutes(tmp_path / "data")) == ["12:00", "12:01"]
