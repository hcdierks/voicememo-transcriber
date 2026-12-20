from unittest.mock import patch

from typer.testing import CliRunner

from vmt import cli
from vmt.models import Segment

runner = CliRunner()


def _env(tmp_path, monkeypatch, files=("a.m4a", "b.m4a")):
    rec = tmp_path / "rec"
    rec.mkdir()
    for i, name in enumerate(files):
        (rec / name).write_bytes(f"audio {i}".encode())
    monkeypatch.setenv("VMT_RECORDINGS_DIR", str(rec))
    monkeypatch.setenv("VMT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("vmt.config.CONFIG_PATH", tmp_path / "absent.toml")
    return rec


def test_nothing_new_says_so(tmp_path, monkeypatch, capfd):
    _env(tmp_path, monkeypatch, files=())
    result = runner.invoke(cli.app, ["process"])
    assert result.exit_code == 0
    assert "No new recordings." in result.output


def test_unknown_engine_exits_2(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    result = runner.invoke(cli.app, ["process", "--engine", "nope"])
    assert result.exit_code == 2


def test_apple_engine_is_default_and_progress_lines_reach_the_terminal(tmp_path, monkeypatch, capfd):
    _env(tmp_path, monkeypatch)
    calls = []

    def fake_engine(path, config, registry, locale, on_progress):
        calls.append((path.name, locale))
        on_progress(0.5)
        print("noisy library output")
        return [Segment(0.0, 1.0, "Speaker 1", f"hello from {path.stem}")]

    with patch.dict(cli.ENGINES, {"apple": fake_engine}):
        result = runner.invoke(cli.app, ["process", "--locale", "de-DE"])
    assert result.exit_code == 0, result.output
    assert calls == [("a.m4a", "de-DE"), ("b.m4a", "de-DE")]
    out = capfd.readouterr().out + result.output
    assert "[1/2] a — " in out and "[2/2] b — " in out
    assert "[1/2] a  [##########----------]  50%" in out
    assert "2 done, 0 failed" in out
    assert "noisy library output" not in out
    log = next((tmp_path / "data" / "logs").glob("process-*.log")).read_text()
    assert "noisy library output" in log
    assert len(list((tmp_path / "data" / "transcripts").glob("*.md"))) == 2


def test_failed_recording_is_not_marked_and_run_continues_with_exit_1(tmp_path, monkeypatch, capfd):
    _env(tmp_path, monkeypatch)

    def flaky(path, config, registry, locale, on_progress):
        if path.name == "a.m4a":
            raise RuntimeError("cannot decode")
        return []

    with patch.dict(cli.ENGINES, {"apple": flaky}):
        result = runner.invoke(cli.app, ["process"])
    assert result.exit_code == 1
    out = capfd.readouterr().out + result.output
    assert "[1/2] a — FAILED" in out and "[2/2] b — " in out
    assert "1 done, 1 failed" in out
    rerun = runner.invoke(cli.app, ["scan"])
    assert "a.m4a" in rerun.output and "b.m4a" not in rerun.output
