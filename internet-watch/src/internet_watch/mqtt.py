"""The MQTT link to Home Assistant's broker.

Retained messages are remembered and sent again after every (re)connect, in the order
their topics were first used, so a broker restarted without persistence gets discovery and
states back. The status topic carries
"online", sent after them, with "offline" as the last will.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
from dataclasses import dataclass, field

import paho.mqtt.client as paho
from paho.mqtt.enums import CallbackAPIVersion

from .ha import OFFLINE, ONLINE
from .trouble import Trouble

log = logging.getLogger(__name__)

# Long enough for a broker in the house, and short enough to stop within a few seconds.
CONNECT_TIMEOUT_SECONDS = 3
OFFLINE_TIMEOUT_SECONDS = 2


@dataclass(frozen=True)
class MqttSettings:
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    client_id: str = "internet-watch"
    discovery_prefix: str = "homeassistant"
    base_topic: str = "internet-watch"


class MqttLink:
    """Messages go out with QoS 0: with more, paho keeps what the broker hasn't confirmed and
    sends it again after a reconnect, behind the newer message of the same topic that is sent
    here. What was lost with a connection is made good by sending every topic again."""

    def __init__(self, settings: MqttSettings, status_topic: str) -> None:
        self._settings = settings
        self._status_topic = status_topic
        self._lock = threading.Lock()  # over the two below: paho's callbacks are in its thread
        self._latest: dict[str, str] = {}  # topic → payload
        self._connected = False  # and has been sent all of the latest
        self._trouble = Trouble(log, over="connected to the MQTT broker again")
        self._client = paho.Client(CallbackAPIVersion.VERSION2, client_id=settings.client_id)
        self._client.username_pw_set(settings.username, settings.password)
        self._client.will_set(status_topic, OFFLINE, retain=True)
        self._client.connect_timeout = CONNECT_TIMEOUT_SECONDS
        self._client.reconnect_delay_set(min_delay=1, max_delay=60)
        self._client.on_connect = self._on_connect
        self._client.on_connect_fail = self._on_connect_fail
        self._client.on_disconnect = self._on_disconnect

    def start(self) -> None:
        """Connects in the background, and again whenever the broker is away. Never raises
        for a broker that isn't there."""
        self._client.connect_async(self._settings.host, self._settings.port, keepalive=60)
        self._client.loop_start()

    def stop(self) -> None:
        """Says offline, and disconnects."""
        with self._lock:
            connected, self._connected = self._connected, False
        if connected:
            with contextlib.suppress(RuntimeError):  # the connection went just now: the broker sends the last will
                self._client.publish(self._status_topic, OFFLINE, retain=True).wait_for_publish(OFFLINE_TIMEOUT_SECONDS)
        self._client.disconnect()
        self._client.loop_stop()

    def publish(self, topic: str, payload: dict | str) -> None:
        """A retained message, JSON for a dict. One that says what the topic already has is not
        sent. While the broker is away only each topic's latest is kept."""
        text = json.dumps(payload, ensure_ascii=False) if isinstance(payload, dict) else payload
        with self._lock:
            if self._latest.get(topic) == text:
                return
            self._latest[topic] = text
            if self._connected:
                self._client.publish(topic, text, retain=True)

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code.is_failure:
            self._trouble.met(f"the MQTT broker refused the connection: {reason_code}")
            return
        with self._lock:
            for topic, text in self._latest.items():
                client.publish(topic, text, retain=True)
            client.publish(self._status_topic, ONLINE, retain=True)
            self._connected = True
        self._trouble.gone()
        log.info("connected to the MQTT broker at %s:%s", self._settings.host, self._settings.port)

    def _on_connect_fail(self, _client, _userdata) -> None:
        self._trouble.met(f"can't reach the MQTT broker at {self._settings.host}:{self._settings.port}")

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties) -> None:
        with self._lock:
            was_connected, self._connected = self._connected, False
        if was_connected:
            self._trouble.met("lost the connection to the MQTT broker", reason_code)
