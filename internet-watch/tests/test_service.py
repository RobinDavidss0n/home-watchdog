"""Keeping time, and the whole service run as a program."""

from __future__ import annotations

import csv
import os
import signal
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from broker import Broker, until
from feed import NOON, stored_minutes
from home_assistant import HomeAssistant
from snmp_router import PASSWORD, USER, Port, Relay, SnmpRouter
from test_pinger import may_ping

from internet_watch.service import ticks

MQTT_PASSWORD = "mqtt-example-password"


class Clock:
    """Time that moves when something sleeps: `late` seconds too long, or a `share` of what
    was asked for."""

    def __init__(self, now: datetime, late: float = 0.0, share: float = 1.0) -> None:
        self.time = now
        self.late = late
        self.share = share
        self.sleeps = 100

    def now(self) -> datetime:
        return self.time

    def sleep(self, seconds: float) -> bool:
        assert seconds >= 0
        self.time += timedelta(seconds=seconds * self.share + self.late)
        self.sleeps -= 1
        return self.sleeps < 0


def seconds_after(start: datetime, moments: list[datetime]) -> list[float]:
    return [(moment - start).total_seconds() for moment in moments]


def take(count: int, clock: Clock) -> list[datetime]:
    given = ticks(clock.now, clock.sleep)
    return [moment for moment, _ in zip(given, range(count), strict=False)]


@pytest.mark.parametrize(
    "sleeps", [{}, {"late": 0.03}, {"share": 0.9999}], ids=["on time", "a little late", "a little early"]
)
def test_ticks_are_the_whole_5_seconds_of_the_clock(sleeps):
    clock = Clock(NOON + timedelta(seconds=2.3), **sleeps)
    assert seconds_after(NOON, take(4, clock)) == [5, 10, 15, 20]


def test_a_tick_isnt_given_before_its_time():
    clock = Clock(NOON + timedelta(seconds=2.3), late=0.01)
    for moment, _ in zip(ticks(clock.now, clock.sleep), range(5), strict=False):
        assert timedelta(0) <= clock.now() - moment < timedelta(seconds=0.1)
    assert clock.now() > NOON + timedelta(seconds=25)


def test_ticks_missed_while_busy_are_skipped():
    clock = Clock(NOON + timedelta(seconds=1))
    given = ticks(clock.now, clock.sleep)
    first = next(given, None)
    clock.time += timedelta(seconds=12)
    assert seconds_after(NOON, [first or NOON, next(given, NOON), next(given, NOON)]) == [5, 20, 25]


def test_the_clock_set_back_during_a_sleep_isnt_waited_out():
    clock = Clock(NOON + timedelta(seconds=2))
    hours_back = [0, 1]  # in the first sleep and the second

    def sleep(seconds: float) -> bool:
        stopping = clock.sleep(seconds)
        clock.time -= timedelta(hours=hours_back.pop(0) if hours_back else 0)
        return stopping

    moments = [moment for moment, _ in zip(ticks(clock.now, sleep), range(3), strict=False)]
    assert seconds_after(NOON - timedelta(hours=1), moments) == [3605, 15, 20]


def test_ticks_end_when_the_sleep_says_so():
    clock = Clock(NOON + timedelta(seconds=1))
    clock.sleeps = 3
    assert seconds_after(NOON, list(ticks(clock.now, clock.sleep))) == [5, 10, 15]


# --- The whole --------------------------------------------------------------------------


@pytest.fixture
def snmp():
    ports = {4: Port("eth0", 536_962_671_944, 83_281_422_083, 3, 4), 7: Port("eth1", 60_993_676_537, 348_876_585_673)}
    with SnmpRouter(ports) as router, Relay(router) as relay:
        yield relay


@pytest.fixture
def broker():
    with Broker() as running:
        yield running


