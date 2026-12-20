from pathlib import Path

import numpy as np

from vmt.speakers import SpeakerRegistry
from vmt.voices import Span, cluster_voices, label_voices

A = np.array([1.0, 0.0, 0.0])
B = np.array([0.0, 1.0, 0.0])


def noisy(v, seed):
    rng = np.random.default_rng(seed)
    return v + rng.normal(0, 0.05, size=3)


def spans(*durations):
    out, t = [], 0.0
    for i, d in enumerate(durations):
        out.append(Span(start=t, end=t + d, text=f"s{i}"))
        t += d
    return out


def test_two_voices_are_separated_and_short_sentences_join_nearest():
    durs = [3, 3, 3, 3, 3, 3, 0.6, 0.6]
    embs = np.stack([noisy(A, 1), noisy(B, 2), noisy(A, 3), noisy(B, 4), noisy(A, 5), noisy(B, 6),
                     noisy(B, 7), noisy(A, 8)])
    assert cluster_voices(embs, [float(d) for d in durs]) == [0, 1, 0, 1, 0, 1, 1, 0]


def test_cluster_ids_follow_order_of_first_appearance():
    embs = np.stack([noisy(B, 1), noisy(A, 2), noisy(B, 3), noisy(A, 4), noisy(B, 5), noisy(A, 6)])
    assert cluster_voices(embs, [3.0] * 6) == [0, 1, 0, 1, 0, 1]


def test_tiny_outlier_cluster_is_folded_into_a_real_voice():
    embs = np.stack([noisy(A, i) for i in range(6)] + [noisy(B, i) for i in range(6)]
                    + [np.array([0.0, 0.0, 1.0])])
    labels = cluster_voices(embs, [3.0] * 13)
    assert set(labels) == {0, 1}


def test_when_too_few_long_sentences_all_sentences_are_clustered():
    embs = np.stack([noisy(A, 1), noisy(B, 2), noisy(A, 3), noisy(B, 4)])
    assert cluster_voices(embs, [3.0, 1.0, 1.0, 1.0]) == [0, 1, 0, 1]


def test_single_sentence_is_one_voice():
    assert cluster_voices(np.stack([A]), [0.4]) == [0]


def test_no_sentences_gives_no_labels():
    assert cluster_voices(np.zeros((0, 3)), []) == []


def _registry(tmp_path: Path) -> SpeakerRegistry:
    return SpeakerRegistry(tmp_path / "registry.json", tmp_path / "embeddings")


def test_label_voices_uses_registry_names_and_aliases(tmp_path):
    registry = _registry(tmp_path)
    registry.enroll("Henner", A)
    s = spans(3, 3, 3, 3, 3, 3)
    embs = np.stack([noisy(B, 1), noisy(A, 2), noisy(B, 3), noisy(A, 4), noisy(B, 5), noisy(A, 6)])
    segs = label_voices(s, embs, registry, threshold=0.75)
    assert [x.speaker for x in segs] == ["Speaker 1", "Henner"] * 3
    assert [(x.start, x.end, x.text) for x in segs] == [(p.start, p.end, p.text) for p in s]


def test_label_voices_unknown_voices_get_numbered_aliases(tmp_path):
    s = spans(3, 3, 3, 3)
    embs = np.stack([noisy(A, 1), noisy(B, 2), noisy(A, 3), noisy(B, 4)])
    segs = label_voices(s, embs, _registry(tmp_path), threshold=0.75)
    assert [x.speaker for x in segs] == ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"]


def test_label_voices_with_nothing_said(tmp_path):
    assert label_voices([], np.zeros((0, 3)), _registry(tmp_path), threshold=0.75) == []
