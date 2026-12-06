"""A stand-in embedder: words hashed into a vector, so recall works offline, the same each run."""

import hashlib
import re
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from ito.memory.vectors import dimensions


class WordEmbedder:
    async def embed(self, texts: Sequence[str]) -> NDArray[np.float32]:
        vectors = np.zeros((len(texts), dimensions), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                slot = int(hashlib.blake2s(word.encode(), digest_size=4).hexdigest(), 16)
                vectors[row, slot % dimensions] += 1
        return vectors
