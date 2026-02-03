from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class TransitionRecorder:
    output_dir: Path = Path("data/rl_transitions")
    session_name: str = "default"
    buffer: list[dict[str, Any]] = field(default_factory=list)

    def record(
        self,
        state: list[float] | Any,
        action: list[float] | Any,
        reward: float,
        next_state: list[float] | Any,
        done: bool,
        info: dict[str, Any] | None = None,
    ) -> None:
        item = {
            "state": list(state),
            "action": list(action),
            "reward": float(reward),
            "next_state": list(next_state),
            "done": bool(done),
            "info": info or {},
        }
        self.buffer.append(item)

    def flush_json(self) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self.output_dir / f"transitions_{self.session_name}_{timestamp}.json"
        with path.open("w", encoding="utf-8") as f:
            json.dump(self.buffer, f, ensure_ascii=False, indent=2)
        self.buffer.clear()
        return path

    def flush_csv(self) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self.output_dir / f"transitions_{self.session_name}_{timestamp}.csv"
        if not self.buffer:
            return path
        fieldnames = sorted({key for item in self.buffer for key in item.keys()})
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for item in self.buffer:
                writer.writerow(item)
        self.buffer.clear()
        return path
