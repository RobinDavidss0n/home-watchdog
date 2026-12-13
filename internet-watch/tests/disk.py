"""A full disk, as the store meets one: the system refuses to make any file longer."""

from __future__ import annotations

import contextlib
import resource


@contextlib.contextmanager
def full_disk(longest_file: int = 0):
    """While open, this process can write in a file only up to `longest_file` bytes from its
    start: what goes past it is cut off there, or fails (EFBIG, where a full disk gives ENOSPC)."""
    before = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (longest_file, before[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, before)
