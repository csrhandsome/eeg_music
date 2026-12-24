"""Height-zone hover-sustain controller with hysteresis, debounce, and dropout grace."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Literal

EventKind = Literal["none", "note_on", "note_change", "note_off"]

DEFAULT_PENTATONIC_NOTES: tuple[tuple[str, int, float], ...] = (
    ("C4", 60, 261.63),
    ("D4", 62, 293.66),
    ("E4", 64, 329.63),
    ("G4", 67, 392.00),
    ("A4", 69, 440.00),
)

_DISTANCE_RE = re.compile(
    r"\bDistance\s*[:=]\s*([+-]?\d+(?:\.\d+)?)\s*(?:cm)?(?=$|[\s,;)\]])",
    re.IGNORECASE,
)


def parse_distance_line(line: str) -> float | None:
    """Parse sensor distance in cm from serial lines.

    Supports formats such as:
    - ``Distance: 34.79 cm, ...``
    - ``Distance=34cm``
    - ``Distance=Invalid`` -> ``None``
    Rejects non-finite, negative, malformed, or wrong-unit lines.
    """
    if not isinstance(line, str):
        return None
    stripped = line.strip()
    if not stripped:
        return None
    match = _DISTANCE_RE.search(stripped)
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0.0:
        return None
    return value


@dataclass(frozen=True)
class HeightZoneConfig:
    min_cm: float = 5.0
    max_cm: float = 45.0
    notes: tuple[tuple[str, int, float], ...] = DEFAULT_PENTATONIC_NOTES
    hysteresis_frac: float = 0.18
    debounce_ms: float = 40.0
    dropout_grace_ms: float = 140.0
    exit_grace_ms: float = 80.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.min_cm) or not math.isfinite(self.max_cm):
            raise ValueError("min_cm and max_cm must be finite")
        if self.max_cm <= self.min_cm:
            raise ValueError("max_cm must be greater than min_cm")
        if not self.notes:
            raise ValueError("notes must be non-empty")
        if self.hysteresis_frac < 0.0 or self.hysteresis_frac >= 0.5:
            raise ValueError("hysteresis_frac must be in [0.0, 0.5)")
        for field_name in ("debounce_ms", "dropout_grace_ms", "exit_grace_ms"):
            if getattr(self, field_name) < 0.0:
                raise ValueError(f"{field_name} must be non-negative")


@dataclass(frozen=True)
class NoteEvent:
    kind: EventKind
    note: str | None
    midi: int | None
    freq_hz: float | None
    zone_index: int | None
    distance_cm: float | None
    timestamp_s: float


class HeightZoneController:
    """Maps continuous hand height (cm) to hover-sustain note events."""

    def __init__(self, config: HeightZoneConfig | None = None) -> None:
        self.config = config if config is not None else HeightZoneConfig()
        self._active_zone: int | None = None
        self._pending_zone: int | None = None
        self._pending_since_s: float | None = None
        self._dropout_since_s: float | None = None
        self._exit_since_s: float | None = None

    @property
    def zone_width_cm(self) -> float:
        return (self.config.max_cm - self.config.min_cm) / len(self.config.notes)

    @property
    def active_zone(self) -> int | None:
        return self._active_zone

    @property
    def active_note(self) -> str | None:
        if self._active_zone is None:
            return None
        return self.config.notes[self._active_zone][0]

    def calibrate(self, min_cm: float, max_cm: float) -> None:
        self.config = HeightZoneConfig(
            min_cm=float(min_cm),
            max_cm=float(max_cm),
            notes=self.config.notes,
            hysteresis_frac=self.config.hysteresis_frac,
            debounce_ms=self.config.debounce_ms,
            dropout_grace_ms=self.config.dropout_grace_ms,
            exit_grace_ms=self.config.exit_grace_ms,
        )
        self._pending_zone = None
        self._pending_since_s = None
        self._dropout_since_s = None
        self._exit_since_s = None
        if self._active_zone is not None and self._active_zone >= len(self.config.notes):
            self._active_zone = len(self.config.notes) - 1

    def reset(self) -> None:
        self._active_zone = None
        self._pending_zone = None
        self._pending_since_s = None
        self._dropout_since_s = None
        self._exit_since_s = None

    def zone_bounds(self, zone_index: int) -> tuple[float, float]:
        width = self.zone_width_cm
        low = self.config.min_cm + zone_index * width
        high = self.config.min_cm + (zone_index + 1) * width
        return low, high

    def zone_boundaries(self) -> list[float]:
        width = self.zone_width_cm
        return [self.config.min_cm + i * width for i in range(1, len(self.config.notes))]

    def _raw_zone(self, distance_cm: float) -> int:
        n = len(self.config.notes)
        idx = int((distance_cm - self.config.min_cm) / self.zone_width_cm)
        return max(0, min(n - 1, idx))

    def _event(
        self,
        kind: EventKind,
        zone_index: int | None,
        distance_cm: float | None,
        timestamp_s: float,
    ) -> NoteEvent:
        if zone_index is None:
            return NoteEvent(
                kind=kind,
                note=None,
                midi=None,
                freq_hz=None,
                zone_index=None,
                distance_cm=distance_cm,
                timestamp_s=timestamp_s,
            )
        note_name, midi, freq_hz = self.config.notes[zone_index]
        return NoteEvent(
            kind=kind,
            note=note_name,
            midi=midi,
            freq_hz=freq_hz,
            zone_index=zone_index,
            distance_cm=distance_cm,
            timestamp_s=timestamp_s,
        )

    def _clear_pending(self) -> None:
        self._pending_zone = None
        self._pending_since_s = None

    def update(self, distance_cm: float | None, timestamp_s: float) -> NoteEvent:
        t = float(timestamp_s)

        # 1. Invalid / missing sensor reading (dropout grace)
        if distance_cm is None or not math.isfinite(distance_cm) or distance_cm < 0.0:
            self._clear_pending()
            self._exit_since_s = None
            if self._active_zone is None:
                return self._event("none", None, None, t)
            if self._dropout_since_s is None:
                self._dropout_since_s = t
            elapsed_ms = (t - self._dropout_since_s) * 1000.0
            if elapsed_ms > self.config.dropout_grace_ms + 1e-6:
                prev = self._active_zone
                self._active_zone = None
                self._dropout_since_s = None
                return self._event("note_off", prev, None, t)
            return self._event("none", self._active_zone, None, t)

        d = float(distance_cm)
        self._dropout_since_s = None

        # 2. Valid reading outside calibrated range (exit grace)
        if d < self.config.min_cm or d > self.config.max_cm:
            self._clear_pending()
            if self._active_zone is None:
                return self._event("none", None, d, t)
            if self._exit_since_s is None:
                self._exit_since_s = t
            elapsed_ms = (t - self._exit_since_s) * 1000.0
            if elapsed_ms > self.config.exit_grace_ms + 1e-6:
                prev = self._active_zone
                self._active_zone = None
                self._exit_since_s = None
                return self._event("note_off", prev, d, t)
            return self._event("none", self._active_zone, d, t)

        # 3. Valid in-range reading
        self._exit_since_s = None
        raw = self._raw_zone(d)

        # Immediate hover-sustain onset when entering from silence
        if self._active_zone is None:
            self._active_zone = raw
            self._clear_pending()
            return self._event("note_on", raw, d, t)

        # Hysteresis around current zone boundaries
        active = self._active_zone
        low, high = self.zone_bounds(active)
        margin = self.config.hysteresis_frac * self.zone_width_cm

        if d > high + margin:
            candidate = max(active + 1, raw)
        elif d < low - margin:
            candidate = min(active - 1, raw)
        else:
            candidate = active

        if candidate == active:
            self._clear_pending()
            return self._event("none", active, d, t)

        # Debounce candidate zone change
        if self._pending_zone != candidate:
            self._pending_zone = candidate
            self._pending_since_s = t
            return self._event("none", active, d, t)

        assert self._pending_since_s is not None
        if (t - self._pending_since_s) * 1000.0 >= self.config.debounce_ms:
            self._active_zone = candidate
            self._clear_pending()
            return self._event("note_change", candidate, d, t)

        return self._event("none", active, d, t)
