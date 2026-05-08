from __future__ import annotations

from dataclasses import dataclass, field
import random
from typing import Any

import numpy as np


@dataclass
class SequenceBuffer:
    capacity: int = 10_000
    data: list[dict[str, Any]] = field(default_factory=list)

    def add(self, transition: dict[str, Any]) -> None:
        if len(self.data) >= self.capacity:
            self.data.pop(0)
        self.data.append(transition)

    def sample_sequences(self, seq_len: int, batch_size: int) -> dict[str, np.ndarray]:
        if len(self.data) < seq_len:
            raise ValueError("Not enough data to sample sequences")

        sequences = []
        for _ in range(batch_size):
            start = random.randint(0, len(self.data) - seq_len)
            sequences.append(self.data[start : start + seq_len])

        def stack(key: str) -> np.ndarray:
            return np.asarray([[step[key] for step in seq] for seq in sequences])

        return {
            "obs": stack("state"),
            "act": stack("action"),
            "rew": stack("reward"),
            "obs_next": stack("next_state"),
            "done": stack("done"),
        }
