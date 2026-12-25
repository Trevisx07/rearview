"""Turns rules into unit vectors."""

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, TypeAlias

import numpy as np
from numpy.typing import NDArray

Matrix: TypeAlias = NDArray[np.float32]


class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> Matrix:
        """Return one L2-normalised row per text."""
        ...


class FastEmbedEmbedder:
    """bge-small on the CPU. The model is loaded on first use, so a cached run never needs it."""

    model = "BAAI/bge-small-en-v1.5"
    dimension = 384

    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir

    def embed(self, texts: Sequence[str]) -> Matrix:
        # Hugging Face reads this once, on import. Without it, logs land in the user's home folder.
        os.environ["HF_HOME"] = str(self._cache_dir)
        from fastembed import TextEmbedding  # noqa: PLC0415

        embedding = TextEmbedding(self.model, cache_dir=str(self._cache_dir))
        matrix = np.asarray(list(embedding.embed(list(texts))), dtype=np.float32)
        normalised: Matrix = matrix / np.linalg.norm(matrix, axis=1, keepdims=True)
        return normalised
