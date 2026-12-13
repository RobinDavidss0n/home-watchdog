"""Settings from a TOML file (see config.example.toml). The two passwords are in files it
names; the line end after one isn't part of it."""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from ipaddress import AddressValueError, IPv4Address
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .model import GATEWAY, INTERNET
from .mqtt import MqttSettings
from .pinger import PINGS_PER_SECOND
from .router import LONGEST_USERNAME_BYTES, SHORTEST_PASSWORD, RouterSettings
from .watch import WatchSettings


class ConfigError(ValueError):
    """The settings can't be used; the text names the file or the key, for the user."""


@dataclass(frozen=True)
class SpellsConfig:
    """What the spells command needs."""

    folder: Path
    time_zone: ZoneInfo


@dataclass(frozen=True)
class Config:
    targets: dict[str, str]  # model.TARGETS → IPv4 address
    router: RouterSettings  # its host is the gateway target
    rule: WatchSettings
    folder: Path
    time_zone: ZoneInfo
    mqtt: MqttSettings


def load(path: Path) -> Config:
    """Raises ConfigError for a file that can't be read or isn't TOML, a key that is missing,
    unknown or has a value that can't be used (its name is given as router.line), and a password file that
    can't be read or is empty."""
    root = _read(path)
    time_zone = _time_zone(root)

    section = root.section("targets")
    gateway = section.address("gateway")
    internet = section.addresses("internet")
    if len(internet) != len(INTERNET) or len({gateway, *internet}) != 1 + len(INTERNET):
        raise section.error("internet", "must be two different addresses, neither of them the gateway's")
    section.end()
    targets = {GATEWAY: gateway, **dict(zip(INTERNET, internet, strict=True))}

    section = root.section("router")
    router = RouterSettings(
        host=gateway,
        username=section.text("username"),
        password=section.password("password_file"),
        line=section.text("line"),
        pc=section.text("pc"),
        port=section.port("port", RouterSettings.port),
    )
    if len(router.username.encode()) > LONGEST_USERNAME_BYTES:
        raise section.error("username", f"must be at most {LONGEST_USERNAME_BYTES} bytes in UTF-8, SNMP v3's limit")
    if len(router.password) < SHORTEST_PASSWORD:
        raise section.error(
            "password_file", f"names a file whose password is under {SHORTEST_PASSWORD} characters, SNMP v3's limit"
        )
    if router.pc == router.line:
        raise section.error("pc", "must be another port than router.line")
    section.end()

    section = root.section("rule", optional=True)
    rule = WatchSettings(
        loss_percent=section.number("loss_percent", WatchSettings.loss_percent, highest=100),
        full_line_mbps=section.number("full_line_mbps", WatchSettings.full_line_mbps),
        pings_per_minute=60 * PINGS_PER_SECOND,
    )
    section.end()

    section = root.section("store")
    folder = Path(section.text("folder"))
    section.end()

    section = root.section("mqtt")
    mqtt = MqttSettings(
        host=section.text("host"),
        port=section.port("port"),
        username=section.text("username"),
        password=section.password("password_file"),
        client_id=section.text("client_id", MqttSettings.client_id),
        discovery_prefix=section.text("discovery_prefix", MqttSettings.discovery_prefix),
        base_topic=section.text("base_topic", MqttSettings.base_topic),
    )
    section.end()

    root.end()
    return Config(targets=targets, router=router, rule=rule, folder=folder, time_zone=time_zone, mqtt=mqtt)


def load_for_spells(path: Path) -> SpellsConfig:
    """Only those two, so the spells command works where the passwords can't be read.
    ConfigError as `load`, for these keys."""
    root = _read(path)
    return SpellsConfig(folder=Path(root.section("store").text("folder")), time_zone=_time_zone(root))


def _read(path: Path) -> _Section:
    try:
        with path.open("rb") as file:
            return _Section(path, "", tomllib.load(file))
    except (OSError, ValueError) as err:  # ValueError: not TOML, or not UTF-8
        raise ConfigError(f"{path} can't be read: {err}") from err


def _time_zone(root: _Section) -> ZoneInfo:
    name = root.text("time_zone", "Europe/Stockholm")
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError) as err:  # not there, or no name of one ("../x", a folder's)
        raise root.error("time_zone", f"isn't a known time zone: {name}") from err


_REQUIRED: Any = object()


class _Section:
    """A part of the file. Each method takes a key out, so what is left at the `end` is unknown."""

    def __init__(self, path: Path, name: str, values: dict[str, Any]) -> None:
        self._path = path
        self._name = name
        self._values = values

    def error(self, key: str, why: str) -> ConfigError:
        return ConfigError(f"{self._path}: {self._full(key)} {why}")

    def end(self) -> None:
        if self._values:
            raise self.error(next(iter(self._values)), "isn't a setting")

    def section(self, key: str, optional: bool = False) -> _Section:
        values = self._take(key, {} if optional else _REQUIRED)
        if not isinstance(values, dict):
            raise self.error(key, "must be a section")
        return _Section(self._path, self._full(key), values)

    def text(self, key: str, default: str = _REQUIRED) -> str:
        value = self._take(key, default)
        if not isinstance(value, str) or not value:
            raise self.error(key, "must be a text in quotes, not an empty one")
        return value

    def number(self, key: str, default: float, highest: float | None = None) -> float:
        """Over 0 and up to `highest`."""
        value = self._take(key, default)
        is_number = isinstance(value, int | float) and not isinstance(value, bool)
        if not is_number or not 0 < value < math.inf or (highest is not None and value > highest):
            raise self.error(key, "must be a number over 0" + (f", at most {highest}" if highest is not None else ""))
        return value

    def port(self, key: str, default: int = _REQUIRED) -> int:
        value = self._take(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
            raise self.error(key, "must be a port number, 1 to 65535")
        return value

    def address(self, key: str) -> str:
        return self._address(key, self._take(key))

    def addresses(self, key: str) -> list[str]:
        values = self._take(key)
        if not isinstance(values, list):
            raise self.error(key, "must be a list of addresses")
        return [self._address(key, value) for value in values]

    def password(self, key: str) -> str:
        """The one in the file the key names."""
        file = Path(self.text(key))
        try:
            password = file.read_text().removesuffix("\n")
        except (OSError, ValueError) as err:  # ValueError: not text
            raise self.error(key, f"names a file that can't be read: {err}") from err
        if not password:
            raise self.error(key, f"names an empty file: {file}")
        return password

    def _take(self, key: str, default: Any = _REQUIRED) -> Any:
        value = self._values.pop(key, default)
        if value is _REQUIRED:
            raise self.error(key, "is missing")
        return value

    def _full(self, key: str) -> str:
        return f"{self._name}.{key}" if self._name else key

    def _address(self, key: str, value: Any) -> str:
        try:
            if isinstance(value, str):
                return str(IPv4Address(value))
        except AddressValueError:
            pass  # told below, as any other value that isn't one
        raise self.error(key, f"must be an IPv4 address, not {value!r}")
