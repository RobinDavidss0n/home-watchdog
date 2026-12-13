"""What Home Assistant shows, read from the messages the way it reads them."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from feed import NOON, at
from home_assistant import HomeAssistant, Retained

from internet_watch.ha import HaPublisher, Topics
from internet_watch.model import DetailRow, Pings, Spell, Traffic

TRAFFIC = Traffic(
    line_down=50_000_000, line_up=6_000_000, line_errors=1, pc_down=40_000_000, pc_up=5_000_000, pc_errors=0
)
FIGURES = ["sensor.internet_loss", "sensor.internet_reply_time"]
OF_TRAFFIC = [
    "sensor.internet_download", "sensor.internet_upload", "sensor.internet_pc_download", "sensor.internet_port_errors",
]  # fmt: skip
OF_SPELLS = ["binary_sensor.internet_limited", "sensor.internet_spells"]
LIMITED = Spell("limited", NOON, at("12:03"), True, 40.0, 35.04, 110.0, 63.46, 11.0, 5.26, 78.94, 3)
OUTAGE = Spell("outage", at("10:00"), at("10:02"), False, 100.0, 100.0, None, None, None, None, None, None)


def a_row(first=(20, 2, 6.0), second=(20, 4, 9.0), traffic=TRAFFIC) -> DetailRow:
    return DetailRow(
        NOON, {"gateway": Pings(20, 0, 0.5), "internet_1": Pings(*first), "internet_2": Pings(*second)}, traffic
    )


class Home:
    def __init__(self) -> None:
        self.messages = Retained({"internet-watch/status": "online"})
        self.publisher = HaPublisher(self.messages.publish, Topics())
        self.publisher.announce()

    def states(self, *entities: str) -> list:
        ha = HomeAssistant(self.messages)
        assert set(ha.entities) == {*FIGURES, *OF_TRAFFIC, *OF_SPELLS}
        return [ha.state(entity) for entity in entities]

    def attributes(self, entity: str) -> dict:
        return HomeAssistant(self.messages).attributes(entity)


@pytest.fixture
def home() -> Home:
    return Home()


def test_one_device_with_the_sensors_their_units_and_classes(home):
    entities = HomeAssistant(home.messages).entities
    described = {
        entity: (config.get("unit_of_measurement"), config.get("state_class")) for entity, config in entities.items()
    }
    assert described == {
        "sensor.internet_download": ("Mbit/s", "measurement"),
        "sensor.internet_upload": ("Mbit/s", "measurement"),
        "sensor.internet_pc_download": ("Mbit/s", "measurement"),
        "sensor.internet_loss": ("%", "measurement"),
        "sensor.internet_reply_time": ("ms", "measurement"),
        "sensor.internet_port_errors": (None, "total_increasing"),
        "binary_sensor.internet_limited": (None, None),
        "sensor.internet_spells": (None, "measurement"),
    }
    assert {json.dumps(config["device"], sort_keys=True) for config in entities.values()} == {
        json.dumps(entities["sensor.internet_loss"]["device"], sort_keys=True)
    }
    assert entities["sensor.internet_loss"]["device"]["name"] == "Internet"
    for entity, config in entities.items():
        component, object_id = entity.split(".")
        assert config["unique_id"] == object_id
        assert f"homeassistant/{component}/internet-watch/{object_id}/config" in home.messages


def test_the_figures_of_a_row(home):
    home.publisher.figures(a_row(), port_errors=8)
    assert home.states(*OF_TRAFFIC, *FIGURES) == [40, 4.8, 32, 8, 15, 7.5]


def test_figures_are_rounded_to_one_decimal(home):
    traffic = Traffic(line_down=1_234_567, line_up=99_999, line_errors=0, pc_down=999_999, pc_up=0, pc_errors=0)
    home.publisher.figures(a_row(first=(19, 1, 6.123), second=(19, 2, 6.2), traffic=traffic), port_errors=0)
    # 1 234 567 bytes in 10 s are 0.988 Mbit/s; 1 and 2 of 19 lost are 7.89 %.
    assert home.states(*OF_TRAFFIC, *FIGURES) == [1.0, 0.1, 0.8, 0, 7.9, 6.2]


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        pytest.param((20, 20, None), (20, 5, 8.0), [62.5, 8.0], id="one target silent"),
        pytest.param((20, 20, None), (20, 20, None), [100, "unknown"], id="both silent"),
        pytest.param((0, 0, None), (20, 5, 8.0), ["unknown", 8.0], id="one target not pinged"),
        pytest.param((0, 0, None), (0, 0, None), ["unknown", "unknown"], id="none pinged"),
        pytest.param((20, 0, 6.0), (20, 0, 7.0), [0, 6.5], id="no loss"),
    ],
)
def test_loss_and_reply_time(first, second, expected, home):
    home.publisher.figures(a_row(first=first, second=second), port_errors=0)
    assert home.states(*FIGURES) == expected


def test_the_traffic_is_unavailable_while_the_router_is_silent_and_the_loss_stays(home):
    assert home.states(*OF_TRAFFIC) == ["unavailable"] * 4
    home.publisher.figures(a_row(), port_errors=8)
    home.publisher.figures(a_row(traffic=None), port_errors=None)
    assert home.states(*OF_TRAFFIC, *FIGURES) == ["unavailable"] * 4 + [15, 7.5]
    home.publisher.figures(a_row(), port_errors=8)
    assert home.states(*OF_TRAFFIC) == [40, 4.8, 32, 8]


def test_the_traffic_of_an_earlier_run_isnt_shown_after_a_restart(home):
    home.publisher.figures(a_row(), port_errors=8)
    HaPublisher(home.messages.publish, Topics()).announce()  # the broker still has what was sent
    assert home.states(*OF_TRAFFIC) == ["unavailable"] * 4


def test_everything_is_unavailable_when_the_service_is_offline(home):
    home.publisher.figures(a_row(), port_errors=8)
    home.publisher.spells([LIMITED], 1)
    assert "unavailable" not in home.states(*OF_TRAFFIC, *FIGURES, *OF_SPELLS)
    home.messages["internet-watch/status"] = "offline"
    assert home.states(*OF_TRAFFIC, *FIGURES, *OF_SPELLS) == ["unavailable"] * 8


def test_before_the_first_figures_nothing_is_claimed(home):
    assert home.states(*FIGURES, *OF_SPELLS) == ["unknown"] * 4


def test_limited_is_on_with_what_the_notice_needs(home):
    home.publisher.spells([LIMITED, OUTAGE], 2)
    assert home.states("binary_sensor.internet_limited") == ["on"]
    attributes = home.attributes("binary_sensor.internet_limited")
    assert attributes == {"start": "2027-03-14T12:00:00+00:00", "loss": 35.0, "download": 63.5}


@pytest.mark.parametrize(
    "recent",
    [
        pytest.param([], id="no spell"),
        pytest.param([Spell(**{**vars(LIMITED), "running": False})], id="an ended one"),
        pytest.param(
            [Spell(**{**vars(OUTAGE), "start": at("12:03"), "end": at("12:04"), "running": True})], id="an outage"
        ),
    ],
)
def test_limited_is_off_with_no_figures_of_an_earlier_spell(recent, home):
    home.publisher.spells([LIMITED], 1)
    home.publisher.spells(recent, len(recent))
    assert home.states("binary_sensor.internet_limited") == ["off"]
    assert home.attributes("binary_sensor.internet_limited") == {"start": None, "loss": None, "download": None}


def test_the_spells_sensor_counts_the_week_and_lists_the_last_ones(home):
    home.publisher.spells([LIMITED, OUTAGE], 17)
    assert home.states("sensor.internet_spells") == [17]
    assert home.attributes("sensor.internet_spells") == {
        "spells": [
            {
                "kind": "limited", "start": "2027-03-14T12:00:00+00:00", "end": None, "minutes": 3,
                "worst_loss": 40.0, "mean_loss": 35.0, "down_max": 110.0, "down_mean": 63.5,
                "up_max": 11.0, "up_mean": 5.3, "pc_share": 78.9, "errors": 3,
            },
            {
                "kind": "outage", "start": "2027-03-14T10:00:00+00:00", "end": "2027-03-14T10:02:00+00:00", "minutes": 2,
                "worst_loss": 100.0, "mean_loss": 100.0, "down_max": None, "down_mean": None,
                "up_max": None, "up_mean": None, "pc_share": None, "errors": None,
            },
        ]
    }  # fmt: skip
    home.publisher.spells([], 0)
    assert home.states("sensor.internet_spells") == [0]
    assert home.attributes("sensor.internet_spells") == {"spells": []}


def test_ten_spells_fit_in_what_the_recorder_keeps(home):
    """Home Assistant's recorder drops attributes over 16 384 bytes."""
    home.publisher.spells([Spell(**{**vars(LIMITED), "start": NOON - timedelta(hours=n)}) for n in range(10)], 10)
    attributes = home.attributes("sensor.internet_spells")
    assert len(attributes["spells"]) == 10
    assert len(json.dumps(attributes)) < 16_384


def test_the_topics_follow_the_settings():
    messages = Retained({"other/status": "online"})
    publisher = HaPublisher(messages.publish, Topics(base="other", discovery_prefix="ha"))
    publisher.announce()
    publisher.figures(a_row(), port_errors=0)
    publisher.spells([LIMITED], 1)
    assert {topic.split("/")[0] for topic in messages} == {"ha", "other"}
    config = json.loads(messages["ha/sensor/other/internet_loss/config"])
    assert config["state_topic"].startswith("other/")
