from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NoteMap:
    """数字简谱到频率的映射。"""

    name: str
    mapping: dict[int, float]

    def freq(self, degree: int) -> float:
        return self.mapping[degree]


@dataclass(frozen=True)
class MelodyStep:
    """一个旋律步进：数字简谱 + 时值。"""

    degree: int
    duration: float


@dataclass(frozen=True)
class Melody:
    """依赖 NoteMap 的旋律。"""

    name: str
    notes: NoteMap
    steps: tuple[MelodyStep, ...]

    def scaled_duration(self, scale: float, name: str | None = None) -> "Melody":
        return Melody(
            name=name or self.name,
            notes=self.notes,
            steps=tuple(
                MelodyStep(degree=step.degree, duration=step.duration * scale)
                for step in self.steps
            ),
        )


@dataclass(frozen=True)
class FrequencyStep:
    """直接频率定义的旋律步进。"""

    freq: float
    duration: float


@dataclass(frozen=True)
class FrequencyMelody:
    """直接使用频率的旋律。"""

    name: str
    steps: tuple[FrequencyStep, ...]


TWINKLE_NOTES_C_MAJOR = NoteMap(
    name="twinkle_c_major",
    mapping={
        1: 261.63,  # C4
        2: 293.66,  # D4
        3: 329.63,  # E4
        4: 349.23,  # F4
        5: 392.00,  # G4
        6: 440.00,  # A4
        7: 493.88,  # B4
        8: 523.25,  # C5
    },
)

TWINKLE_MELODY = Melody(
    name="twinkle",
    notes=TWINKLE_NOTES_C_MAJOR,
    steps=(
        MelodyStep(1, 0.5),
        MelodyStep(1, 0.5),
        MelodyStep(5, 0.5),
        MelodyStep(5, 0.5),
        MelodyStep(6, 0.5),
        MelodyStep(6, 0.5),
        MelodyStep(5, 1.0),
        MelodyStep(4, 0.5),
        MelodyStep(4, 0.5),
        MelodyStep(3, 0.5),
        MelodyStep(3, 0.5),
        MelodyStep(2, 0.5),
        MelodyStep(2, 0.5),
        MelodyStep(1, 1.0),
        MelodyStep(5, 0.5),
        MelodyStep(5, 0.5),
        MelodyStep(4, 0.5),
        MelodyStep(4, 0.5),
        MelodyStep(3, 0.5),
        MelodyStep(3, 0.5),
        MelodyStep(2, 1.0),
        MelodyStep(5, 0.5),
        MelodyStep(5, 0.5),
        MelodyStep(4, 0.5),
        MelodyStep(4, 0.5),
        MelodyStep(3, 0.5),
        MelodyStep(3, 0.5),
        MelodyStep(2, 1.0),
        MelodyStep(1, 0.5),
        MelodyStep(1, 0.5),
        MelodyStep(5, 0.5),
        MelodyStep(5, 0.5),
        MelodyStep(6, 0.5),
        MelodyStep(6, 0.5),
        MelodyStep(5, 1.0),
        MelodyStep(4, 0.5),
        MelodyStep(4, 0.5),
        MelodyStep(3, 0.5),
        MelodyStep(3, 0.5),
        MelodyStep(2, 0.5),
        MelodyStep(2, 0.5),
        MelodyStep(1, 1.0),
    ),
)

TWINKLE_MELODY_SLOW = TWINKLE_MELODY.scaled_duration(
    1.4, name="twinkle_slow"
)

ASCENDING_C_MAJOR_MELODY = FrequencyMelody(
    name="ascending_c_major",
    steps=(
        FrequencyStep(261.63, 0.5),  # C4
        FrequencyStep(293.66, 0.5),  # D4
        FrequencyStep(329.63, 0.5),  # E4
        FrequencyStep(349.23, 0.5),  # F4
        FrequencyStep(392.00, 0.5),  # G4
        FrequencyStep(440.00, 0.5),  # A4
        FrequencyStep(493.88, 0.5),  # B4
        FrequencyStep(523.25, 1.0),  # C5
    ),
)

__all__ = [
    "NoteMap",
    "MelodyStep",
    "Melody",
    "FrequencyStep",
    "FrequencyMelody",
    "TWINKLE_NOTES_C_MAJOR",
    "TWINKLE_MELODY",
    "TWINKLE_MELODY_SLOW",
    "ASCENDING_C_MAJOR_MELODY",
]
