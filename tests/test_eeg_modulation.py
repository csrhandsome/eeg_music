"""Offline unit tests for EEG-to-accompaniment modulation and acoustic profiling."""

from __future__ import annotations

import unittest

import numpy as np

from eeg_music.hybrid.eeg_modulation import (
    EEG_PRESETS,
    EegSignal,
    compute_accompaniment_acoustic_profile,
    compute_eeg_arousal,
    resolve_eeg_modulation,
    resolve_header_eeg_modulation,
)


class EegModulationTests(unittest.TestCase):
    def test_manual_beat_keeps_priority(self):
        for preset in ("calm", "focus", "neutral"):
            result = resolve_header_eeg_modulation({
                "prompt": "4/4, 98 BPM, no drums", "conducting": True,
                "eeg_preset": preset, "role": "bass+other",
            })
            self.assertIn("98 BPM", result.effective_prompt)
            self.assertNotIn("slow", result.effective_prompt)
            self.assertNotIn("driving drums", result.effective_prompt)
            self.assertNotIn("drums", result.role)
        original = resolve_header_eeg_modulation({"eeg_preset": "focus"})
        self.assertIn("drums", original.role)

    def test_calm_neutral_focus_produce_distinct_accompaniment_configs(self) -> None:
        calm = resolve_eeg_modulation(EEG_PRESETS["calm"])
        neutral = resolve_eeg_modulation(EEG_PRESETS["neutral"])
        focus = resolve_eeg_modulation(EEG_PRESETS["focus"])

        self.assertEqual(calm.regime, "calm")
        self.assertEqual(neutral.regime, "neutral")
        self.assertEqual(focus.regime, "focus")
        self.assertTrue(calm.eeg_valid and neutral.eeg_valid and focus.eeg_valid)

        self.assertLess(calm.arousal, -0.5)
        self.assertAlmostEqual(neutral.arousal, 0.0, places=4)
        self.assertGreater(focus.arousal, 0.5)

        # Calm is sparser/softer with no drums; Focus adds full rhythm section & higher gain
        self.assertEqual(calm.role, "other")
        self.assertEqual(focus.role, "bass+drums+other")
        self.assertLess(calm.ai_gain, neutral.ai_gain)
        self.assertLess(neutral.ai_gain, focus.ai_gain)
        self.assertGreater(calm.duck_db, neutral.duck_db)
        self.assertGreater(neutral.duck_db, focus.duck_db)
        self.assertNotEqual(calm.effective_prompt, focus.effective_prompt)

    def test_poor_signal_strictly_gates_out_noisy_eeg(self) -> None:
        neutral = resolve_eeg_modulation(EEG_PRESETS["neutral"])
        poor = resolve_eeg_modulation(EEG_PRESETS["poor_signal"])

        self.assertEqual(poor.regime, "poor_signal_fallback")
        self.assertFalse(poor.eeg_valid)
        self.assertEqual(poor.arousal, 0.0)
        self.assertEqual(poor.effective_prompt, neutral.effective_prompt)
        self.assertEqual(poor.role, neutral.role)
        self.assertEqual(poor.ai_gain, neutral.ai_gain)
        self.assertEqual(poor.duck_db, neutral.duck_db)

    def test_header_resolution_preserves_backwards_compatibility(self) -> None:
        self.assertIsNone(resolve_header_eeg_modulation({"prompt": "ambient"}))
        self.assertIsNone(resolve_header_eeg_modulation({"eeg_preset": "off"}))
        self.assertIsNone(
            resolve_header_eeg_modulation({"eeg_enabled": False, "eeg_preset": "focus"})
        )

        res_preset = resolve_header_eeg_modulation({"eeg_preset": "calm"})
        self.assertIsNotNone(res_preset)
        assert res_preset is not None
        self.assertEqual(res_preset.regime, "calm")

        res_dict = resolve_header_eeg_modulation(
            {
                "eeg": {
                    "attention": 90,
                    "meditation": 15,
                    "bands": {"lowAlpha": 500, "highAlpha": 500, "lowBeta": 3000, "highBeta": 2000},
                    "poorSignal": 0,
                }
            }
        )
        self.assertIsNotNone(res_dict)
        assert res_dict is not None
        self.assertEqual(res_dict.regime, "focus")

        with self.assertRaises(ValueError):
            resolve_header_eeg_modulation({"eeg_preset": "nonexistent_preset"})

    def test_nonfinite_eeg_fails_safe(self) -> None:
        arousal, valid = compute_eeg_arousal(EegSignal(attention=float("nan")))
        self.assertFalse(valid)
        self.assertEqual(arousal, 0.0)

    def test_acoustic_profile_distinguishes_pad_from_percussive_signal(self) -> None:
        sr = 48000
        t = np.arange(sr * 3, dtype=np.float32) / sr
        pad = 0.08 * np.sin(2 * np.pi * 220 * t)
        # Pulsed bright signal
        pulse_env = (np.sin(2 * np.pi * 3.0 * t) > 0.6).astype(np.float32)
        bright_pulse = pulse_env * (
            0.18 * np.sin(2 * np.pi * 440 * t) + 0.12 * np.sin(2 * np.pi * 2600 * t)
        )
        prof_pad = compute_accompaniment_acoustic_profile(pad, sample_rate=sr)
        prof_pulse = compute_accompaniment_acoustic_profile(bright_pulse, sample_rate=sr)

        self.assertGreater(prof_pulse["onset_hz"], prof_pad["onset_hz"])
        self.assertGreater(prof_pulse["spectral_centroid_hz"], prof_pad["spectral_centroid_hz"])
        self.assertGreater(prof_pulse["rms_cv"], prof_pad["rms_cv"])


if __name__ == "__main__":
    unittest.main()
