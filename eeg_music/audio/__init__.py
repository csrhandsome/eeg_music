"""Audio module for EEG Music System

This module provides audio synthesis and playback capabilities.
"""

from eeg_music.audio.ddsp_synth import (
    DDSPSynthesizer,
    DDSPSynthesizerConfig,
    create_ddsp_synthesizer,
)
from eeg_music.audio.ddsp_player import DDSPLoader, DDSPPlayerConfig, create_ddsp_player

__all__ = [
    "DDSPSynthesizer",
    "DDSPSynthesizerConfig",
    "create_ddsp_synthesizer",
    "DDSPLoader",
    "DDSPPlayerConfig",
    "create_ddsp_player",
]
