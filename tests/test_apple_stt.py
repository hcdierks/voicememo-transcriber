import json
import platform
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from vmt import apple_stt
from vmt.apple_stt import AppleSTTError, ensure_helper, transcribe
from vmt.voices import Span


def _completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def test_missing_swiftc_names_the_fallback(tmp_path):
    with (
        patch("vmt.apple_stt.platform.mac_ver", return_value=("27.4", ("", "", ""), "arm64")),
        patch("vmt.apple_stt.shutil.which", return_value=None),
        pytest.raises(AppleSTTError, match="--engine whisperx"),
    ):
        ensure_helper(tmp_path)


@pytest.mark.parametrize("version", ["15.6", "", "14.0"])
def test_old_or_unknown_macos_names_the_fallback(tmp_path, version):
    with (
        patch("vmt.apple_stt.platform.mac_ver", return_value=(version, ("", "", ""), "arm64")),
        pytest.raises(AppleSTTError, match="macOS 26"),
    ):
        ensure_helper(tmp_path)


def test_compiles_once_into_a_source_hashed_path(tmp_path):
    def fake_compile(cmd, **kwargs):
        Path(cmd[cmd.index("-o") + 1]).write_text("binary")
        return _completed()

    with (
        patch("vmt.apple_stt.platform.mac_ver", return_value=("27.4", ("", "", ""), "arm64")),
        patch("vmt.apple_stt.shutil.which", return_value="/usr/bin/swiftc"),
        patch("vmt.apple_stt.subprocess.run", side_effect=fake_compile) as run,
    ):
        first = ensure_helper(tmp_path)
        second = ensure_helper(tmp_path)
    assert first == second and first.exists()
    assert run.call_count == 1
    cmd = run.call_args.args[0]
    assert cmd[0] == "/usr/bin/swiftc" and str(apple_stt.SOURCE) in cmd
    assert apple_stt.source_hash()[:12] in first.name
    assert not list(tmp_path.glob("*.tmp"))


def test_compile_failure_raises_with_compiler_output(tmp_path):
    with (
        patch("vmt.apple_stt.platform.mac_ver", return_value=("27.4", ("", "", ""), "arm64")),
        patch("vmt.apple_stt.shutil.which", return_value="/usr/bin/swiftc"),
        patch("vmt.apple_stt.subprocess.run", return_value=_completed(1, stderr="error: boom")),
        pytest.raises(AppleSTTError, match="boom"),
    ):
        ensure_helper(tmp_path)
    assert not any(tmp_path.iterdir()) or not list(tmp_path.glob("vmt-apple-stt-*"))


def _macos_major() -> int:
    v = platform.mac_ver()[0]
    return int(v.split(".")[0]) if v else 0


@pytest.mark.skipif(shutil.which("swiftc") is None or _macos_major() < 26
                    or shutil.which("ffmpeg") is None,
                    reason="needs macOS 26+, swiftc and ffmpeg")
def test_integration_helper_builds_and_reads_audio(tmp_path):
    audio = tmp_path / "tone.m4a"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=2", str(audio)], check=True)
    helper = ensure_helper(tmp_path / "bin")
    result = subprocess.run([str(helper), str(audio), "en-US"], capture_output=True, text=True,
                            timeout=600, check=False)
    assert result.returncode == 0, result.stderr
    assert isinstance(json.loads(result.stdout), list)


def _fake_helper(tmp_path: Path, stderr_lines: list[str], stdout: str, code: int = 0) -> Path:
    """A stand-in for the compiled helper: a real process that streams stderr."""
    script = tmp_path / "fake-helper"
    body = "".join(f"echo {json.dumps(line)} >&2\n" for line in stderr_lines)
    script.write_text(f"#!/bin/sh\n{body}cat <<'JSON'\n{stdout}\nJSON\nexit {code}\n")
    script.chmod(0o755)
    return script


def test_transcribe_streams_progress_and_logs_other_helper_output(tmp_path, capsys):
    big = json.dumps([{"start": i, "end": i + 1, "text": "word " * 20} for i in range(2000)])
    helper = _fake_helper(tmp_path, ["vmt-progress 0.25", "downloading speech model",
                                     "vmt-progress 0.75"], big)
    seen = []
    with patch("vmt.apple_stt.ensure_helper", return_value=helper):
        spans = transcribe(Path("/r/a.m4a"), "en-US", tmp_path, on_progress=seen.append)
    assert seen == [0.25, 0.75]
    assert len(spans) == 2000
    err = capsys.readouterr().err
    assert "downloading speech model" in err and "vmt-progress" not in err


def test_transcribe_without_progress_callback_still_works(tmp_path):
    helper = _fake_helper(tmp_path, ["vmt-progress 0.5"], json.dumps([]))
    with patch("vmt.apple_stt.ensure_helper", return_value=helper):
        assert transcribe(Path("/r/a.m4a"), "en-US", tmp_path) == []


def test_streamed_helper_failure_raises_with_its_message(tmp_path):
    helper = _fake_helper(tmp_path, ["vmt-progress 0.1", "cannot transcribe: bad file"], "", 1)
    with (
        patch("vmt.apple_stt.ensure_helper", return_value=helper),
        pytest.raises(AppleSTTError, match="bad file"),
    ):
        transcribe(Path("/r/a.m4a"), "en-US", tmp_path)


def test_malformed_progress_line_is_treated_as_log_output(tmp_path, capsys):
    helper = _fake_helper(tmp_path, ["vmt-progress soon"], json.dumps([]))
    seen = []
    with patch("vmt.apple_stt.ensure_helper", return_value=helper):
        transcribe(Path("/r/a.m4a"), "en-US", tmp_path, on_progress=seen.append)
    assert seen == []
    assert "vmt-progress soon" in capsys.readouterr().err


def test_transcribe_passes_audio_and_locale_and_drops_empty_text(tmp_path):
    out = json.dumps([{"start": 0.5, "end": 2.0, "text": " Hello there. "},
                      {"start": 2, "end": 3, "text": "  "}])
    script = tmp_path / "args-helper"
    script.write_text(f"#!/bin/sh\necho \"$1|$2\" > {tmp_path}/args.txt\ncat <<'JSON'\n{out}\nJSON\n")
    script.chmod(0o755)
    with patch("vmt.apple_stt.ensure_helper", return_value=script):
        spans = transcribe(Path("/r/a.m4a"), "de-DE", tmp_path)
    assert spans == [Span(start=0.5, end=2.0, text="Hello there.")]
    assert (tmp_path / "args.txt").read_text().strip() == "/r/a.m4a|de-DE"
