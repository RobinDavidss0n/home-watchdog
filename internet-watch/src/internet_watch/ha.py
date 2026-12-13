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

from .figures import mbps, mean_loss, rounded, shown
from .model import INTERNET, LIMITED, DetailRow, Spell
from .watch import ROW

ONLINE, OFFLINE = "online", "offline"


@dataclass(frozen=True)
class Topics:
    base: str = "internet-watch"
    discovery_prefix: str = "homeassistant"

    @property
    def status(self) -> str:
        return f"{self.base}/status"

    @property
    def line(self) -> str:
        """Loss and reply time."""
        return f"{self.base}/line"

    @property
    def traffic(self) -> str:
        return f"{self.base}/traffic"

    @property
    def traffic_known(self) -> str:
        """Online or offline, as the status."""
        return f"{self.base}/traffic/availability"

    @property
    def limited(self) -> str:
        return f"{self.base}/limited"

    @property
    def spells(self) -> str:
        return f"{self.base}/spells"

    def discovery(self, component: str, object_id: str) -> str:
        return f"{self.discovery_prefix}/{component}/{self.base}/{object_id}/config"


def discovery_messages(topics: Topics) -> dict[str, dict]:
    """Topic → what makes Home Assistant create the entity. Each entity's state is one key of
    the JSON on its state topic."""
    device = {"identifiers": [topics.base], "name": "Internet", "manufacturer": "internet-watch"}
    service = {"topic": topics.status}
    traffic = {"topic": topics.traffic_known}

    def entity(
        component: str, object_id: str, name: str, topic: str, key: str, available: list[dict], **described: str | int
    ) -> tuple[str, dict]:
        return topics.discovery(component, object_id), {
            "name": name,
            "unique_id": object_id,
            "default_entity_id": f"{component}.{object_id}",
            "device": device,
            "origin": {"name": "internet-watch"},
            "state_topic": topic,
            "value_template": f"{{{{ value_json.{key} }}}}",
            "availability": available,
            "availability_mode": "all",
            **described,
        }

    def figure(name: str, object_id: str, topic: str, key: str, available: list[dict], unit: str, **described: str):
        return entity(
            "sensor", object_id, name, topic, key, available,
            unit_of_measurement=unit, state_class="measurement", suggested_display_precision=1, **described,
        )  # fmt: skip

    def attributes(topic: str, *keys: str) -> dict[str, str]:
        """From the same message as the state, so they change with it."""
        picked = ", ".join(f"'{key}': value_json.{key}" for key in keys)
        return {"json_attributes_topic": topic, "json_attributes_template": f"{{{{ {{{picked}}} | tojson }}}}"}

    rate = {"unit": "Mbit/s", "device_class": "data_rate"}
    return dict([
        figure("Download", "internet_download", topics.traffic, "download", [service, traffic], **rate),
        figure("Upload", "internet_upload", topics.traffic, "upload", [service, traffic], **rate),
        figure("PC download", "internet_pc_download", topics.traffic, "pc_download", [service, traffic], **rate),
        figure("Loss", "internet_loss", topics.line, "loss", [service], unit="%", icon="mdi:lan-disconnect"),
        figure("Reply time", "internet_reply_time", topics.line, "reply_time", [service], unit="ms",
               device_class="duration"),
        entity("sensor", "internet_port_errors", "Port errors", topics.traffic, "port_errors", [service, traffic],
               state_class="total_increasing", icon="mdi:ethernet-cable-off"),
        entity("binary_sensor", "internet_limited", "Limited", topics.limited, "limited", [service],
               payload_on="ON", payload_off="OFF", device_class="problem",
               **attributes(topics.limited, "start", "loss", "download")),
        entity("sensor", "internet_spells", "Spells", topics.spells, "last_week", [service],
               state_class="measurement", icon="mdi:speedometer-slow", **attributes(topics.spells, "spells")),
    ])  # fmt: skip


class HaPublisher:
    """watch.Publisher for Home Assistant. `publish(topic, payload)` sends a retained message
    (mqtt.MqttLink.publish)."""

    def __init__(self, publish: Callable[[str, dict | str], None], topics: Topics) -> None:
        self._publish = publish
        self._topics = topics

    def announce(self) -> None:
        """Sends the discovery messages: unique_id is the entity id's object part, and
        default_entity_id the whole. Until the first figures the traffic is unavailable."""
        for topic, config in discovery_messages(self._topics).items():
            self._publish(topic, config)
        self._publish(self._topics.traffic_known, OFFLINE)

    def figures(self, row: DetailRow, port_errors: int | None) -> None:
        internet = [row.pings[target] for target in INTERNET]
        answered = [pings.ms for pings in internet if pings.ms is not None]
        self._publish(self._topics.line, {
            "loss": rounded(mean_loss(*internet)),
            "reply_time": rounded(sum(answered) / len(answered)) if answered else None,
        })  # fmt: skip
        if row.traffic is None:
            self._publish(self._topics.traffic_known, OFFLINE)
            return
        self._publish(self._topics.traffic, {
            "download": rounded(mbps(row.traffic.line_down, ROW)),
            "upload": rounded(mbps(row.traffic.line_up, ROW)),
            "pc_download": rounded(mbps(row.traffic.pc_down, ROW)),
            "port_errors": port_errors,
        })  # fmt: skip
        self._publish(self._topics.traffic_known, ONLINE)

    def spells(self, recent: Sequence[Spell], last_week: int) -> None:
        limited = next((spell for spell in recent if spell.running and spell.kind == LIMITED), None)
        self._publish(self._topics.limited, {
            "limited": "ON" if limited else "OFF",
            "start": limited.start.isoformat() if limited else None,
            "loss": rounded(limited.mean_loss) if limited else None,
            "download": rounded(limited.down_mean) if limited else None,
        })  # fmt: skip
        self._publish(self._topics.spells, {"last_week": last_week, "spells": [_listed(spell) for spell in recent]})


def _listed(spell: Spell) -> dict:
    return {
        "kind": spell.kind,
        "start": spell.start.isoformat(),
        "end": None if spell.running else spell.end.isoformat(),
        **shown(spell),
    }
