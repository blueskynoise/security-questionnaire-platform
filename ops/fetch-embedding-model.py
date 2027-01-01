#!/usr/bin/env python3
"""Download the local embedding model for semantic retrieval (D5, O5) into a directory.

    python3 ops/fetch-embedding-model.py /app/models/bge-small-en-v1.5

Run at image build, never by the application: the running product contains no code that downloads
anything. The revision and the SHA-256 of each file are pinned here and must equal the ones in
`backend/sqp/knowledge/embedding.py` (a test compares them); a file that does not match is discarded.
A file that is already present and correct is not fetched again.

Model: BAAI/bge-small-en-v1.5, MIT licence, in the quantized ONNX export published as
Qdrant/bge-small-en-v1.5-onnx-Q. Standard library only.
"""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
from pathlib import Path

REPOSITORY = "Qdrant/bge-small-en-v1.5-onnx-Q"
REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
FILES = {
    "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}
LIMIT = 200 * 1024 * 1024


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(name: str, expected: str, root: Path) -> None:
    target = root / name
    if target.is_file() and sha256(target) == expected:
        print(f"present: {name}")
        return
    url = f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{name}"
    partial = root / f".{name}.partial"
    digest, size = hashlib.sha256(), 0
    with urllib.request.urlopen(url, timeout=120) as response, partial.open("wb") as out:  # noqa: S310
        for block in iter(lambda: response.read(1 << 20), b""):
            size += len(block)
            if size > LIMIT:
                partial.unlink(missing_ok=True)
                raise SystemExit(f"refused: {name} is larger than expected")
            digest.update(block)
            out.write(block)
    if digest.hexdigest() != expected:
        partial.unlink(missing_ok=True)
        raise SystemExit(f"refused: {name} does not match the pinned SHA-256")
    os.replace(partial, target)
    print(f"fetched: {name} ({size} bytes)")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    root = Path(argv[1])
    root.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        fetch(name, expected, root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
