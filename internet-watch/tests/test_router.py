"""The router's counters, asked of a real SNMP v3 responder on localhost."""

from __future__ import annotations

import logging
import time

import pytest
from broker import until
from feed import only
from snmp_router import PASSWORD, USER, Port, Relay, SnmpRouter

from internet_watch.model import Counters
from internet_watch.router import Router, RouterSettings


def the_ports() -> dict[int, Port]:
    """More than one answer's worth of ports, two of them asked for, past 32 bits."""
    others = {index: Port(f"lan{index}", 100 + index, 200 + index, 9, 9) for index in range(1, 40)}
    return {
        **others,
        5: Port("eth0", bytes_in=536_962_671_944, bytes_out=83_281_422_083, errors_in=3, errors_out=4),
        38: Port("eth1", bytes_in=60_993_676_537, bytes_out=348_876_585_673, errors_in=1, errors_out=0),
    }


ETH0, ETH1 = Counters(536_962_671_944, 83_281_422_083, 7), Counters(60_993_676_537, 348_876_585_673, 1)
RIGHT = {"line": ETH0, "pc": ETH1}


def settings(port: int, **changed) -> RouterSettings:
    values = {"host": "127.0.0.1", "username": USER, "password": PASSWORD, "line": "eth0", "pc": "eth1", "port": port}
    return RouterSettings(**{**values, "timeout_seconds": 0.3, **changed})


@pytest.fixture
def snmp():
    with SnmpRouter(the_ports()) as running:
        yield running


@pytest.fixture
def relay(snmp):
    with Relay(snmp) as running:
        yield running


@pytest.fixture
def router(relay) -> Router:
    return Router(settings(relay.port))


def warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING and r.name.startswith("internet")]


def test_it_reads_the_two_ports_by_their_names(router, snmp):
    assert router.read() == RIGHT
    snmp.ports[5].bytes_in += 31_749_592
    snmp.ports[5].errors_out += 1
    assert router.read() == {"line": Counters(536_994_421_536, 83_281_422_083, 8), "pc": ETH1}


def test_a_silent_router_gives_none_in_time_and_is_read_again_when_it_answers(relay, caplog):
    router = Router(settings(relay.port, timeout_seconds=RouterSettings("", "", "", "", "").timeout_seconds))
    relay.silent = True
    for _ in range(2):  # the second looks for the ports again
        began = time.monotonic()
        assert router.read() is None
        assert time.monotonic() - began < 4
    relay.silent = False
    assert router.read() == RIGHT
    assert len(warnings(caplog)) == 1


def test_a_router_whose_every_answer_is_slow_gives_none_in_time(relay):
    router = Router(settings(relay.port, timeout_seconds=1.5))
    relay.delay = 1.2  # within the time for an answer, but it takes several
    began = time.monotonic()
    assert router.read() is None
    assert time.monotonic() - began < 4
    relay.delay = 0
    assert until(lambda: router.read() == RIGHT, seconds=8)


def test_a_router_that_goes_silent_after_a_read_gives_none_until_it_is_back(router, relay, caplog):
    assert router.read() == RIGHT
    relay.silent = True
    assert [router.read() for _ in range(3)] == [None] * 3
    assert len(warnings(caplog)) == 1
    relay.silent = False
    assert router.read() == RIGHT
    relay.silent = True
    assert router.read() is None
    assert len(warnings(caplog)) == 2


def test_nothing_listening_at_the_address_gives_none(snmp, caplog):
    with Relay(snmp) as gone:
        port = gone.port
    assert Router(settings(port)).read() is None
    assert len(warnings(caplog)) == 1
    assert Router(settings(snmp.port)).read() == RIGHT


@pytest.mark.parametrize(
    "wrong",
    [{"password": "another-example-password"}, {"username": "someone"}],
    ids=["a wrong password", "an unknown user"],
)
def test_a_refused_login_gives_none_and_the_password_is_in_no_log(wrong, relay, caplog):
    caplog.set_level(logging.DEBUG)
    used = settings(relay.port, **wrong)
    assert Router(used).read() is None
    assert len(warnings(caplog)) == 1
    assert Router(settings(relay.port)).read() == RIGHT
    for password in (PASSWORD, used.password):
        assert password not in caplog.text
        assert password not in repr(used)


def test_a_port_the_router_doesnt_have_gives_none_and_is_named(relay, caplog):
    router = Router(settings(relay.port, pc="eth9"))
    assert [router.read() for _ in range(3)] == [None] * 3
    warning = only(warnings(caplog))
    assert "eth9" in warning
    relay.behind.ports[40] = Port("eth9", 11, 12)
    assert router.read() == {"line": ETH0, "pc": Counters(11, 12, 0)}


def test_a_port_that_disappears_gives_none_and_comes_back(router, snmp):
    assert router.read() == RIGHT
    port = snmp.ports.pop(38)
    assert [router.read(), router.read()] == [None, None]
    snmp.ports[38] = port
    assert router.read() == RIGHT


def test_ports_that_swapped_numbers_are_found_again_by_the_next_read(router, snmp):
    assert router.read() == RIGHT
    snmp.ports[5], snmp.ports[38] = snmp.ports[38], snmp.ports[5]
    assert router.read() is None
    assert router.read() == RIGHT


def test_a_port_whose_old_number_is_gone_is_found_by_the_next_read(router, snmp):
    assert router.read() == RIGHT
    snmp.ports[77] = snmp.ports.pop(5)
    assert router.read() is None
    assert router.read() == RIGHT


def test_a_restarted_router_with_new_numbers_and_counters_is_read_again(relay):
    router = Router(settings(relay.port))
    assert router.read() == RIGHT
    restarted = {2: Port("eth1", 1, 2), 3: Port("eth0", 3, 4, 5, 6), 5: Port("lan1", 7, 8), 38: Port("lan2", 9, 9)}
    with SnmpRouter(restarted, boots=2) as after:
        relay.silent = True
        assert router.read() is None
        relay.behind, relay.silent = after, False
        assert until(lambda: router.read() == {"line": Counters(3, 4, 11), "pc": Counters(1, 2, 0)}, seconds=3)


@pytest.mark.parametrize("missing", [(31, 1, 1, 1, 6), (31, 1, 1, 1, 10), (2, 2, 1, 14), (2, 2, 1, 20)])
def test_a_router_without_one_of_the_figures_gives_none(missing, router, snmp):
    snmp.missing = {missing}
    assert router.read() is None
    snmp.missing = set()
    assert router.read() == RIGHT


def test_a_router_that_answers_with_an_error_gives_none_and_the_error_is_logged_once(router, snmp, caplog):
    assert router.read() == RIGHT
    snmp.refuses = True
    assert [router.read() for _ in range(3)] == [None] * 3
    assert "genErr" in only(warnings(caplog))
    snmp.refuses = False
    assert router.read() == RIGHT


@pytest.mark.parametrize(
    "unusable", [{"password": "short"}, {"username": "u" * 33}], ids=["a too short password", "a too long name"]
)
def test_a_login_snmp_doesnt_allow_gives_none_and_is_logged_once(unusable, relay, caplog):
    caplog.set_level(logging.DEBUG)
    router = Router(settings(relay.port, **unusable))
    assert [router.read() for _ in range(3)] == [None] * 3
    assert len(warnings(caplog)) == 1
    if "password" in unusable:
        assert unusable["password"] not in caplog.text