@pytest.fixture
def config(tmp_path, snmp, broker) -> Path:
    (tmp_path / "snmp-password").write_text(PASSWORD + "\n")
    (tmp_path / "mqtt-password").write_text(MQTT_PASSWORD + "\n")
    path = tmp_path / "config.toml"
    path.write_text(f"""
[targets]
gateway = "127.0.0.1"
internet = ["127.0.0.2", "127.0.0.3"]
[router]
port = {snmp.port}
username = "{USER}"
password_file = "{tmp_path}/snmp-password"
line = "eth0"
pc = "eth1"
[store]
folder = "{tmp_path}/data"
[mqtt]
host = "127.0.0.1"
port = {broker.port}
username = "example"
password_file = "{tmp_path}/mqtt-password"
""")
    return path


def started(code: list[str], config: Path, output) -> subprocess.Popen:
    """The service in a process of its own, Python running `code`."""
    source = Path(__file__).parent.parent / "src"
    return subprocess.Popen(
        [sys.executable, *code, "run", str(config), "--log-level", "DEBUG"],
        env={**os.environ, "PYTHONPATH": str(source)}, stdout=output, stderr=output,
    )  # fmt: skip


@pytest.mark.skipif(not may_ping(), reason="this system lets only root ping")
def test_the_service_measures_stores_publishes_and_stops(config, broker, tmp_path):
    log = tmp_path / "log"
    with log.open("w") as output:
        service = started(["-m", "internet_watch"], config, output)
    try:

        def download() -> float | str | None:
            if not broker.connections:
                return None
            ha = HomeAssistant(broker.connections[-1].latest)
            return ha.state("sensor.internet_download") if "sensor.internet_download" in ha.entities else None

        # Two row ends in a row have to be read: 20 seconds, and the start.
        began = datetime.now(UTC)
        assert until(lambda: download() == 0.0 or service.poll() is not None, seconds=45)
        assert service.poll() is None, log.read_text()
        ha = HomeAssistant(broker.connections[-1].latest)
        assert [ha.state(f"sensor.internet_{name}") for name in ("loss", "port_errors", "spells")] == [0, 7, 0]
        assert 0 <= ha.state("sensor.internet_reply_time") < 400
        assert ha.state("binary_sensor.internet_limited") == "off"
    finally:
        service.send_signal(signal.SIGTERM)
        code = service.wait(15)

    assert code == 0, log.read_text()
    assert broker.connections[-1].latest["internet-watch/status"] == "offline"
    rows = [row for file in sorted((tmp_path / "data/detail").glob("*.csv")) for row in csv.DictReader(file.open())]
    assert len(rows) >= 2
    assert rows[-1]["line_down_bytes"] == "0"
    assert [rows[-1][f"{target}_lost"] for target in ("gateway", "internet_1", "internet_2")] == ["0"] * 3
    assert 18 <= int(rows[-1]["internet_1_sent"]) <= 22
    assert datetime.fromisoformat(rows[0]["time"]) > began - timedelta(seconds=10)
    assert len(stored_minutes(tmp_path / "data")) <= 1
    for password in (PASSWORD, MQTT_PASSWORD):
        assert password not in log.read_text()


PINGS_THAT_BREAK = """
import socket, sys
from internet_watch import service
from internet_watch.__main__ import main

class Breaks(socket.socket):
    def sendto(self, *_):
        raise ValueError("an error nobody foresaw")

def open_socket():
    sock = Breaks(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    return sock

service.open_socket = open_socket
sys.exit(main())
"""


def test_the_service_ends_with_an_error_when_the_pinging_stopped_so_docker_starts_it_anew(config, broker, tmp_path):
    log = tmp_path / "log"
    with log.open("w") as output:
        service = started(["-c", PINGS_THAT_BREAK], config, output)
    try:
        assert until(lambda: service.poll() is not None, seconds=30)
    finally:
        service.kill()
        service.wait(5)
    assert service.returncode == 1, log.read_text()
    assert "an error nobody foresaw" in log.read_text()
    assert broker.connections[-1].latest["internet-watch/status"] == "offline"
