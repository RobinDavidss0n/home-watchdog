"""The sums more than one part needs."""

from __future__ import annotations

from datetime import timedelta

from .model import Pings, Spell


def loss_percent(pings: Pings) -> float | None:
    """None when none was sent."""
    return 100 * pings.lost / pings.sent if pings.sent else None


def mean_loss(one: Pings, other: Pings) -> float | None:
    """The mean of two targets' losses, in percent. None unless both were pinged."""
    losses = (loss_percent(one), loss_percent(other))
    return None if None in losses else sum(losses) / 2


def mbps(count: int, length: timedelta) -> float:
    """The rate of so many bytes in that time."""
    return count * 8 / length.total_seconds() / 1_000_000


def rounded(value: float | None) -> float | None:
    """As figures are shown: to one decimal."""
    return None if value is None else round(value, 1)


def shown(spell: Spell) -> dict[str, float | int | None]:
    """A spell's figures as they are shown, its whole minutes first."""
    return {
        "minutes": round((spell.end - spell.start) / timedelta(minutes=1)),
        **{
            name: rounded(getattr(spell, name))
            for name in ("worst_loss", "mean_loss", "down_max", "down_mean", "up_max", "up_mean", "pc_share")
        },
        "errors": spell.errors,
    }
