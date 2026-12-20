from __future__ import annotations

import subprocess  # nosec B404 -- used only with fixed argv lists below, never shell=True or untrusted strings
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import typer

from vmt.config import load_config
from vmt.discovery import Recording, find_recordings, hash_file, is_valid_recording_id
from vmt.engines import apple_engine, whisperx_engine
from vmt.manifest import Manifest
from vmt.output import read_transcript, rewrite_transcript, write_transcript
from vmt.progress import format_duration, output_to_log, run_batch
from vmt.review import apply_rename_and_enroll, list_aliases, sample_line
from vmt.speakers import SpeakerRegistry
from vmt.webserver import HEALTHZ_BODY

app = typer.Typer(help="Local transcription and speaker diarization for Voice Memos.")
speakers_app = typer.Typer(help="Manage the known-speaker registry.")
app.add_typer(speakers_app, name="speakers")


def _mtime_iso(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat()


@app.command()
def scan() -> None:
    """List Voice Memos recordings that haven't been processed yet."""
    config = load_config()
    manifest = Manifest(config.manifest_path)
    unprocessed = [
        r for r in find_recordings(config.recordings_dir) if not manifest.is_processed(r.recording_id)
    ]

    if not unprocessed:
        typer.echo("No new recordings.")
        return
    for rec in unprocessed:
        typer.echo(f"{rec.recording_id[:12]}  {rec.filename}")


ENGINES = {"apple": apple_engine, "whisperx": whisperx_engine}


@app.command()
def process(
    file: Path = typer.Option(  # noqa: B008 -- required pattern for Typer options
        None, "--file", help="Process a single recording instead of all new ones."
    ),
    engine: str = typer.Option(
        "apple", "--engine", help="apple (fast, on-device, macOS 26+) or whisperx (slow)."
    ),
    locale: str = typer.Option(
        None, "--locale", help="Speech locale for the apple engine, e.g. en-US or de-DE."
    ),
) -> None:
    """Transcribe, diarize, and identify speakers in unprocessed recordings.

    The terminal shows one line per recording; everything else goes to a log
    file under data/logs/.
    """
    if engine not in ENGINES:
        typer.echo(f"Unknown engine {engine!r}; choose from: {', '.join(ENGINES)}", err=True)
        raise typer.Exit(code=2)
    config = load_config()
    manifest = Manifest(config.manifest_path)
    registry = SpeakerRegistry(config.registry_path, config.embeddings_dir)

    if file is not None:
        targets = [Recording(recording_id=hash_file(file), path=file)]
    else:
        targets = [
            r
            for r in find_recordings(config.recordings_dir)
            if not manifest.is_processed(r.recording_id)
        ]

    if not targets:
        typer.echo("No new recordings.")
        return

    run_engine = ENGINES[engine]
    speech_locale = locale or config.locale

    def process_one(rec: Recording, on_progress) -> None:
        print(f"=== {rec.filename} ({rec.recording_id})", flush=True)
        segments = run_engine(rec.path, config, registry, speech_locale, on_progress)
        json_path, md_path = write_transcript(
            recording_id=rec.recording_id,
            source_file=rec.filename,
            recorded_at=_mtime_iso(rec.path),
            segments=segments,
            transcripts_dir=config.transcripts_dir,
        )
        manifest.mark_processed(rec.recording_id, rec.path, json_path, md_path)
        print(f"    -> {md_path}", flush=True)

    log_path = config.logs_dir / f"process-{datetime.now().astimezone().strftime('%Y%m%d-%H%M%S')}.log"
    typer.echo(f"{len(targets)} recordings to process ({engine} engine). Log: {log_path}")
    started = time.monotonic()
    with output_to_log(log_path) as terminal:
        failed = run_batch(targets, lambda r: r.path.stem, process_one, terminal)
    done = len(targets) - len(failed)
    typer.echo(
        f"Finished: {done} done, {len(failed)} failed in {format_duration(time.monotonic() - started)}."
    )
    if failed:
        raise typer.Exit(code=1)


@app.command()
def review(
    recording_id: str,
    alias: str = typer.Option(
        None, "--alias", help="Alias to rename, e.g. 'Speaker 1'. Requires --name; skips the interactive prompt."
    ),
    name: str = typer.Option(
        None, "--name", help="Real name to assign to --alias. Requires --alias."
    ),
) -> None:
    """Rename Speaker N aliases to real names for one recording.

    Interactive by default (prompts for each unlabeled alias). Pass both
    --alias and --name to rename a single alias non-interactively instead,
    e.g. for scripting: `vmt review <id> --alias "Speaker 1" --name Jane`.
    """
    if not is_valid_recording_id(recording_id):
        typer.echo(f"Malformed recording_id: {recording_id!r}", err=True)
        raise typer.Exit(code=1)

    config = load_config()
    json_path = config.transcripts_dir / f"{recording_id}.json"
    md_path = config.transcripts_dir / f"{recording_id}.md"
    if not json_path.exists():
        typer.echo(f"No transcript found for {recording_id}.", err=True)
        raise typer.Exit(code=1)

    transcript = read_transcript(json_path)
    registry = SpeakerRegistry(config.registry_path, config.embeddings_dir)
    aliases = list_aliases(transcript)

    if alias is not None or name is not None:
        if alias is None or name is None:
            typer.echo("--alias and --name must be given together.", err=True)
            raise typer.Exit(code=1)
        if alias not in aliases:
            typer.echo(f"{alias} is not an unlabeled speaker in this transcript.", err=True)
            raise typer.Exit(code=1)
        transcript = apply_rename_and_enroll(config, transcript, alias, name, registry)
        rewrite_transcript(json_path, md_path, transcript)
        typer.echo(f"Saved {alias} -> {name}")
        return

    if not aliases:
        typer.echo("No unlabeled speakers in this transcript.")
        return

    for alias_ in aliases:
        example = sample_line(transcript, alias_) or ""
        typer.echo(f'\n{alias_}: "{example[:120]}"')
        new_name = typer.prompt(f"Name for {alias_} (blank to skip)", default="", show_default=False)
        if not new_name:
            continue
        transcript = apply_rename_and_enroll(config, transcript, alias_, new_name, registry)
        rewrite_transcript(json_path, md_path, transcript)
        typer.echo(f"Saved {alias_} -> {new_name}")


def _server_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(  # nosec B310 -- fixed http://127.0.0.1 scheme+host, only the local port varies
            f"http://127.0.0.1:{port}/healthz", timeout=0.5
        ) as resp:
            return resp.status == 200 and resp.read() == HEALTHZ_BODY
    except OSError:
        return False


def _ensure_viewer_server(port: int) -> None:
    if _server_healthy(port):
        return
    subprocess.Popen(  # nosec B603 -- fixed argv (sys.executable + literal module name), no shell, no untrusted input
        [sys.executable, "-m", "vmt.webserver", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(50):
        if _server_healthy(port):
            return
        time.sleep(0.1)
    typer.echo(f"Viewer server did not come up on port {port}.", err=True)
    raise typer.Exit(code=1)


@app.command()
def view(recording_id: str) -> None:
    """Open an interactive HTML viewer: audio synced to the transcript, color-coded
    by speaker, click any line to jump playback there. Rename an unlabeled speaker
    right in the page -- it writes straight to the speaker registry, same as
    `vmt review`, so there's nothing separate to keep in sync."""
    if not is_valid_recording_id(recording_id):
        typer.echo(f"Malformed recording_id: {recording_id!r}", err=True)
        raise typer.Exit(code=1)

    config = load_config()
    json_path = config.transcripts_dir / f"{recording_id}.json"
    if not json_path.exists():
        typer.echo(f"No transcript found for {recording_id}.", err=True)
        raise typer.Exit(code=1)

    _ensure_viewer_server(config.viewer_port)
    url = f"http://127.0.0.1:{config.viewer_port}/view/{recording_id}"
    typer.echo(url)
    subprocess.run(["open", url], check=False)  # nosec B603 B607 -- fixed argv, `open` is the macOS system utility


@speakers_app.command("list")
def speakers_list() -> None:
    """List known (named) speakers in the registry."""
    config = load_config()
    registry = SpeakerRegistry(config.registry_path, config.embeddings_dir)
    names = registry.names()
    if not names:
        typer.echo("No known speakers yet.")
        return
    for name in names:
        typer.echo(name)


@speakers_app.command("rename")
def speakers_rename(old_name: str, new_name: str) -> None:
    """Rename a known speaker in the registry."""
    config = load_config()
    registry = SpeakerRegistry(config.registry_path, config.embeddings_dir)
    registry.rename(old_name, new_name)
    typer.echo(f"Renamed {old_name} -> {new_name}")


@speakers_app.command("merge")
def speakers_merge(source_name: str, into_name: str) -> None:
    """Merge two registry entries discovered to be the same person."""
    config = load_config()
    registry = SpeakerRegistry(config.registry_path, config.embeddings_dir)
    registry.merge(source_name, into_name)
    typer.echo(f"Merged {source_name} into {into_name}")


if __name__ == "__main__":
    app()
