"""Terminal progress for `vmt process`: one line per recording, everything else to a log."""

from __future__ import annotations

import os
import sys
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path


def format_duration(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def progress_line(index: int, total: int, name: str, seconds: float, failed: bool = False) -> str:
    if failed:
        return f"[{index}/{total}] {name} — FAILED after {format_duration(seconds)} (see log)"
    return f"[{index}/{total}] {name} — {format_duration(seconds)}"


CLEAR_LINE = "\r\033[K"
BAR_WIDTH = 20


def progress_bar(index: int, total: int, name: str, fraction: float, width: int = BAR_WIDTH) -> str:
    fraction = min(1.0, max(0.0, fraction))
    filled = int(fraction * width)
    return f"[{index}/{total}] {name}  [{'#' * filled}{'-' * (width - filled)}] {int(fraction * 100):3d}%"


def run_batch(items, name_of: Callable, work: Callable, terminal: Callable[[str], object],
              clock: Callable[[], float] = time.monotonic) -> list:
    """Run `work(item, on_progress)` on each item.

    While an item runs, its terminal line is a live bar, redrawn in place
    whenever the whole percentage changes; when it ends, the bar is replaced by
    one finished line. Failures are logged, not fatal.
    """
    failed = []
    total = len(items)
    for index, item in enumerate(items, start=1):
        name = name_of(item)
        shown = [-1]

        def on_progress(fraction: float, index=index, name=name, shown=shown) -> None:
            percent = int(min(1.0, max(0.0, fraction)) * 100)
            if percent != shown[0]:
                shown[0] = percent
                terminal(CLEAR_LINE + progress_bar(index, total, name, fraction))

        on_progress(0.0)
        started = clock()
        try:
            work(item, on_progress)
        except Exception:  # noqa: BLE001 -- any failure on one recording must not stop the batch; the traceback goes to the log
            traceback.print_exc()
            sys.stderr.flush()
            failed.append(item)
            line = progress_line(index, total, name, clock() - started, failed=True)
        else:
            line = progress_line(index, total, name, clock() - started)
        terminal(CLEAR_LINE + line + "\n")
    return failed


@contextmanager
def output_to_log(log_path: Path) -> Iterator[Callable[[str], None]]:
    """Point stdout and stderr at `log_path`, both the Python stream objects and
    file descriptors 1 and 2 (native libraries and subprocesses write there);
    yield a writer that still reaches the terminal."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    sys.stdout.flush()
    sys.stderr.flush()
    saved_out, saved_err = os.dup(1), os.dup(2)
    terminal = os.fdopen(os.dup(saved_out), "w", buffering=1)
    saved_streams = sys.stdout, sys.stderr
    with log_path.open("a", buffering=1) as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        sys.stdout = sys.stderr = log

        def write(text: str) -> None:
            terminal.write(text)
            terminal.flush()

        try:
            yield write
        finally:
            log.flush()
            sys.stdout, sys.stderr = saved_streams
            os.dup2(saved_out, 1)
            os.dup2(saved_err, 2)
            os.close(saved_out)
            os.close(saved_err)
            terminal.close()
