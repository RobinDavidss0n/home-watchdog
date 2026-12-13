"""Pings against a stand-in for the socket and the clock, and once for real on the loopback."""

from __future__ import annotations

import errno
import logging
import socket
import struct
import time

import pytest
from broker import until

from internet_watch.pinger import Pinger, open_socket

ADDRESSES = {"gateway": "192.0.2.1", "internet_1": "192.0.2.101", "internet_2": "192.0.2.102"}
NAMES = {address: name for name, address in ADDRESSES.items()}
ECHO, ECHO_REPLY, UNREACHABLE = 8, 0, 3
STEP = 1 / 64  # the times below are whole steps, exactly


def checksum(packet: bytes) -> int:
    """RFC 1071's, over a packet that holds its own: 0 when that is right."""
    if len(packet) % 2:
        packet += b"\0"
    total = sum(struct.unpack(f"!{len(packet) // 2}H", packet))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


class Net:
    """Stands in for the socket and the clock. `delay` is target → seconds until its reply,
    None for a lost ping; `sent` is (time, target) of every ping that went out."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.delay: dict[str, float | None] = {"gateway": 1 / 64, "internet_1": 2 / 64, "internet_2": 4 / 64}
        self.sent: list[tuple[float, str]] = []
        self.arriving: list[tuple[float, bytes, str]] = []
        self.send_error: OSError | None = None
        self.receive_error: OSError | None = None

    def clock(self) -> float:
        return self.now

    def sendto(self, packet: bytes, address: tuple[str, int]) -> int:
        if self.send_error:
            raise self.send_error
        kind, code, _, _, sequence = struct.unpack("!BBHHH", packet[:8])
        assert (kind, code) == (ECHO, 0)
        target = NAMES[address[0]]
        self.sent.append((self.now, target))
        if self.delay[target] is not None:
            self.reply(self.delay[target], sequence, packet[8:], address[0])
        return len(packet)

    def reply(self, delay: float, sequence: int, payload: bytes, sender: str, kind: int = ECHO_REPLY) -> None:
        """One that arrives in `delay` seconds, with the identifier the system put in."""
        self.arriving.append((self.now + delay, struct.pack("!BBHHH", kind, 0, 0, 4711, sequence) + payload, sender))

    def recvfrom(self, _size: int) -> tuple[bytes, tuple[str, int]]:
        if self.receive_error:
            error, self.receive_error = self.receive_error, None
            raise error
        for arrival in self.arriving:
            if arrival[0] <= self.now:
                self.arriving.remove(arrival)
                return arrival[1], (arrival[2], 0)
        raise BlockingIOError(errno.EAGAIN, "nothing there")


@pytest.fixture
def net() -> Net:
    return Net()


@pytest.fixture
def pinger(net) -> Pinger:
    return Pinger(ADDRESSES, net, net.clock)


def run(pinger: Pinger, net: Net, seconds: float) -> None:
    """Steps from now for so long, the last step just before the end."""
    for _ in range(round(seconds / STEP)):
        pinger.step()
        net.now += STEP


def results(pinger: Pinger, until: float, target: str) -> list[float | None]:
    answers = pinger.results(until)
    assert target in answers
    return answers[target]


def test_each_target_gets_two_pings_a_second_from_the_first_step(pinger, net):
    run(pinger, net, 3)
    for target in ADDRESSES:
        assert [when for when, to in net.sent if to == target] == [1000, 1000.5, 1001, 1001.5, 1002, 1002.5]


def test_the_results_are_the_reply_times_in_the_order_sent(pinger, net):
    run(pinger, net, 0.75)
    net.delay = {"gateway": None, "internet_1": 10 / 64, "internet_2": 1.0}  # for the pings from 1001 on
    run(pinger, net, 3)
    assert pinger.results(1001.5) == {
        "gateway": [15.625, 15.625, None],
        "internet_1": [31.25, 31.25, 156.25],
        "internet_2": [62.5, 62.5, 1000],
    }


def test_results_are_handed_out_once_up_to_the_moment_asked_for(pinger, net):
    run(pinger, net, 5)
    assert {t: len(answers) for t, answers in pinger.results(1001).items()} == dict.fromkeys(ADDRESSES, 2)
    assert {t: len(answers) for t, answers in pinger.results(1003).items()} == dict.fromkeys(ADDRESSES, 4)
    assert pinger.results(1003) == {"gateway": [], "internet_1": [], "internet_2": []}


@pytest.mark.parametrize(
    ("delay", "expected"),
    [(127 / 64, 1984.375), (2.0, 2000.0), (129 / 64, None)],
    ids=["just under 2 s", "2 s", "just over 2 s"],
)
def test_a_reply_after_2_seconds_is_lost(delay, expected, pinger, net):
    net.delay["internet_1"] = delay
    pinger.step()
    net.delay["internet_1"] = None
    run(pinger, net, 3)
    assert results(pinger, 1000.5, "internet_1") == [expected]


def test_a_reply_that_comes_after_its_ping_was_handed_out_as_lost_counts_for_no_other(pinger, net):
    net.delay["internet_1"] = 3.0
    run(pinger, net, 1)
    net.delay["internet_1"] = None
    run(pinger, net, 2)
    assert results(pinger, 1001, "internet_1") == [None, None]
    run(pinger, net, 3)  # the two replies come at 1003 and 1003.5
    assert results(pinger, 1004, "internet_1") == [None] * 6


def test_a_reply_counts_only_for_the_ping_it_answers(pinger, net):
    net.delay = dict.fromkeys(ADDRESSES)
    pinger.step()
    sent = {}

    def keep(packet, address):
        sent[NAMES[address[0]]] = (struct.unpack("!H", packet[6:8])[0], packet[8:])
        return len(packet)

    net.sendto = keep
    net.now += 0.5
    pinger.step()  # at 1000.5
    assert sent.keys() == ADDRESSES.keys()
    sequence, payload = sent["internet_1"]
    target = ADDRESSES["internet_1"]
    net.reply(1 / 64, sequence, payload, "192.0.2.55")  # someone else
    net.reply(2 / 64, (sequence + 1000) % 65536, payload, target)  # a ping never sent
    net.reply(3 / 64, sequence, payload, target, kind=UNREACHABLE)
    net.arriving.append((net.now + 4 / 64, b"\0\0", target))  # cut short
    net.reply(8 / 64, sequence, payload, target)
    net.reply(16 / 64, sequence, payload, target)  # a second copy
    run(pinger, net, 2.75)
    assert pinger.results(1001) == {"gateway": [None, None], "internet_1": [None, 125], "internet_2": [None, None]}


def test_pings_the_system_wouldnt_send_are_lost_and_pinging_goes_on(pinger, net):
    run(pinger, net, 1)
    net.send_error = OSError(errno.ENETUNREACH, "Network is unreachable")
    run(pinger, net, 1)
    net.send_error = None
    run(pinger, net, 4)
    assert pinger.results(1003) == {
        "gateway": [15.625, 15.625, None, None, 15.625, 15.625],
        "internet_1": [31.25, 31.25, None, None, 31.25, 31.25],
        "internet_2": [62.5, 62.5, None, None, 62.5, 62.5],
    }


def test_pings_the_system_wont_send_are_logged_once_per_target_and_once_when_they_go_out_again(pinger, net, caplog):
    caplog.set_level(logging.INFO)
    run(pinger, net, 1)
    for error in (OSError(errno.ENETUNREACH, "Network is unreachable"), OSError(errno.EPERM, "Not permitted")):
        net.send_error = error
        run(pinger, net, 2)
    net.send_error = None
    run(pinger, net, 2)
    for name in ADDRESSES:
        told = [record.levelname for record in caplog.records if name in record.getMessage()]
        assert told == ["ERROR", "INFO"]
    assert "Network is unreachable" in caplog.text


def test_after_an_error_nobody_foresaw_the_results_say_the_pinging_has_stopped(net):
    """Not that every ping was lost, or none was sent: the service would go on measuring nothing."""

    def broken(_packet, _address):
        raise ValueError("an error nobody foresaw")

    net.sendto = broken
    ours, other = socket.socketpair()
    net.fileno, net.close = ours.fileno, ours.close
    pinger = Pinger(ADDRESSES, net)
    pinger.start()
    ended = []

    def has_ended() -> bool:
        try:
            pinger.results(0)
        except RuntimeError as err:
            ended.append(err)
        return bool(ended)

    assert until(has_ended)
    assert str(ended[0].__cause__) == "an error nobody foresaw"
    pinger.stop()
    other.close()


def test_a_system_that_doesnt_let_this_user_ping_is_told_with_the_setting_that_does(monkeypatch):
    def refused(*_):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(socket, "socket", refused)
    with pytest.raises(PermissionError, match=r"net\.ipv4\.ping_group_range"):
        open_socket()


def test_an_error_while_receiving_doesnt_stop_it(pinger, net):
    run(pinger, net, 1)
    net.receive_error = OSError(errno.EHOSTUNREACH, "No route to host")
    run(pinger, net, 3)
    assert results(pinger, 1002, "gateway") == [15.625] * 4


def test_pings_missed_in_a_pause_are_not_sent_afterwards(pinger, net):
    run(pinger, net, 1)
    net.now += 30  # the machine slept
    run(pinger, net, 3)
    pinged = [when for when, to in net.sent if to == "gateway"]
    assert pinged == [1000, 1000.5, 1031, 1031.5, 1032, 1032.5, 1033, 1033.5]
    assert results(pinger, 1032, "gateway") == [15.625] * 4


def test_it_goes_on_past_the_last_sequence_number(net):
    """16 bits of them: every few hours they start over."""
    net.delay["gateway"] = 0.25
    pinger = Pinger({"gateway": ADDRESSES["gateway"]}, net, net.clock)
    answers = []
    for n in range(66_000):
        pinger.step()
        net.now += 0.25
        pinger.step()
        net.now += 0.25
        if n % 100 == 99:
            answers += results(pinger, net.now - 2, "gateway")
    assert len(answers) == 66_000 - 4
    assert set(answers) == {250.0}


def test_packets_are_whole_and_differ(pinger, net):
    packets = []
    net.sendto = lambda packet, address: packets.append((packet, address)) or len(packet)
    run(pinger, net, 2)
    assert len(packets) == 12
    assert {address for _, address in packets} == {(address, 0) for address in ADDRESSES.values()}
    assert {checksum(packet) for packet, _ in packets} == {0}
    sequences = [(address, struct.unpack("!H", packet[6:8])[0]) for packet, address in packets]
    assert len(set(sequences)) == 12


def may_ping() -> bool:
    try:
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP).close()
    except PermissionError:
        return False
    return True


@pytest.mark.skipif(not may_ping(), reason="this system lets only root ping")
def test_real_pings_on_the_loopback():
    """All of 127.0.0.0/8 is this machine."""
    pinger = Pinger({"gateway": "127.0.0.1", "internet_1": "127.0.0.2"}, open_socket())
    began = time.monotonic()
    pinger.start()
    try:
        assert until(lambda: time.monotonic() > began + 3.2, seconds=5)
        results = pinger.results(began + 1.2)
    finally:
        pinger.stop()
    assert results.keys() == {"gateway", "internet_1"}
    for answers in results.values():
        assert len(answers) == 3  # at 0, 0.5 and 1 s
        assert all(ms is not None and 0 < ms < 400 for ms in answers)
