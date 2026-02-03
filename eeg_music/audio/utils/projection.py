from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np


@dataclass
class LatentProjector:
    latent_dim: int = 128
    action_dim: int = 2
    matrix: np.ndarray | None = None
    seed: int | None = None

    def __post_init__(self) -> None:
        if self.matrix is None:
            rng = np.random.default_rng(self.seed)
            self.matrix = rng.standard_normal((self.latent_dim, self.action_dim)).astype(
                np.float32
            )

    def project(self, xy: Iterable[float]) -> np.ndarray:
        vec = np.asarray(xy, dtype=np.float32).reshape(self.action_dim)
        return self.matrix @ vec

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(path, self.matrix)

    @classmethod
    def load(cls, path: str | Path) -> "LatentProjector":
        matrix = np.load(path)
        latent_dim, action_dim = matrix.shape
        return cls(latent_dim=latent_dim, action_dim=action_dim, matrix=matrix)
