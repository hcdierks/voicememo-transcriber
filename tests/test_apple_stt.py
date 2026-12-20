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


def test_transcribe_parses_helper_json(tmp_path):
    out = json.dumps([{"start": 0.5, "end": 2.0, "text": " Hello there. "}])
    with (
        patch("vmt.apple_stt.ensure_helper", return_value=Path("/bin/helper")),
        patch("vmt.apple_stt.subprocess.run", return_value=_completed(0, stdout=out)) as run,
    ):
        spans = transcribe(Path("/r/a.m4a"), "de-DE", tmp_path)
    assert spans == [Span(start=0.5, end=2.0, text="Hello there.")]
    assert run.call_args.args[0] == ["/bin/helper", "/r/a.m4a", "de-DE"]


def test_transcribe_drops_empty_text(tmp_path):
    out = json.dumps([{"start": 0, "end": 1, "text": "  "}])
    with (
        patch("vmt.apple_stt.ensure_helper", return_value=Path("/bin/helper")),
        patch("vmt.apple_stt.subprocess.run", return_value=_completed(0, stdout=out)),
    ):
        assert transcribe(Path("/r/a.m4a"), "en-US", tmp_path) == []


def test_transcribe_helper_failure_raises_with_its_message(tmp_path):
    with (
        patch("vmt.apple_stt.ensure_helper", return_value=Path("/bin/helper")),
        patch("vmt.apple_stt.subprocess.run",
              return_value=_completed(3, stderr="locale xx-XX is not supported")),
        pytest.raises(AppleSTTError, match="xx-XX"),
    ):
        transcribe(Path("/r/a.m4a"), "xx-XX", tmp_path)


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
