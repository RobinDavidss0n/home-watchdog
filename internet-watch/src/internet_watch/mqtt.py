"""The MQTT link to Home Assistant's broker.

Retained messages are remembered and sent again after every (re)connect, in the order
their topics were first used, so a broker restarted without persistence gets discovery and
states back. The status topic carries
"online", sent after them, with "offline" as the last will.
"""

from __future__ import annotations

from dataclasses import dataclass, field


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
    def __init__(self, settings: MqttSettings, status_topic: str) -> None:
        pass

    def start(self) -> None:
        """Connects in the background, and again whenever the broker is away. Never raises
        for a broker that isn't there."""

    def stop(self) -> None:
        """Says offline, and disconnects."""

    def publish(self, topic: str, payload: dict | str) -> None:
        """A retained message, JSON for a dict. One that says what the topic already has is not
        sent. While the broker is away only each topic's latest is kept."""
