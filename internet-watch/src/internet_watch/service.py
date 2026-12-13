"""Wires the parts together and keeps time.

Every whole 5 seconds the router is read; the pings sent before that moment are settled
2 seconds later, and then both go to the Watch as one Reading at that moment. A read takes 4
seconds at most, so no moment is missed while the router is silent."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta

from .config import Config
from .ha import HaPublisher, Topics
from .model import Reading
from .mqtt import MqttLink
from .pinger import REPLY_TIMEOUT_SECONDS, Pinger, open_socket
from .router import Router
from .store import Store, utc_now
from .watch import Watch

log = logging.getLogger(__name__)

READING_SECONDS = 5


def ticks(now: Callable[[], datetime], sleep: Callable[[float], bool]) -> Iterator[datetime]:
    """The moments to read at: waits for each whole 5 seconds of the clock and gives it, exactly
    (no microseconds). Never the same one twice, also when a sleep ends a little early. When
    the caller was busy past some, they are skipped, not caught up. Ends when
    `sleep(seconds)` returns True: the service is stopping (threading.Event.wait)."""
    moment = _next_moment(now())
    while True:
        wait = (moment - now()).total_seconds()
        if wait <= 0:
            yield moment
            moment = _next_moment(now())
        elif wait > READING_SECONDS:  # the clock was set back: the moment is further off than any next one
            moment = _next_moment(now())
        elif sleep(wait):
            return


def _next_moment(after: datetime) -> datetime:
    whole = after.replace(microsecond=0)
    return whole + timedelta(seconds=READING_SECONDS - whole.second % READING_SECONDS)


def run(config: Config, stop: threading.Event) -> None:
    """Runs until `stop` is set, then says offline to Home Assistant and closes everything."""
    topics = Topics(config.mqtt.base_topic, config.mqtt.discovery_prefix)
    pinger = Pinger(config.targets, open_socket())
    router = Router(config.router)
    store = Store(config.folder)
    link = MqttLink(config.mqtt, topics.status)
    publisher = HaPublisher(link.publish, topics)
    watch = Watch(config.rule, store, publisher)

    publisher.announce()
    link.start()
    pinger.start()
    log.info("measuring")
    try:
        for moment in ticks(utc_now, stop.wait):
            # The same moment on the clock that is never set, which the pinger goes by.
            steady_moment = time.monotonic() - (utc_now() - moment).total_seconds()
            ports = router.read()
            if stop.wait(max(0, steady_moment + REPLY_TIMEOUT_SECONDS - time.monotonic())):
                break
            watch.take(Reading(moment, pinger.results(until=steady_moment), ports))
    finally:
        log.info("stopping")
        pinger.stop()
        link.stop()
        router.close()
        store.close()
