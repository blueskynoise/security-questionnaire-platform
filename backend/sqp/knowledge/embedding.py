"""Local sentence embeddings for semantic retrieval (D5, O5).

The model is two files on disk, run in this process on the CPU. Nothing is sent anywhere, so this is
not a data destination (D27 does not apply), and this module contains no network code. The files are
fetched once, at image build, by `ops/fetch-embedding-model.py`, which pins the revision and hashes
below.

Model: BAAI/bge-small-en-v1.5 (MIT licence), in the quantized ONNX export published as
Qdrant/bge-small-en-v1.5-onnx-Q. 384 dimensions, first-token pooling, unit length.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

Vectors = NDArray[np.float32]

REPOSITORY = "Qdrant/bge-small-en-v1.5-onnx-Q"
REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
FILES = {
    "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}
# Stored with every vector. Vectors from another model or revision are never compared with these.
MODEL_ID = f"bge-small-en-v1.5-onnx-q@{REVISION[:8]}"
DIMENSIONS = 384
# The model was trained with this instruction on the question side only.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
MAX_TOKENS = 512
BATCH = 32


class EmbeddingUnavailable(Exception):
    pass


class Embedder(Protocol):
    model_id: str
    dimensions: int

    def embed(self, texts: Sequence[str], *, query: bool = False) -> Vectors:
        """One unit-length row per text."""
        ...


def verify_files(path: str | Path) -> Path:
    """The model directory, after checking that both files are exactly the pinned ones."""
    root = Path(path)
    for name, expected in FILES.items():
        file = root / name
        if not file.is_file():
            raise EmbeddingUnavailable(f"embedding model file is missing: {file}")
        digest = hashlib.sha256()
        with file.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise EmbeddingUnavailable(f"embedding model file does not match the pinned hash: {file}")
    return root


class OnnxEmbedder:
    model_id = MODEL_ID
    dimensions = DIMENSIONS

    def __init__(self, path: str | Path, threads: int = 2) -> None:
        self._root = verify_files(path)
        self._threads = threads
        self._lock = threading.Lock()
        self._session: Any = None
        self._tokenizer: Any = None

    def _load(self) -> None:
        # Imported here so a deployment with the feature off never loads the runtime.
        import onnxruntime as ort  # type: ignore[import-untyped]
        from tokenizers import Padding, Tokenizer, Truncation

        with self._lock:
            if self._session is not None:
                return
            tokenizer = Tokenizer.from_file(str(self._root / "tokenizer.json"))
            tokenizer.truncation = Truncation(max_length=MAX_TOKENS)
            tokenizer.padding = Padding(pad_id=0, pad_token="[PAD]")  # noqa: S106 (a vocabulary entry)
            options = ort.SessionOptions()
            options.intra_op_num_threads = self._threads
            options.inter_op_num_threads = 1
            self._tokenizer = tokenizer.compile()
            self._session = ort.InferenceSession(
                str(self._root / "model_optimized.onnx"), options, providers=["CPUExecutionProvider"]
            )

    def embed(self, texts: Sequence[str], *, query: bool = False) -> Vectors:
        if not texts:
            return np.zeros((0, DIMENSIONS), dtype=np.float32)
        self._load()
        prepared = [(QUERY_PREFIX + t) if query else t for t in texts]
        out: list[Vectors] = []
        for start in range(0, len(prepared), BATCH):
            encoded = self._tokenizer.encode_batch(prepared[start : start + BATCH])
            ids = np.array([e.ids for e in encoded], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            (hidden,) = self._session.run(
                None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
            )
            first = np.asarray(hidden)[:, 0].astype(np.float32)
            out.append(first / np.maximum(np.linalg.norm(first, axis=1, keepdims=True), 1e-12))
        return np.concatenate(out)
