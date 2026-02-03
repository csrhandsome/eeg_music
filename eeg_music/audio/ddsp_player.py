"""DDSP Player for EEG Music System

This module provides a high-level interface for playing DDSP-synthesized notes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pyo

from .ddsp_synth import DDSPSynthesizer, DDSPSynthesizerConfig


@dataclass
class DDSPPlayerConfig:
    """Configuration for DDSP Player"""

    sample_rate: int = 44100  # 改为标准采样率
    buffer_size: int = 512
    num_channels: int = 1

    # DDSP model paths
    violin_ckpt: str = "data/models/violin"
    sax_ckpt: str = "data/models/saxophone"
    flute_ckpt: str = "data/models/flute"
    trumpet_ckpt: str = "data/models/trumpet"


class DDSPLoader:
    """High-level player for DDSP-synthesized audio"""

    def __init__(self, config: Optional[DDSPPlayerConfig] = None):
        self.config = config or DDSPPlayerConfig()

        # Initialize DDSP synthesizer
        # IMPORTANT: Don't pass sample_rate to synthesizer - it uses 16kHz internally
        synth_config = DDSPSynthesizerConfig(
            violin_ckpt=self.config.violin_ckpt,
            sax_ckpt=self.config.sax_ckpt,
            flute_ckpt=self.config.flute_ckpt,
            trumpet_ckpt=self.config.trumpet_ckpt,
            # sample_rate is NOT passed - synthesizer uses 16kHz
        )
        self.synthesizer = DDSPSynthesizer(synth_config)

        # Initialize pyo server with correct output device
        # Try to use pipewire or default device
        self.server = pyo.Server(
            sr=self.config.sample_rate,
            nchnls=self.config.num_channels,
            buffersize=self.config.buffer_size,
            duplex=0,
        )

        # Set output device to pipewire or default (device 6 or 7)
        try:
            self.server.setOutputDevice(6)  # pipewire
        except:
            try:
                self.server.setOutputDevice(7)  # default
            except:
                pass  # Use system default

        self.server.boot()
        self.server.start()

        print(f"DDSPPlayer initialized (sr={self.config.sample_rate}Hz)")

    def play_ddsp_note(
        self,
        freq: float,
        action: np.ndarray,
        duration: float = 1.0,
        wait: bool = True,
    ) -> np.ndarray:
        """Play a DDSP-synthesized note

        Args:
            freq: Frequency in Hz (e.g., 440 for A4)
            action: 6D action array [a0, a1, a2, a3, a4, a5]
                - a0~a3: Timbre weights for Violin/Sax/Flute/Trumpet
                - a4: Articulation (0=plucked, 1=bowed)
                - a5: Vibrato depth (0=straight, 1=heavy vibrato)
            duration: Duration in seconds
            wait: If True, block until playback finishes

        Returns:
            Generated waveform as numpy array
        """
        # Synthesize audio
        waveform = self.synthesizer.synthesize(freq, action, duration)

        # Normalize to [-1, 1] range
        waveform = self._normalize_audio(waveform)

        # Play using pyo
        self._play_waveform(waveform, wait=wait)

        return waveform

    def _normalize_audio(self, waveform: np.ndarray) -> np.ndarray:
        """Normalize audio to [-1, 1] range"""
        max_val = np.abs(waveform).max()
        if max_val > 0:
            waveform = waveform / max_val * 0.9  # Leave some headroom
        return waveform

    def _play_waveform(self, waveform: np.ndarray, wait: bool = True):
        """Play waveform using pyo

        Args:
            waveform: Audio waveform as numpy array
            wait: If True, block until playback finishes
        """
        # Resample if needed
        if len(waveform) > 0:
            # DDSP outputs at 16kHz, need to resample to player sample rate
            import scipy.signal
            original_sr = 16000
            target_sr = self.config.sample_rate

            if original_sr != target_sr:
                # Calculate resampling ratio
                num_samples = int(len(waveform) * target_sr / original_sr)
                waveform = scipy.signal.resample(waveform, num_samples)

        # Create pyo table from waveform
        table = pyo.DataTable(size=len(waveform), init=waveform.tolist())

        # Calculate playback frequency
        # freq = sample_rate / table_size to play the entire table in the correct duration
        playback_freq = self.config.sample_rate / len(waveform)

        # Create table reader
        osc = pyo.Osc(table, freq=playback_freq, mul=0.5)
        osc.out()

        if wait:
            # Wait for playback to finish
            duration = len(waveform) / self.config.sample_rate
            import time
            time.sleep(duration)
            osc.stop()

    def play_note_with_params(
        self,
        freq: float,
        timbre_weights: list[float],
        articulation: float,
        vibrato: float,
        duration: float = 1.0,
        wait: bool = True,
    ) -> np.ndarray:
        """Play a note with explicit parameters (convenience method)

        Args:
            freq: Frequency in Hz
            timbre_weights: List of 4 weights for [Violin, Sax, Flute, Trumpet]
            articulation: Articulation value (0=plucked, 1=bowed)
            vibrato: Vibrato depth (0=straight, 1=heavy)
            duration: Duration in seconds
            wait: If True, block until playback finishes

        Returns:
            Generated waveform
        """
        if len(timbre_weights) != 4:
            raise ValueError("timbre_weights must have 4 elements")

        action = np.array(
            [
                timbre_weights[0],  # a0: Violin weight
                timbre_weights[1],  # a1: Saxophone weight
                timbre_weights[2],  # a2: Flute weight
                timbre_weights[3],  # a3: Trumpet weight
                articulation,  # a4: Articulation
                vibrato,  # a5: Vibrato
            ],
            dtype=np.float32,
        )

        return self.play_ddsp_note(freq, action, duration, wait)

    def close(self):
        """Clean up resources"""
        if hasattr(self, "server"):
            self.server.stop()
            self.server.shutdown()
            print("DDSPPlayer closed")

    def __del__(self):
        """Destructor to ensure cleanup"""
        self.close()


# Convenience function
def create_ddsp_player(
    violin_ckpt: str = "data/models/violin",
    sax_ckpt: str = "data/models/saxophone",
    flute_ckpt: str = "data/models/flute",
    trumpet_ckpt: str = "data/models/trumpet",
    sample_rate: int = 16000,
) -> DDSPLoader:
    """Create a DDSP player with custom settings"""
    config = DDSPPlayerConfig(
        violin_ckpt=violin_ckpt,
        sax_ckpt=sax_ckpt,
        flute_ckpt=flute_ckpt,
        trumpet_ckpt=trumpet_ckpt,
        sample_rate=sample_rate,
    )
    return DDSPLoader(config)
