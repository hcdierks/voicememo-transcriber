from pathlib import Path
from unittest.mock import patch

import numpy as np

from vmt.engines import apple_engine, whisperx_engine
from vmt.voices import Span


class Cfg:
    bin_dir = Path("/tmp/bin")
    hf_token = None
    similarity_threshold = 0.75
    whisper_model = "small"


def test_apple_engine_maps_stages_onto_one_bar():
    seen = []

    def fake_transcribe(path, locale, bin_dir, on_progress):
        on_progress(0.5)
        on_progress(1.0)
        return [Span(0, 3, "a"), Span(3, 6, "b")]

    def fake_embeddings(path, spans, token, on_progress):
        on_progress(0.5)
        on_progress(1.0)
        return np.stack([np.array([1.0, 0.0]), np.array([1.0, 0.0])])

    with (
        patch("vmt.apple_stt.transcribe", side_effect=fake_transcribe),
        patch("vmt.engines.extract_embeddings", side_effect=fake_embeddings),
    ):
        segs = apple_engine(Path("/r/a.m4a"), Cfg(), registry=FakeReg(), locale="en-US",
                            on_progress=seen.append)
    assert seen == [0.4, 0.8, 0.9, 1.0, 1.0]
    assert [s.text for s in segs] == ["a", "b"]


def test_apple_engine_with_nothing_said_finishes_the_bar():
    seen = []
    with patch("vmt.apple_stt.transcribe", return_value=[]):
        assert apple_engine(Path("/r/a.m4a"), Cfg(), FakeReg(), "en-US", seen.append) == []
    assert seen == [1.0]


def test_whisperx_engine_reports_done_only_at_the_end():
    seen = []
    with (
        patch("vmt.transcribe.transcribe_and_diarize", return_value=[]),
    ):
        assert whisperx_engine(Path("/r/a.m4a"), Cfg(), FakeReg(), "en-US", seen.append) == []
    assert seen == [1.0]


class FakeReg:
    def names(self):
        return []

    def embedding_for(self, name):
        return None
