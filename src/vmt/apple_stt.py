"""Speech to text with Apple's on-device SpeechAnalyzer, via a small Swift helper.

The helper is compiled from `apple_stt.swift` with `swiftc` on first use and
cached under a name that includes the source hash, so a changed source is
rebuilt automatically.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess  # nosec B404 -- fixed argv lists only, never shell=True
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from vmt.voices import Span

SOURCE = Path(__file__).with_name("apple_stt.swift")
MIN_MACOS = 26
FALLBACK_HINT = "use `--engine whisperx` instead"


class AppleSTTError(RuntimeError):
    """The Apple engine is unavailable or failed on a recording."""


def source_hash() -> str:
    return hashlib.sha256(SOURCE.read_bytes()).hexdigest()


def _macos_major() -> int:
    version = platform.mac_ver()[0]
    return int(version.split(".")[0]) if version else 0


def ensure_helper(bin_dir: Path) -> Path:
    """Path to the compiled helper, building it first if needed."""
    if _macos_major() < MIN_MACOS:
        raise AppleSTTError(
            f"the Apple speech engine needs macOS {MIN_MACOS} or later; {FALLBACK_HINT}"
        )
    helper = bin_dir / f"vmt-apple-stt-{source_hash()[:12]}"
    if helper.exists():
        return helper
    swiftc = shutil.which("swiftc")
    if swiftc is None:
        raise AppleSTTError(
            "swiftc not found; install the Xcode command-line tools "
            f"(`xcode-select --install`) or {FALLBACK_HINT}"
        )
    bin_dir.mkdir(parents=True, exist_ok=True)
    tmp = helper.with_name(helper.name + ".tmp")
    result = subprocess.run(  # nosec B603 -- fixed argv: swiftc, repo source file, output path
        [swiftc, "-O", "-parse-as-library", str(SOURCE), "-o", str(tmp)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise AppleSTTError(f"building the Apple speech helper failed:\n{result.stderr}")
    os.replace(tmp, helper)
    return helper


PROGRESS_PREFIX = "vmt-progress "


def transcribe(
    audio_path: Path, locale: str, bin_dir: Path, on_progress: Callable[[float], None] | None = None
) -> list[Span]:
    """Sentences with start/end times, in order, from one recording.

    The helper reports `vmt-progress <fraction>` lines on stderr while it runs;
    those go to `on_progress`. Any other stderr line goes to our stderr (the
    run log). The JSON result goes to a temporary file, so a long transcript
    can never fill a pipe while we are still reading progress.
    """
    helper = ensure_helper(bin_dir)
    other: list[str] = []
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(  # nosec B603 -- fixed argv: our helper, the audio path, a locale
            [str(helper), str(audio_path), locale],
            stdout=out,
            stderr=subprocess.PIPE,
            text=True,
        )
        for line in proc.stderr:
            line = line.rstrip("\n")
            fraction = _progress_value(line)
            if fraction is None:
                other.append(line)
                print(line, file=sys.stderr)
            elif on_progress is not None:
                on_progress(fraction)
        code = proc.wait()
        out.seek(0)
        raw = out.read().decode()
    if code != 0:
        raise AppleSTTError("\n".join(other).strip() or f"helper exited {code}")
    spans = []
    for item in json.loads(raw):
        text = item["text"].strip()
        if text:
            spans.append(Span(start=float(item["start"]), end=float(item["end"]), text=text))
    return spans


def _progress_value(line: str) -> float | None:
    if not line.startswith(PROGRESS_PREFIX):
        return None
    try:
        return float(line[len(PROGRESS_PREFIX):])
    except ValueError:
        return None
