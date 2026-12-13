"""The link to the broker, against a small one on localhost."""

from __future__ import annotations

import json
import logging

import pytest
from broker import Broker, until
from feed import only

from internet_watch.mqtt import MqttLink, MqttSettings

STATUS = "internet-watch/status"
PASSWORD = "mqtt-example-password"


def settings(port: int) -> MqttSettings:
    return MqttSettings(host="127.0.0.1", port=port, username="example", password=PASSWORD)


@pytest.fixture
def broker():
    with Broker() as running:
        yield running


@pytest.fixture
def link(broker):
    connected = MqttLink(settings(broker.port), STATUS)
    yield connected
    connected.stop()


def online(broker: Broker, connections: int = 1) -> bool:
    """Whether that many connections came, the last one having said online."""
    return until(
        lambda: len(broker.connections) == connections and broker.connections[-1].latest.get(STATUS) == "online"
    )


def test_it_logs_in_leaves_a_last_will_and_says_online_after_what_it_had_to_say(broker, link):
    link.publish("internet-watch/figures", {"loss": 0.0, "name": "å"})
    link.start()
    assert online(broker)
    connection = only(broker.connections)
    assert (connection.client_id, connection.username, connection.password) == ("internet-watch", "example", PASSWORD)
    assert vars(connection.will) == {"topic": STATUS, "payload": "offline", "retain": True}
    assert [message.topic for message in connection.messages] == ["internet-watch/figures", STATUS]
    assert json.loads(connection.messages[0].payload) == {"loss": 0.0, "name": "å"}
    assert all(message.retain for message in connection.messages)


def test_a_message_goes_out_when_it_changed(broker, link):
    link.start()
    assert online(broker)
    for state in ("a", "a", "b", "a"):
        link.publish("internet-watch/x", state)
    link.publish("internet-watch/last", "end")
    connection = only(broker.connections)
    assert until(lambda: "internet-watch/last" in connection.latest)
    assert [m.payload for m in connection.messages if m.topic == "internet-watch/x"] == ["a", "b", "a"]


def test_after_a_reconnect_the_broker_gets_the_latest_of_every_topic_again(broker, link):
    link.publish("homeassistant/sensor/internet-watch/internet_loss/config", {"name": "Loss"})
    link.publish("internet-watch/figures", {"loss": 1.0})
    link.start()
    assert online(broker)
    link.publish("internet-watch/figures", {"loss": 2.0})
    assert until(lambda: json.loads(broker.connections[0].latest["internet-watch/figures"]) == {"loss": 2.0})

    broker.drop()
    assert online(broker, connections=2)
    again = broker.connections[1]
    assert [(message.topic, message.retain) for message in again.messages] == [
        ("homeassistant/sensor/internet-watch/internet_loss/config", True),
        ("internet-watch/figures", True),
        (STATUS, True),
    ]
    assert json.loads(again.latest["internet-watch/figures"]) == {"loss": 2.0}


def test_it_starts_without_a_broker_and_sends_only_the_latest_once_there_is_one():
    with Broker() as gone:
        port = gone.port
    link = MqttLink(settings(port), STATUS)
    link.start()
    for loss in (1.0, 2.0, 3.0):
        link.publish("internet-watch/figures", {"loss": loss})
    try:
        with Broker(port) as broker:
            assert online(broker)
            sent = [m.payload for m in broker.connections[0].messages if m.topic == "internet-watch/figures"]
            assert [json.loads(payload) for payload in sent] == [{"loss": 3.0}]
    finally:
        link.stop()


def test_a_stop_says_offline_before_it_leaves(broker, link):
    link.start()
    assert online(broker)
    link.stop()
    connection = only(broker.connections)
    assert until(lambda: connection.said_goodbye)
    assert connection.messages[-1].topic == STATUS
    assert (connection.messages[-1].payload, connection.messages[-1].retain) == ("offline", True)


def test_a_refused_login_is_logged_without_the_password(caplog):
    caplog.set_level(logging.DEBUG)
    with Broker(refuse=True) as broker:
        link = MqttLink(settings(broker.port), STATUS)
        link.start()
        assert until(lambda: any(r.levelno >= logging.ERROR and r.name.startswith("internet") for r in caplog.records))
        link.stop()
        assert broker.connections[0].messages == []
    assert PASSWORD not in caplog.text
    assert PASSWORD not in repr(settings(1))
