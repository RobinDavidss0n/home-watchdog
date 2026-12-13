"""What Home Assistant shows for a set of retained messages: the discovery messages read as
it reads them, templates included."""

from __future__ import annotations

import json

import jinja2

ENV = jinja2.Environment()
ENV.filters["tojson"] = json.dumps


class HomeAssistant:
    def __init__(self, messages: dict[str, str]) -> None:
        """`messages` is topic → payload as text."""
        self.messages = messages
        self.entities = {}
        for topic, payload in messages.items():
            if topic.startswith("homeassistant/") and topic.endswith("/config"):
                found = json.loads(payload)
                self.entities[found["default_entity_id"]] = found

    def state(self, entity: str) -> float | str:
        """A number for an entity with a unit or a state class, else its text; also "unavailable" and "unknown"."""
        assert entity in self.entities
        config = self.entities[entity]
        for source in config["availability"]:
            if self.messages.get(source["topic"]) != source.get("payload_available", "online"):
                return "unavailable"
        payload = self.messages.get(config["state_topic"])
        if payload is None:
            return "unknown"
        shown = self._render(config["value_template"], payload)
        if shown in ("", "None"):
            return "unknown"
        if entity.startswith("binary_sensor."):
            return {config.get("payload_on", "ON"): "on", config.get("payload_off", "OFF"): "off"}[shown]
        return float(shown) if {"unit_of_measurement", "state_class"} & config.keys() else shown

    def attributes(self, entity: str) -> dict:
        assert entity in self.entities
        config = self.entities[entity]
        payload = self.messages[config["json_attributes_topic"]]
        if "json_attributes_template" in config:
            payload = self._render(config["json_attributes_template"], payload)
        return json.loads(payload)

    def _render(self, template: str, payload: str) -> str:
        return ENV.from_string(template).render(value=payload, value_json=json.loads(payload)).strip()


class Retained(dict):
    """Topic → latest payload as text; `publish` is what HaPublisher is given."""

    def publish(self, topic: str, payload: dict | str) -> None:
        self[topic] = json.dumps(payload) if isinstance(payload, dict) else payload
