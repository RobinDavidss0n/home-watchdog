from __future__ import annotations

import re
import tomllib
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from conftest import EXAMPLE

from internet_watch.config import Config, ConfigError, SpellsConfig, load, load_for_spells
from internet_watch.mqtt import MqttSettings
from internet_watch.router import RouterSettings
from internet_watch.watch import WatchSettings


@pytest.fixture
def secrets(tmp_path) -> Path:
    (tmp_path / "snmp-password").write_text("snmp secret\n")
    (tmp_path / "mqtt-password").write_text("mqtt secret")
    return tmp_path


@pytest.fixture
def write(secrets):
    """Writes the example with one piece of text replaced, and gives its path."""

    def written(old: str = "", new: str = "") -> Path:
        text = EXAMPLE.read_text()
        assert old in text
        path = secrets / "config.toml"
        path.write_text(text.replace(old, new).replace('"/config/', f'"{secrets}/'))
        tomllib.loads(path.read_text())
        return path

    return written


def test_the_example_loads_with_the_passwords_from_their_files(write):
    assert load(write()) == Config(
        targets={"gateway": "192.0.2.1", "internet_1": "192.0.2.101", "internet_2": "192.0.2.102"},
        router=RouterSettings(
            host="192.0.2.1", username="example", password="snmp secret", line="eth0", pc="eth1", port=161
        ),
        rule=WatchSettings(loss_percent=10, full_line_mbps=900, pings_per_minute=120),
        folder=Path("/data"),
        time_zone=ZoneInfo("Europe/Stockholm"),
        mqtt=MqttSettings(
            host="192.0.2.10", port=1883, username="internet-watch", password="mqtt secret",
            client_id="internet-watch", discovery_prefix="homeassistant", base_topic="internet-watch",
        ),
    )  # fmt: skip


def test_what_is_optional_has_the_examples_values(write, secrets):
    whole = load(write())
    path = secrets / "config.toml"
    optional = (
        "time_zone",
        "port = 161",
        "loss_percent",
        "full_line_mbps",
        "client_id",
        "discovery",
        "base_topic",
        "[rule]",
    )
    kept = [line for line in path.read_text().splitlines() if not line.startswith(optional)]
    path.write_text("\n".join(kept))
    assert load(path) == whole
    assert isinstance(whole, Config)


def test_the_rule_and_the_rest_are_taken_from_the_file(write):
    path = write("loss_percent = 10\nfull_line_mbps = 900", "loss_percent = 12.5\nfull_line_mbps = 450")
    path.write_text(path.read_text().replace('"Europe/Stockholm"', '"Asia/Tokyo"').replace("port = 161", "port = 1161"))
    config = load(path)
    assert isinstance(config, Config)
    assert (config.rule, config.time_zone, config.router.port) == (
        WatchSettings(12.5, 450, 120),
        ZoneInfo("Asia/Tokyo"),
        1161,
    )


def test_the_passwords_are_in_no_text_made_of_the_settings(write):
    config = load(write())
    assert isinstance(config, Config)
    assert (config.router.password, config.mqtt.password) == ("snmp secret", "mqtt secret")
    assert "secret" not in f"{config!r} {config}"


@pytest.mark.parametrize(
    ("old", "new", "named"),
    [
        ('gateway = "192.0.2.1" ', "", "targets.gateway"),
        ('gateway = "192.0.2.1" ', 'gateway = "my-router" ', "targets.gateway"),
        ('["192.0.2.101", "192.0.2.102"]', '["192.0.2.101"]', "targets.internet"),
        ('["192.0.2.101", "192.0.2.102"]', '["192.0.2.101", "192.0.2.101"]', "targets.internet"),
        ('["192.0.2.101", "192.0.2.102"]', '["192.0.2.101", "192.0.2.102", "192.0.2.103"]', "targets.internet"),
        ('["192.0.2.101", "192.0.2.102"]', '["192.0.2.101", "2001:db8::1"]', "targets.internet"),
        ('["192.0.2.101", "192.0.2.102"]', "5", "targets.internet"),
        ('["192.0.2.101", "192.0.2.102"]', '["192.0.2.1", "192.0.2.102"]', "targets.internet"),
        ('line = "eth0"', 'line = ""', "router.line"),
        ('line = "eth0"', "", "router.line"),
        ('pc = "eth1"', 'pc = "eth0"', "router.pc"),
        ('username = "example"', "", "router.username"),
        ("port = 161", 'port = "161"', "router.port"),
        ("port = 1883", "port = 70000", "mqtt.port"),
        ('host = "192.0.2.10"', "", "mqtt.host"),
        ("loss_percent = 10", "loss_percent = 0", "rule.loss_percent"),
        ("loss_percent = 10", "loss_percent = 101", "rule.loss_percent"),
        ("loss_percent = 10", 'loss_percent = "10"', "rule.loss_percent"),
        ("full_line_mbps = 900", "full_line_mbps = 0", "rule.full_line_mbps"),
        ("full_line_mbps = 900", "full_line_mbps = true", "rule.full_line_mbps"),
        ("full_line_mbps = 900", "full_line_mbps = inf", "rule.full_line_mbps"),
        ("full_line_mbps = 900", "full_line_mbps = nan", "rule.full_line_mbps"),
        ("loss_percent = 10", "loss_percent = nan", "rule.loss_percent"),
        ("loss_percent = 10", "loss_percentage = 10", "rule.loss_percentage"),
        ('time_zone = "Europe/Stockholm"', 'timezone = "Europe/Stockholm"', "timezone"),
        ("[rule]", "[rules]\n[rule]", "rules"),
        ('"Europe/Stockholm"', '"Europe/Nowhere"', "time_zone"),
        ('"Europe/Stockholm"', '"../Stockholm"', "time_zone"),
        ('folder = "/data"', "", "store.folder"),
        ('"/config/snmp-password"', '"/config/not-there"', "not-there"),
        ('"/config/snmp-password"', '"/config/empty"', "empty"),
        ('"/config/snmp-password"', '"/config/not-text"', "router.password_file"),
        ('password_file = "/config/mqtt-password"', "", "mqtt.password_file"),
    ],
)
def test_settings_that_cant_be_used_are_refused_by_name(old, new, named, write, secrets):
    (secrets / "empty").write_text("\n")
    (secrets / "not-text").write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError) as refused:
        load(write(old, new))
    assert named in str(refused.value)


