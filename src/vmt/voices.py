"""Turn one voiceprint per sentence into speaker labels.

Used by the Apple engine, which returns sentences but no speakers. Long
sentences give reliable voiceprints, so they alone define the voices; short
ones ("Okay.", "Mm hmm.") are then given to the nearest voice.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vmt.models import Segment
from vmt.speakers import match_speaker

MIN_RELIABLE_SECONDS = 2.0
# Average-linkage cosine distance at which two groups count as different voices.
CLUSTER_DISTANCE = 0.8
# A group must hold at least this share of the reliable sentences, and at least
# MIN_CLUSTER_SIZE of them (relaxed to a quarter of the pool for very short
# recordings), to count as a voice; smaller groups are noise.
MIN_CLUSTER_SHARE = 0.05
MIN_CLUSTER_SIZE = 3


@dataclass(frozen=True)
class Span:
    """A transcribed sentence, before speakers are known."""

    start: float
    end: float
    text: str


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


def cluster_voices(embeddings: np.ndarray, durations: list[float]) -> list[int]:
    """A voice number per sentence, numbered in order of first appearance."""
    n = len(durations)
    if n == 0:
        return []
    if n == 1:
        return [0]
    from scipy.cluster.hierarchy import fcluster, linkage

    unit = _normalize(np.asarray(embeddings, dtype=float))
    reliable = np.array([d >= MIN_RELIABLE_SECONDS for d in durations])
    if reliable.sum() < 2:
        reliable[:] = True
    pool = unit[reliable]

    groups = fcluster(linkage(pool, method="average", metric="cosine"),
                      t=CLUSTER_DISTANCE, criterion="distance")
    ids, counts = np.unique(groups, return_counts=True)
    min_size = max(MIN_CLUSTER_SHARE * len(pool), min(MIN_CLUSTER_SIZE, len(pool) / 4))
    keep = [g for g, c in zip(ids, counts, strict=True) if c >= min_size]
    if not keep:
        keep = [ids[np.argmax(counts)]]
    centroids = _normalize(np.stack([pool[groups == g].mean(axis=0) for g in keep]))

    nearest = (unit @ centroids.T).argmax(axis=1)
    order: dict[int, int] = {}
    for c in nearest:
        order.setdefault(int(c), len(order))
    return [order[int(c)] for c in nearest]


def label_voices(spans: list[Span], embeddings: np.ndarray, registry, threshold: float) -> list[Segment]:
    """Sentences with speaker names: registry matches, else `Speaker N`."""
    labels = cluster_voices(embeddings, [s.end - s.start for s in spans])
    names: dict[int, str] = {}
    alias = 0
    for voice in sorted(set(labels)):
        members = np.asarray(embeddings)[[i for i, v in enumerate(labels) if v == voice]]
        name = match_speaker(members.mean(axis=0), registry, threshold)
        if name is None:
            alias += 1
            name = f"Speaker {alias}"
        names[voice] = name
    return [
        Segment(start=s.start, end=s.end, speaker=names[v], text=s.text)
        for s, v in zip(spans, labels, strict=True)
    ]
