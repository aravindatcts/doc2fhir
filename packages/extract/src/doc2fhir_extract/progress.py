"""Progress messages for long runs: the LLM channel can take minutes per page.

Library code reports through an optional `Progress` callback and never prints. The command-line tools pass
`stderr_progress()`, which prints each message to stderr (stdout keeps the summary) with the elapsed time.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

Progress = Callable[[str], None]


def no_progress(_message: str) -> None:
    """Default: report nothing."""


def stderr_progress() -> Progress:
    """Print each message to stderr as '[h:mm:ss] message', timed from when this is called."""
    t0 = time.perf_counter()

    def report(message: str) -> None:
        print(f"[{format_clock(time.perf_counter() - t0)}] {message}", file=sys.stderr, flush=True)

    return report


def format_clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def format_duration(seconds: float) -> str:
    """'45 s', '4 min 10 s', '1 h 05 min'."""
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {s % 3600 // 60:02d} min"