def test_an_snmp_password_under_8_characters_is_refused_with_the_limit_and_without_the_password(write, secrets):
    (secrets / "snmp-password").write_text("hunter7\n")
    with pytest.raises(ConfigError) as refused:
        load(write())
    said = str(refused.value).replace(str(secrets), "")
    assert "router.password_file" in said
    assert re.search(r"\b8\b", said)
    assert "hunter7" not in said


def test_an_snmp_user_name_over_32_characters_is_refused_with_the_limit(write, secrets):
    with pytest.raises(ConfigError) as refused:
        load(write('username = "example"', f'username = "{"u" * 33}"'))
    said = str(refused.value).replace(str(secrets), "")
    assert "router.username" in said
    assert re.search(r"\b32\b", said)


def test_the_snmp_user_names_limit_is_counted_in_bytes(write, secrets):
    with pytest.raises(ConfigError) as refused:
        load(write('username = "example"', f'username = "{"å" * 17}"'))  # 34 bytes
    said = str(refused.value).replace(str(secrets), "")
    assert "router.username" in said
    assert re.search(r"\b32 bytes\b", said)


def test_the_shortest_snmp_password_and_the_longest_user_name_are_taken(write, secrets):
    (secrets / "snmp-password").write_text("hunter78\n")
    router = load(write('username = "example"', f'username = "{"u" * 32}"')).router
    assert (router.username, router.password) == ("u" * 32, "hunter78")


def test_the_brokers_login_has_no_such_limits(write, secrets):
    (secrets / "mqtt-password").write_text("x\n")
    mqtt = load(write('username = "internet-watch"', f'username = "{"u" * 33}"')).mqtt
    assert (mqtt.username, mqtt.password) == ("u" * 33, "x")


def test_a_missing_section_is_named(write, secrets):
    path = write()
    text = path.read_text()
    path.write_text(text[: text.index("[mqtt]")])
    with pytest.raises(ConfigError, match="mqtt"):
        load(path)


@pytest.mark.parametrize("name", ["targets", "rule", "store"])
def test_a_section_that_isnt_one_is_refused_by_name(name, write):
    path = write()
    without = re.sub(rf"(?ms)^\[{name}\]$.*?(?=^\[|\Z)", "", path.read_text())
    path.write_text(f"{name} = 5\n{without}")
    with pytest.raises(ConfigError, match=rf"{name} must be a section"):
        load(path)


@pytest.mark.parametrize("ending", ["", "\n", "\r\n"], ids=["none", "a newline", "Windows'"])
def test_a_password_is_its_files_line_without_the_line_ending(ending, write, secrets):
    (secrets / "snmp-password").write_bytes(b" with spaces " + ending.encode())
    assert load(write()).router.password == " with spaces "


@pytest.mark.parametrize("load_it", [load, load_for_spells])
def test_a_file_that_is_missing_or_isnt_toml_is_named(load_it, tmp_path):
    path = tmp_path / "config.toml"
    with pytest.raises(ConfigError, match=r"config\.toml"):
        load_it(path)
    for content in (b"[targets\n", b'time_zone = "\xff"\n'):
        path.write_bytes(content)
        with pytest.raises(ConfigError, match=r"config\.toml"):
            load_it(path)


def test_the_spells_command_needs_no_passwords(write, secrets):
    path = write()
    (secrets / "snmp-password").unlink()
    (secrets / "mqtt-password").unlink()
    assert load_for_spells(path) == SpellsConfig(folder=Path("/data"), time_zone=ZoneInfo("Europe/Stockholm"))
