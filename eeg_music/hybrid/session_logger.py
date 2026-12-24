"""Synchronized 3-stem WAV + structured JSONL session logger."""

from __future__ import annotations

import json
import time
import wave
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

import numpy as np

EEG_BAND_KEYS: tuple[str, ...] = (
    "delta",
    "theta",
    "lowAlpha",
    "highAlpha",
    "lowBeta",
    "highBeta",
    "lowGamma",
    "midGamma",
)


def _to_pcm16_bytes(audio: np.ndarray) -> tuple[bytes, int]:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.repeat(arr[:, None], 2, axis=1)
    elif arr.ndim == 2 and arr.shape[1] == 1:
        arr = np.repeat(arr, 2, axis=1)
    elif arr.ndim == 2 and arr.shape[1] >= 2:
        arr = arr[:, :2]
    else:
        raise ValueError(f"Expected 1D or 2D audio array, got shape {arr.shape}")
    pcm = np.round(np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2")
    return pcm.tobytes(), int(arr.shape[0])


class SessionLogger:
    """Records sample-aligned WAV stems and timestamp-separated JSONL events."""

    def __init__(self, session_dir: str | Path, sample_rate: int = 48000) -> None:
        self.session_dir = Path(session_dir)
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.sample_rate = int(sample_rate)

        self._paths = {
            "user_lead": self.session_dir / "user_lead.wav",
            "ai_backing": self.session_dir / "ai_backing.wav",
            "mix": self.session_dir / "mix.wav",
            "events": self.session_dir / "events.jsonl",
            "manifest": self.session_dir / "session_manifest.json",
        }

        self._wavs: dict[str, wave.Wave_write] = {}
        for key in ("user_lead", "ai_backing", "mix"):
            wf = wave.open(str(self._paths[key]), "wb")
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            self._wavs[key] = wf

        self._stem_samples: dict[str, int] = {
            "user_lead": 0,
            "ai_backing": 0,
            "mix": 0,
        }
        self._events_fp = self._paths["events"].open("w", encoding="utf-8")
        self._event_counts: dict[str, int] = {}
        self._closed = False
        self._t_start = time.time()

    def __enter__(self) -> "SessionLogger":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.finalize()

    def _write_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._closed:
            raise RuntimeError("SessionLogger already finalized")
        record = {"type": event_type, **payload}
        self._events_fp.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._event_counts[event_type] = self._event_counts.get(event_type, 0) + 1

    def log_audio_block(
        self,
        user_lead: np.ndarray,
        ai_backing: np.ndarray,
        mix: np.ndarray,
    ) -> tuple[int, int]:
        if self._closed:
            raise RuntimeError("SessionLogger already finalized")
        b_lead, n_lead = _to_pcm16_bytes(user_lead)
        b_ai, n_ai = _to_pcm16_bytes(ai_backing)
        b_mix, n_mix = _to_pcm16_bytes(mix)
        if not (n_lead == n_ai == n_mix):
            raise ValueError(
                f"Stem block length mismatch: lead={n_lead}, ai={n_ai}, mix={n_mix}"
            )
        start = self._stem_samples["user_lead"]
        self._wavs["user_lead"].writeframesraw(b_lead)
        self._wavs["ai_backing"].writeframesraw(b_ai)
        self._wavs["mix"].writeframesraw(b_mix)
        self._stem_samples["user_lead"] += n_lead
        self._stem_samples["ai_backing"] += n_ai
        self._stem_samples["mix"] += n_mix
        return start, start + n_lead

    def log_eeg(
        self,
        bands: dict[str, float],
        attention: float,
        meditation: float,
        poor_signal: int,
        t_capture: float,
        **extra: Any,
    ) -> None:
        normalized_bands = {k: float(bands.get(k, 0.0)) for k in EEG_BAND_KEYS}
        self._write_event(
            "eeg",
            {
                "bands": normalized_bands,
                "attention": float(attention),
                "meditation": float(meditation),
                "poorSignal": int(poor_signal),
                "t_capture": float(t_capture),
                **extra,
            },
        )

    def log_height(
        self,
        raw_distance_cm: float | None,
        valid: bool,
        zone_index: int | None,
        t_capture: float,
        **extra: Any,
    ) -> None:
        self._write_event(
            "height",
            {
                "raw_distance_cm": None if raw_distance_cm is None else float(raw_distance_cm),
                "valid": bool(valid),
                "zone_index": None if zone_index is None else int(zone_index),
                "t_capture": float(t_capture),
                **extra,
            },
        )

    def log_note(
        self,
        event: Any,
        t_capture: float | None = None,
        t_play: float | None = None,
    ) -> None:
        data = asdict(event) if is_dataclass(event) else dict(event)
        tc = float(t_capture if t_capture is not None else data.get("timestamp_s", time.time()))
        tp = float(t_play if t_play is not None else tc)
        self._write_event(
            "note",
            {
                **data,
                "t_capture": tc,
                "t_play": tp,
            },
        )

    def log_ai_chunk(
        self,
        chunk_index: int,
        connected: bool,
        underrun: bool,
        t_capture: float,
        t_generate_start: float | None,
        t_generate_end: float | None,
        t_play: float,
        ai_rms: float,
        lead_rms: float,
        duck_gain_db: float,
        **extra: Any,
    ) -> None:
        self._write_event(
            "ai_chunk",
            {
                "chunk_index": int(chunk_index),
                "connected": bool(connected),
                "underrun": bool(underrun),
                "t_capture": float(t_capture),
                "t_generate_start": None if t_generate_start is None else float(t_generate_start),
                "t_generate_end": None if t_generate_end is None else float(t_generate_end),
                "t_play": float(t_play),
                "ai_rms": round(float(ai_rms), 6),
                "lead_rms": round(float(lead_rms), 6),
                "duck_gain_db": round(float(duck_gain_db), 3),
                **extra,
            },
        )

    def log_policy(
        self,
        action_id: int | str,
        action_params: dict[str, Any],
        action_prob: float,
        all_probs: list[float] | dict[str, float],
        obs_summary: dict[str, Any],
        t_decision: float,
        t_play: float,
        **extra: Any,
    ) -> None:
        self._write_event(
            "policy",
            {
                "action_id": action_id,
                "action_params": action_params,
                "action_prob": float(action_prob),
                "all_probs": all_probs,
                "obs_summary": obs_summary,
                "t_decision": float(t_decision),
                "t_play": float(t_play),
                **extra,
            },
        )

    def log_rating(
        self,
        segment_start_s: float,
        segment_end_s: float,
        enjoyment: float,
        control: float,
        collaboration: float,
        notes: str = "",
        t_rated: float | None = None,
    ) -> None:
        self._write_event(
            "rating",
            {
                "segment_start_s": float(segment_start_s),
                "segment_end_s": float(segment_end_s),
                "enjoyment": float(enjoyment),
                "control": float(control),
                "collaboration": float(collaboration),
                "notes": str(notes),
                "t_rated": float(t_rated if t_rated is not None else time.time()),
            },
        )

    def finalize(self) -> dict[str, Any]:
        if self._closed:
            return json.loads(self._paths["manifest"].read_text())
        self._closed = True
        for wf in self._wavs.values():
            wf.close()
        self._events_fp.flush()
        self._events_fp.close()

        counts = list(self._stem_samples.values())
        stems_aligned = len(set(counts)) == 1
        sample_count = counts[0] if counts else 0

        manifest = {
            "session_dir": str(self.session_dir),
            "sample_rate": self.sample_rate,
            "stem_samples": dict(self._stem_samples),
            "duration_s": round(sample_count / float(self.sample_rate), 4),
            "stems_aligned": stems_aligned,
            "event_counts": dict(self._event_counts),
            "t_start": self._t_start,
            "t_end": time.time(),
            "files": {k: str(v) for k, v in self._paths.items()},
        }
        self._paths["manifest"].write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
        )
        return manifest
