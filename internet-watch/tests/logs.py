"""Logs of real evenings (fixtures/*.csv), as what the service would have measured."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path


def lines_of(name: str) -> list[tuple[datetime, dict[str, str]]]:
    """A log's lines with their times, taken as UTC."""
    with (Path(__file__).parent / "fixtures" / name).open(newline="") as file:
        return [(datetime.fromisoformat(line["time"]).replace(tzinfo=UTC), line) for line in csv.DictReader(file)]


def pings_before(moment: datetime, losses: list[tuple[datetime, dict[str, str]]]) -> dict[str, list[float | None]]:
    """The pings for the reading at `moment`: those of the log's first line when its time is
    before that, and the line is taken off; otherwise none."""
    if not losses or losses[0][0] >= moment:
        return {}
    _, line = losses.pop(0)
    pings = {}
    for target in ("gateway", "internet_1", "internet_2"):
        lost = round(float(line[f"{target}_loss"]) / 2)  # 50 pings a line, so each is 2 %
        pings[target] = [None] * lost + [6.0] * (50 - lost)
    return pings
