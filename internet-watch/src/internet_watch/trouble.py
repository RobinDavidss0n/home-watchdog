"""Says what is wrong once, however often it is met."""

from __future__ import annotations

import logging


class Trouble:
    """A lasting trouble (the router silent, the disk full) that is met at every try: it is
    logged when it starts or its reason changes, and once when it is over."""

    def __init__(self, log: logging.Logger, over: str) -> None:
        """`over` is logged when it is over."""
        self._log = log
        self._over = over
        self._reason: str | None = None

    def met(self, reason: str, detail: object = "") -> None:
        """`detail` is logged along, but another one isn't another reason."""
        if reason != self._reason:
            self._log.error("%s%s", reason, f": {detail}" if detail else "")
        self._reason = reason

    def gone(self) -> None:
        if self._reason is not None:
            self._log.info("%s", self._over)
        self._reason = None
