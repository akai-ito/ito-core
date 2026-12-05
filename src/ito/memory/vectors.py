import asyncio
import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

model_name = "BAAI/bge-small-en-v1.5"
dimensions = 384
# Why: pages are cut into passages about this long, so a match points at what it matched.
passage_words = 160


class Embedder(Protocol):
    async def embed(self, texts: Sequence[str]) -> NDArray[np.float32]: ...


# Why: a small ONNX model on the CPU, no torch, so recall understands meaning on any server.
class FastEmbedder:
    def __init__(self, cache: Path) -> None:
        self._cache = cache
        self._model: object | None = None
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="ito-embed")

    def _embed(self, texts: list[str]) -> NDArray[np.float32]:
        from fastembed import TextEmbedding

        if not isinstance(self._model, TextEmbedding):
            self._cache.mkdir(parents=True, exist_ok=True)
            self._model = TextEmbedding(model_name, cache_dir=str(self._cache))
        model = self._model
        return np.array(list(model.embed(texts)), dtype=np.float32)

    async def embed(self, texts: Sequence[str]) -> NDArray[np.float32]:
        if not texts:
            return np.zeros((0, dimensions), dtype=np.float32)
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._thread, self._embed, list(texts))


def passages(markdown: str) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", markdown) if p.strip()]
    found: list[str] = []
    current: list[str] = []
    count = 0
    for paragraph in paragraphs:
        words = len(paragraph.split())
        if current and count + words > passage_words:
            found.append("\n\n".join(current))
            current, count = [], 0
        current.append(paragraph)
        count += words
    if current:
        found.append("\n\n".join(current))
    return found


def normalised(vectors: NDArray[np.float32]) -> NDArray[np.float32]:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1
    return vectors / norms
