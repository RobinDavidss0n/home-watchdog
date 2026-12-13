from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from feed import Recorder

from internet_watch.store import Store

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"


@pytest.fixture(autouse=True, scope="session")
def far_from_utc():
    """The machine's own time zone must not matter: it is one that is neither UTC nor the
    settings' (also for the processes the tests start)."""
    os.environ["TZ"] = "Pacific/Auckland"
    time.tzset()


@pytest.fixture
def store(tmp_path) -> Store:
    kept = Store(tmp_path / "data")
    yield kept
    kept.close()


@pytest.fixture
def publisher() -> Recorder:
    return Recorder()
