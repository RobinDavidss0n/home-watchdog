"""Settings from a TOML file (see config.example.toml). The two passwords are in files it
names; the line end after one isn't part of it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from .mqtt import MqttSettings
from .router import RouterSettings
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


def load(path: Path) -> Config | None:
    """Raises ConfigError for a file that can't be read or isn't TOML, a key that is missing,
    unknown or has a value that can't be used (its name is given as router.line), and a password file that
    can't be read or is empty. (None only until this is written.)"""
    return None


def load_for_spells(path: Path) -> SpellsConfig | None:
    """Only those two, so the spells command works where the passwords can't be read.
    ConfigError as `load`, for these keys. (None only until this is written.)"""
    return None
