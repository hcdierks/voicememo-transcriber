"""Speech engines for `vmt process`: each turns one recording into labelled segments."""

from __future__ import annotations

from pathlib import Path

from vmt.config import Config
from vmt.models import Segment
from vmt.speakers import SpeakerRegistry, extract_embedding, extract_embeddings, resolve_speakers


def apple_engine(path: Path, config: Config, registry: SpeakerRegistry, locale: str) -> list[Segment]:
    """Apple on-device speech to text, then one voiceprint per sentence, clustered."""
    from vmt.apple_stt import transcribe
    from vmt.voices import label_voices

    spans = transcribe(path, locale, config.bin_dir)
    if not spans:
        return []
    embeddings = extract_embeddings(path, [(s.start, s.end) for s in spans], config.hf_token)
    return label_voices(spans, embeddings, registry, config.similarity_threshold)


def whisperx_engine(path: Path, config: Config, registry: SpeakerRegistry, locale: str) -> list[Segment]:
    """The original pipeline: whisperx + pyannote diarization on the CPU (slow).

    `locale` is not used: whisperx detects the language itself (see #52).
    """
    from vmt.transcribe import transcribe_and_diarize

    raw_segments = transcribe_and_diarize(path, config.whisper_model, config.hf_token)
    embeddings_by_local_speaker = {}
    for local_speaker in {s.local_speaker for s in raw_segments}:
        longest = max(
            (s for s in raw_segments if s.local_speaker == local_speaker),
            key=lambda s: s.end - s.start,
        )
        embeddings_by_local_speaker[local_speaker] = extract_embedding(
            path, longest.start, longest.end, config.hf_token
        )
    return resolve_speakers(
        raw_segments, embeddings_by_local_speaker, registry, config.similarity_threshold
    )
