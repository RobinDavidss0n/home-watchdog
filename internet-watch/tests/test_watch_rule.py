"""How one minute is judged: 12:00 is the minute, and the table says what it starts."""

from __future__ import annotations

import pytest
from feed import SETTINGS, Feed, stored_minute, told

from internet_watch.watch import Watch, WatchSettings

ONE_BYTE_IN_5_S = 8 / 5 / 1_000_000  # as Mbit/s

LIMITED = [("limited", "12:00", "12:01", True)]
OUTAGE = [("outage", "12:00", "12:01", True)]
NOTHING = []


@pytest.mark.parametrize(
    ("minute", "starts"),
    [
        # Loss: 12 of 120 is exactly 10 %.
        pytest.param({"lost": (0, 0)}, NOTHING, id="no loss"),
        pytest.param({"lost": (12, 12)}, LIMITED, id="exactly 10 % to both"),
        pytest.param({"lost": (11, 11)}, NOTHING, id="just under 10 % to both"),
        pytest.param({"lost": (12, 11)}, NOTHING, id="10 % to the first, just under to the second"),
        pytest.param({"lost": (11, 12)}, NOTHING, id="just under 10 % to the first, 10 % to the second"),
        pytest.param({"lost": (120, 0)}, NOTHING, id="everything lost to the first only"),
        pytest.param({"lost": (0, 120)}, NOTHING, id="everything lost to the second only"),
        # The gateway.
        pytest.param({"lost": (42, 42), "gateway_lost": 120}, NOTHING, id="35 % but the gateway is silent"),
        pytest.param({"lost": (42, 42), "gateway_lost": 12}, NOTHING, id="35 % but 10 % to the gateway too"),
        pytest.param({"lost": (42, 42), "gateway_lost": 11}, LIMITED, id="35 % and just under 10 % to the gateway"),
        # The full line.
        pytest.param({"lost": (18, 18), "down": 900}, LIMITED, id="exactly 900 down"),
        pytest.param({"lost": (18, 18), "down": 900 + ONE_BYTE_IN_5_S}, NOTHING, id="a byte over 900 down"),
        pytest.param({"lost": (18, 18), "up": 900}, LIMITED, id="exactly 900 up"),
        pytest.param({"lost": (18, 18), "up": 900 + ONE_BYTE_IN_5_S}, NOTHING, id="a byte over 900 up"),
        pytest.param({"lost": (18, 18), "down": 600, "up": 600}, LIMITED, id="over 900 only both ways together"),
        pytest.param({"lost": (18, 18), "down": 600, "pc_down": 950}, LIMITED, id="over 900 on the PC's port only"),
        pytest.param({"lost": (18, 18), "down": [50, 50, 950, 50, 50, 50]}, NOTHING, id="a speed test's burst down"),
        pytest.param({"lost": (18, 18), "up": [50, 50, 50, 50, 50, 950]}, NOTHING, id="a speed test's burst up"),
        # Outage.
        pytest.param({"lost": (120, 120)}, OUTAGE, id="everything lost to both"),
        pytest.param({"lost": (120, 119)}, LIMITED, id="everything lost but one ping"),
        pytest.param({"lost": (120, 120), "gateway_lost": 120}, NOTHING, id="the gateway silent too"),
        pytest.param({"lost": (120, 120), "gateway_lost": 12}, NOTHING, id="everything lost, 10 % to the gateway"),
        pytest.param({"lost": (120, 120), "snmp": False}, OUTAGE, id="everything lost, traffic unknown"),
        # The traffic must be known for a limited spell to start.
        pytest.param({"lost": (42, 42), "snmp": False}, NOTHING, id="35 % but the router never answered SNMP"),
        pytest.param({"lost": (42, 42), "silent": {30}}, NOTHING, id="35 % but a row's end wasn't read"),
        pytest.param({"lost": (42, 42), "silent": {25}}, LIMITED, id="35 % and only the middle of a row wasn't read"),
        # Enough pings: 60 of 120 is half.
        pytest.param({"lost": (21, 21), "sent": 60}, LIMITED, id="35 % of half the pings"),
        pytest.param({"lost": (21, 21), "sent": 59}, NOTHING, id="just under half the pings"),
        pytest.param({"lost": (42, 21), "sent": (120, 120, 59)}, NOTHING, id="under half to one internet target"),
        pytest.param({"lost": (42, 42), "sent": (59, 120, 120)}, NOTHING, id="under half to the gateway"),
        pytest.param({"lost": (60, 60), "sent": 60}, OUTAGE, id="half the pings, all lost"),
        pytest.param({"lost": (59, 59), "sent": 59}, NOTHING, id="just under half the pings, all lost"),
    ],
)
def test_a_minute_starts(minute, starts, tmp_path, store, publisher):
    Feed(Watch(SETTINGS, store, publisher)).minute(**minute)

    # Every minute is stored, whatever it starts.
    assert stored_minute(tmp_path / "data", "12:00")["internet_1_lost"] == minute["lost"][0]
    assert told(store.spells()) == starts
    recent, last_week = publisher.latest
    assert (told(recent), last_week) == (starts, len(starts))


def test_the_limits_are_the_settings(store, publisher):
    settings = WatchSettings(loss_percent=20, full_line_mbps=100, pings_per_minute=60)
    feed = Feed(Watch(settings, store, publisher))

    feed.minute(sent=60, lost=(11, 11), down=100)  # 18.3 %
    feed.minute(sent=60, lost=(12, 12), down=101)  # 20 %, full line
    feed.minute(sent=29, lost=(15, 15), down=100)  # under half
    feed.minute(sent=30, lost=(6, 6), down=100)  # 20 % of half

    assert told(store.spells()) == [("limited", "12:03", "12:04", True)]
