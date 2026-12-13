"""What Home Assistant gets over MQTT: discovery messages, states and availability.

One device, "Internet":

    sensor.internet_download         Mbit/s, the line's, over the last 10 seconds
    sensor.internet_upload           Mbit/s
    sensor.internet_pc_download      Mbit/s, through the PC's port
    sensor.internet_loss             %, the mean of the two internet targets', when both were pinged
    sensor.internet_reply_time       ms, the mean of the two's, or the one's that answered
    sensor.internet_port_errors      the two ports' error counters added up (total_increasing)
    binary_sensor.internet_limited   on while a limited spell runs. Attributes start, loss and
                                     download: the spell's start, mean loss and mean download so far,
                                     null when off
    sensor.internet_spells           how many spells started the last 7 days. Attribute spells: the last 10,
                                     newest first, each with kind, start, end (null while it runs), minutes
                                     (whole), worst_loss, mean_loss, down_max, down_mean, up_max, up_mean,
                                     pc_share and errors

Each is available only while the service is (its status topic, with the last will offline);
the three traffic sensors and the port errors also only while the traffic is known. A value that isn't known
on an available sensor shows as unknown. Figures are rounded to one decimal. Times are ISO 8601
in UTC with an offset. Everything is retained.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .model import DetailRow, Spell

ONLINE, OFFLINE = "online", "offline"


@dataclass(frozen=True)
class Topics:
    base: str = "internet-watch"
    discovery_prefix: str = "homeassistant"

    @property
    def status(self) -> str:
        return f"{self.base}/status"

    def discovery(self, component: str, object_id: str) -> str:
        return f"{self.discovery_prefix}/{component}/{self.base}/{object_id}/config"


class HaPublisher:
    """watch.Publisher for Home Assistant. `publish(topic, payload)` sends a retained message
    (mqtt.MqttLink.publish)."""

    def __init__(self, publish: Callable[[str, dict | str], None], topics: Topics) -> None:
        pass

    def announce(self) -> None:
        """Sends the discovery messages: unique_id is the entity id's object part, and
        default_entity_id the whole. Until the first figures the traffic is unavailable."""

    def figures(self, row: DetailRow, port_errors: int | None) -> None:
        pass

    def spells(self, recent: Sequence[Spell], last_week: int) -> None:
        pass
