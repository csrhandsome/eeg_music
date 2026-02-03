"""DDSP Synthesizer for EEG Music System

This module implements a DDSP-based audio synthesizer that:
1. Loads 4 DDSP models (Violin, Saxophone, Flute, Trumpet)
2. Generates control curves (F0 and Loudness) from 6D action
3. Performs 4-model decoding and parameter morphing
4. Outputs waveform for playback

Action space (6D):
- a0~a3: Timbre weights for 4 models (will be softmax normalized)
- a4: Articulation (0=plucked, 1=bowed)
- a5: Vibrato depth (0=straight, 1=heavy vibrato)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import tensorflow as tf


@dataclass
class DDSPSynthesizerConfig:
    """Configuration for DDSP Synthesizer"""

    violin_ckpt: str = "data/models/violin"
    sax_ckpt: str = "data/models/saxophone"
    flute_ckpt: str = "data/models/flute"
    trumpet_ckpt: str = "data/models/trumpet"

    sample_rate: int = 16000  # DDSP 模型训练时的采样率，不要改！
    n_frames: int = 250  # ~1 second at 250 fps
    frame_rate: int = 250

    # Vibrato parameters
    vibrato_rate: float = 5.0  # Hz
    max_vibrato_depth: float = 0.5  # semitones

    # Loudness curve parameters
    pluck_attack_frames: int = 5
    pluck_decay_rate: float = 0.05
    bow_attack_frames: int = 30
    bow_sustain_level: float = 0.8


class DDSPSynthesizer:
    """DDSP-based audio synthesizer with 4-model parameter morphing"""

    def __init__(self, config: Optional[DDSPSynthesizerConfig] = None):
        self.config = config or DDSPSynthesizerConfig()

        # Enable GPU if available
        self._setup_gpu()

        # Load 4 DDSP models
        print("Loading DDSP models...")
        self.models = {
            'violin': self._load_model(self.config.violin_ckpt),
            'saxophone': self._load_model(self.config.sax_ckpt),
            'flute': self._load_model(self.config.flute_ckpt),
            'trumpet': self._load_model(self.config.trumpet_ckpt),
        }
        print("DDSP models loaded successfully")

        # Store model configuration for synthesis
        import gin
        self.time_steps_train = gin.query_parameter('F0LoudnessPreprocessor.time_steps')
        self.n_samples_train = gin.query_parameter('Harmonic.n_samples')
        self.hop_size = int(self.n_samples_train / self.time_steps_train)
        print(f"Model config: time_steps={self.time_steps_train}, n_samples={self.n_samples_train}, hop_size={self.hop_size}")

    def _setup_gpu(self):
        """Setup GPU for TensorFlow"""
        gpus = tf.config.list_physical_devices('GPU')
        if gpus:
            try:
                # Enable memory growth to avoid OOM
                for gpu in gpus:
                    tf.config.experimental.set_memory_growth(gpu, True)
                print(f"✅ GPU 已启用: {len(gpus)} 个 GPU 可用")
            except RuntimeError as e:
                print(f"⚠️  GPU 设置失败: {e}")
        else:
            print("ℹ️  未检测到 GPU，使用 CPU")

    def _load_model(self, ckpt_path: str):
        """Load a DDSP model checkpoint"""
        import ddsp
        import ddsp.training
        import gin

        path = Path(ckpt_path)
        if not path.exists():
            raise FileNotFoundError(f"DDSP checkpoint not found: {path}")

        # Load gin config
        gin_file = path / "operative_config-0.gin"
        if not gin_file.exists():
            raise FileNotFoundError(f"Gin config not found: {gin_file}")

        # Parse gin config with skip_unknown to ignore dataset-specific configs
        # IMPORTANT: Clear config before loading to prevent conflicts between models
        with gin.unlock_config():
            gin.clear_config()  # ← 清除之前的配置
            gin.parse_config_file(str(gin_file), skip_unknown=True)

        # Query model's trained configuration
        time_steps_train = gin.query_parameter('F0LoudnessPreprocessor.time_steps')
        n_samples_train = gin.query_parameter('Harmonic.n_samples')

        print(f"  Model trained with: time_steps={time_steps_train}, n_samples={n_samples_train}")

        # Build model from gin config
        model = ddsp.training.models.Autoencoder()

        # Find checkpoint file
        ckpt_files = list(path.glob("ckpt-*.index"))
        if not ckpt_files:
            raise FileNotFoundError(f"No checkpoint files found in {path}")

        # Get the checkpoint prefix (without .index or .data extension)
        ckpt_file = ckpt_files[0]
        ckpt_prefix = str(ckpt_file).replace(".index", "")

        # Restore checkpoint
        model.restore(ckpt_prefix)

        # CRITICAL: Build the model by running a forward pass with dummy data
        # This is required for TensorFlow to properly initialize the computation graph
        print(f"  Building model with dummy forward pass...")
        dummy_features = self._create_dummy_features(time_steps_train, n_samples_train)
        _ = model(dummy_features, training=False)
        print(f"  Model built successfully")

        return model

    def _create_dummy_features(self, time_steps: int, n_samples: int):
        """Create dummy audio features for model building

        Args:
            time_steps: Number of time steps for control signals
            n_samples: Number of audio samples

        Returns:
            Dictionary of dummy features
        """
        return {
            'f0_hz': np.ones((1, time_steps, 1), dtype=np.float32) * 440.0,
            'loudness_db': np.ones((1, time_steps, 1), dtype=np.float32) * -20.0,
            'f0_confidence': np.ones((1, time_steps, 1), dtype=np.float32),
            'audio': np.zeros((1, n_samples), dtype=np.float32),
        }

    def _prepare_audio_features(
        self,
        f0_hz: np.ndarray,
        loudness_db: np.ndarray,
        time_steps: int,
        n_samples: int,
    ):
        """Prepare complete audio features dict for model inference

        Args:
            f0_hz: F0 curve, shape (time_steps,) or (1, time_steps, 1)
            loudness_db: Loudness curve, shape (time_steps,) or (1, time_steps, 1)
            time_steps: Number of time steps
            n_samples: Number of audio samples

        Returns:
            Dictionary with all required features
        """
        # Ensure correct shape: (1, time_steps, 1)
        if f0_hz.ndim == 1:
            f0_hz = f0_hz.reshape(1, -1, 1)
        elif f0_hz.ndim == 2:
            f0_hz = f0_hz.reshape(1, -1, 1)

        if loudness_db.ndim == 1:
            loudness_db = loudness_db.reshape(1, -1, 1)
        elif loudness_db.ndim == 2:
            loudness_db = loudness_db.reshape(1, -1, 1)

        # Trim to exact time_steps
        f0_hz = f0_hz[:, :time_steps, :]
        loudness_db = loudness_db[:, :time_steps, :]

        return {
            'f0_hz': f0_hz.astype(np.float32),
            'loudness_db': loudness_db.astype(np.float32),
            'f0_confidence': np.ones((1, time_steps, 1), dtype=np.float32),
            'audio': np.zeros((1, n_samples), dtype=np.float32),
        }

    def synthesize(
        self,
        freq: float,
        action: np.ndarray,
        duration: float = 1.0,
    ) -> np.ndarray:
        """Synthesize audio from frequency and action parameters

        Args:
            freq: Base frequency in Hz (e.g., 440 for A4)
            action: 6D action array [a0, a1, a2, a3, a4, a5]
                - a0~a3: Timbre weights (will be softmax normalized)
                - a4: Articulation (0=plucked, 1=bowed)
                - a5: Vibrato depth (0=straight, 1=heavy vibrato)
            duration: Duration in seconds

        Returns:
            Waveform as numpy array
        """
        import gin

        # Ensure action is numpy array
        action = np.array(action, dtype=np.float32)
        if action.shape != (6,):
            raise ValueError(f"Action must be 6D, got shape {action.shape}")

        # Calculate required time steps and samples based on duration
        # DDSP uses 16kHz sample rate internally
        n_samples = int(duration * 16000)
        time_steps = int(n_samples / self.hop_size)
        n_samples = time_steps * self.hop_size  # Align to hop_size

        # Update gin config for this synthesis
        with gin.unlock_config():
            gin.parse_config([
                f'Harmonic.n_samples = {n_samples}',
                f'FilteredNoise.n_samples = {n_samples}',
                f'F0LoudnessPreprocessor.time_steps = {time_steps}',
                'oscillator_bank.use_angular_cumsum = True',  # Prevent cumsum errors
            ])

        # 1. Generate control curves
        f0_curve = self._build_f0_curve(freq, action[5], time_steps)
        loudness_curve = self._build_loudness_curve(action[4], time_steps)

        # 2. Prepare audio features
        audio_features = self._prepare_audio_features(
            f0_curve, loudness_curve, time_steps, n_samples
        )

        # 3. Run inference on all 4 models
        outputs_list = []
        for model_name in ['violin', 'saxophone', 'flute', 'trumpet']:
            model = self.models[model_name]
            outputs = model(audio_features, training=False)
            outputs_list.append(outputs)

        # 4. Compute timbre weights using softmax
        weights = self._softmax(action[:4])

        # 5. Morph outputs from 4 models
        morphed_outputs = self._morph_model_outputs(outputs_list, weights)

        # 6. Synthesize final audio from morphed outputs
        waveform = self._synthesize_from_outputs(morphed_outputs, self.models['violin'])

        return waveform

    def _build_f0_curve(
        self,
        base_freq: float,
        vibrato_depth: float,
        time_steps: int
    ) -> np.ndarray:
        """Build F0 curve with vibrato

        Args:
            base_freq: Base frequency in Hz
            vibrato_depth: Vibrato depth (0-1), controls amplitude
            time_steps: Number of time steps

        Returns:
            F0 curve in Hz, shape (time_steps,)
        """
        # Calculate duration from time_steps
        duration = time_steps * self.hop_size / 16000.0  # DDSP uses 16kHz

        # Time array
        t = np.linspace(0, duration, time_steps)

        # Vibrato modulation in semitones
        vibrato_semitones = (
            vibrato_depth *
            self.config.max_vibrato_depth *
            np.sin(2 * np.pi * self.config.vibrato_rate * t)
        )

        # Convert to frequency
        f0 = base_freq * (2 ** (vibrato_semitones / 12.0))

        return f0.astype(np.float32)

    def _build_loudness_curve(
        self,
        articulation: float,
        time_steps: int
    ) -> np.ndarray:
        """Build loudness curve based on articulation

        Args:
            articulation: 0=plucked (fast attack + decay), 1=bowed (slow attack + sustain)
            time_steps: Number of time steps

        Returns:
            Loudness curve in dB, shape (time_steps,)
        """
        # Calculate duration from time_steps
        duration = time_steps * self.hop_size / 16000.0

        # Time array
        t = np.linspace(0, duration, time_steps)

        # Interpolate between plucked and bowed envelopes
        # Plucked: fast attack (5ms) + exponential decay
        attack_time_pluck = 0.005
        decay_rate_pluck = 3.0

        # Bowed: slow attack (50ms) + sustain
        attack_time_bow = 0.05
        sustain_level_bow = 0.8

        # Build plucked envelope
        attack_pluck = np.minimum(t / attack_time_pluck, 1.0)
        decay_pluck = np.exp(-decay_rate_pluck * np.maximum(t - attack_time_pluck, 0))
        envelope_pluck = attack_pluck * decay_pluck

        # Build bowed envelope
        attack_bow = np.minimum(t / attack_time_bow, 1.0)
        envelope_bow = attack_bow * sustain_level_bow + (1 - attack_bow) * attack_bow

        # Interpolate
        envelope = (1 - articulation) * envelope_pluck + articulation * envelope_bow

        # Convert to dB (range: -60 to -10 dB)
        loudness_db = 20 * np.log10(np.maximum(envelope, 1e-5))
        loudness_db = np.clip(loudness_db, -60, -10)

        return loudness_db.astype(np.float32)

    def _morph_model_outputs(
        self,
        outputs_list: list,
        weights: np.ndarray
    ) -> dict:
        """Morph outputs from 4 models using weights

        Args:
            outputs_list: List of 4 model outputs (dicts)
            weights: Softmax weights, shape (4,)

        Returns:
            Morphed output dict
        """
        # Extract the processor_group inputs from each model's output
        # DDSP model outputs contain keys like 'amps', 'harmonic_distribution', 'noise_magnitudes'

        morphed = {}

        # Get all keys from first output
        first_output = outputs_list[0]

        for key in first_output.keys():
            # Skip non-tensor keys
            if not hasattr(first_output[key], 'numpy'):
                morphed[key] = first_output[key]
                continue

            # Morph this parameter across all 4 models
            values = [output[key] for output in outputs_list]

            # Weighted sum
            morphed_value = sum(w * v for w, v in zip(weights, values))
            morphed[key] = morphed_value

        return morphed

    def _synthesize_from_outputs(self, outputs: dict, reference_model) -> np.ndarray:
        """Synthesize audio from model outputs

        Args:
            outputs: Model outputs (morphed or single model)
            reference_model: A reference model to use for synthesis

        Returns:
            Waveform as numpy array
        """
        # Use the model's get_audio_from_outputs method
        audio = reference_model.get_audio_from_outputs(outputs)

        # Convert to numpy and squeeze
        if hasattr(audio, 'numpy'):
            audio = audio.numpy()

        # Remove batch dimension
        if audio.ndim > 1:
            audio = audio.squeeze()

        return audio.astype(np.float32)

    @staticmethod
    def _softmax(x: np.ndarray) -> np.ndarray:
        """Compute softmax of array"""
        exp_x = np.exp(x - np.max(x))  # Subtract max for numerical stability
        return exp_x / exp_x.sum()


# Convenience function
def create_ddsp_synthesizer(
    violin_ckpt: str = "data/models/violin",
    sax_ckpt: str = "data/models/saxophone",
    flute_ckpt: str = "data/models/flute",
    trumpet_ckpt: str = "data/models/trumpet",
) -> DDSPSynthesizer:
    """Create a DDSP synthesizer with custom checkpoint paths"""
    config = DDSPSynthesizerConfig(
        violin_ckpt=violin_ckpt,
        sax_ckpt=sax_ckpt,
        flute_ckpt=flute_ckpt,
        trumpet_ckpt=trumpet_ckpt,
    )
    return DDSPSynthesizer(config)
