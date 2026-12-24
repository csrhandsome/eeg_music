import tempfile
import unittest
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from eeg_music.rl.analyze_guide import analyze_pair, pulse_strength
from eeg_music.rl.mrt_replay import SR


class GuideAnalysisTest(unittest.TestCase):
    def test_envelope_tracks_subdivision(self):
        t = np.arange(SR * 4) / SR
        tone = np.sin(2 * np.pi * 200 * t)

        def pulse(rate):
            return np.repeat(
                (tone * (1 + np.cos(2 * np.pi * rate * t)))[:, None], 2, axis=1
            )

        self.assertGreater(pulse_strength(pulse(3)), 0.45)
        self.assertLess(pulse_strength(pulse(1.5)), 0.01)

    def test_attribution_requires_audio_and_condition_controls(self):
        with tempfile.TemporaryDirectory() as d:
            fixed, dynamic = Path(d) / "B0", Path(d) / "B"
            base = np.zeros((3 * SR, 2), dtype=np.int16)
            guide = np.zeros((15, 5, 8), dtype=np.int32)
            for folder in fixed, dynamic:
                folder.mkdir()
                for branch in ("neutral", "repeat", "high", "low"):
                    wavfile.write(folder / f"{branch}.wav", SR, base)

            def trace(folder, branch, codes):
                np.savez(folder / f"{branch}.npz", guide=codes, style=[1], cfg=[1])

            trace(fixed, "neutral", guide)
            guide[6, 0, 0] = 1
            for branch in ("high", "low"):
                trace(dynamic, branch, guide)
            result = analyze_pair(dynamic, fixed, 1, 1)
            self.assertEqual(result["high"]["first_guide_s"], 0.2)
            self.assertIsNone(result["high"]["first_pcm_s"])
            base[SR, 1] = 1
            wavfile.write(dynamic / "low.wav", SR, base)
            with self.assertRaisesRegex(ValueError, "before the guide"):
                analyze_pair(dynamic, fixed, 1, 1)
