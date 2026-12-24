"""Hybrid generative air instrument (Stage 1: local solo path)."""

from .height_controller import (
    HeightZoneConfig,
    HeightZoneController,
    NoteEvent,
    parse_distance_line,
)
from .lead_sampler import (
    LocalLeadSampler,
    LoopedSample,
    estimate_f0_hz,
    freq_to_midi,
    level_sustain_envelope,
    load_wav_float32,
    measure_harmonic_balance,
    midi_to_freq,
    midi_to_note_name,
    note_name_to_midi,
    resample_audio,
    resample_to_ratio,
)

__all__ = [
    "HeightZoneConfig",
    "HeightZoneController",
    "LocalLeadSampler",
    "LoopedSample",
    "NoteEvent",
    "estimate_f0_hz",
    "freq_to_midi",
    "level_sustain_envelope",
    "load_wav_float32",
    "measure_harmonic_balance",
    "midi_to_freq",
    "midi_to_note_name",
    "note_name_to_midi",
    "parse_distance_line",
    "resample_audio",
    "resample_to_ratio",
]
