import io
import os
import sys

import pytest

from vmt.progress import format_duration, output_to_log, progress_line, run_batch


@pytest.mark.parametrize(("seconds", "text"), [(0, "0:00"), (41.7, "0:41"), (125, "2:05"),
                                                (3600, "1:00:00"), (3725, "1:02:05")])
def test_format_duration(seconds, text):
    assert format_duration(seconds) == text


def test_progress_line_success_and_failure():
    assert progress_line(12, 53, "2026-12-15 New Recording 45", 41) == \
        "[12/53] 2026-12-15 New Recording 45 — 0:41"
    assert progress_line(3, 9, "x", 75, failed=True) == "[3/9] x — FAILED after 1:15 (see log)"


def test_run_batch_reports_each_item_and_continues_after_failure():
    terminal = io.StringIO()
    done = []

    def work(item):
        if item == "b":
            raise RuntimeError("bad audio")
        done.append(item)

    ticks = iter([0, 5, 5, 6, 6, 70])
    failed = run_batch(["a", "b", "c"], str, work, terminal.write, clock=lambda: next(ticks))
    assert failed == ["b"]
    assert done == ["a", "c"]
    assert terminal.getvalue().splitlines() == [
        "[1/3] a — 0:05",
        "[2/3] b — FAILED after 0:01 (see log)",
        "[3/3] c — 1:04",
    ]


def test_run_batch_writes_the_traceback_to_stderr(capsys):
    def work(item):
        raise ValueError("decoder exploded")

    run_batch(["a"], str, work, lambda s: None)
    err = capsys.readouterr().err
    assert "decoder exploded" in err and "Traceback" in err


def test_output_to_log_sends_everything_but_the_terminal_stream_to_the_log(tmp_path, capfd):
    log = tmp_path / "logs" / "run.log"
    with output_to_log(log) as terminal:
        print("python stdout noise")
        print("python stderr noise", file=sys.stderr)
        os.write(1, b"native stdout noise\n")
        os.write(2, b"native stderr noise\n")
        terminal("[1/1] a - 0:01\n")
    print("after")
    out, err = capfd.readouterr()
    assert out == "[1/1] a - 0:01\nafter\n"
    assert err == ""
    text = log.read_text()
    for noise in ("python stdout noise", "python stderr noise", "native stdout noise",
                  "native stderr noise"):
        assert noise in text


def test_output_to_log_restores_streams_after_an_error(tmp_path, capfd):
    with pytest.raises(RuntimeError), output_to_log(tmp_path / "run.log"):
        raise RuntimeError("x")
    print("visible again")
    assert "visible again" in capfd.readouterr().out
