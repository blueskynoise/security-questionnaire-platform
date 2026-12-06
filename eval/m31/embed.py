"""Local sentence embeddings for candidate discovery (C and D). Runs on this machine; no API."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np

MODEL = "BAAI/bge-small-en-v1.5"
CACHE = Path(os.environ.get("M31_CACHE", Path(__file__).resolve().parent / ".cache"))


def _key(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()[:24]


def embed(texts: list[str]) -> np.ndarray:
    """L2-normalised embeddings, cached per text on disk (not committed)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    store = CACHE / f"emb-{MODEL.replace('/', '_')}.npz"
    known: dict[str, np.ndarray] = {}
    if store.exists():
        z = np.load(store)
        known = {k: z[k] for k in z.files}
    missing = [t for t in dict.fromkeys(texts) if _key(t) not in known]
    if missing:
        from fastembed import TextEmbedding

        m = TextEmbedding(MODEL)
        for t, v in zip(missing, m.embed(missing, batch_size=64), strict=True):
            known[_key(t)] = np.asarray(v, dtype=np.float32)
        np.savez(store, **known)
    out = np.stack([known[_key(t)] for t in texts]) if texts else np.zeros((0, 384), np.float32)
    out /= np.linalg.norm(out, axis=1, keepdims=True) + 1e-12
    return out


def neighbours(vecs: np.ndarray, k: int, floor: float, block: int = 1024) -> list[tuple[int, int, float]]:
    """Top-k neighbours per row above a cosine floor, as unique (i<j) pairs. Blocked: O(n·block) memory."""
    n = len(vecs)
    pairs: dict[tuple[int, int], float] = {}
    for s in range(0, n, block):
        sims = vecs[s : s + block] @ vecs.T
        for r in range(sims.shape[0]):
            i = s + r
            sims[r, i] = -1.0
            row = sims[r]
            top = np.argpartition(-row, min(k, n - 1))[:k] if n > k else np.arange(n)
            for j in top:
                v = float(row[j])
                if j != i and v >= floor:
                    a, b = (i, int(j)) if i < j else (int(j), i)
                    pairs[(a, b)] = max(v, pairs.get((a, b), -1))
    return sorted(((a, b, v) for (a, b), v in pairs.items()), key=lambda x: -x[2])
