import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from eeg_music.rl.mrt_replay import BLOCK, BRANCHES, compare, guide, replay, stimulus


class ReplayTests(unittest.TestCase):
    def test_guide_phase(self):
        # Changing subdivision 133 ms after a beat must preserve its tail.
        np.testing.assert_array_equal(guide(20, -1, 0), guide(20, 0))
        self.assertTrue(np.any(guide(8, 1)))
        self.assertFalse(np.any(guide(8, 0)))
        self.assertEqual(
            [stimulus("low", i, 2, 2) for i in range(6)], [0, 0, -1, -1, 0, 0]
        )

    @patch("eeg_music.rl.mrt_replay.initial_state", return_value=0)
    def test_paired_replays(self, _):
        class Model:
            def tokenize_style(self, z):
                return np.rint(100 * z).astype(int)

            def generate(self, conditioning, cfg_scales, frames, state):
                assert frames == 1
                value = sum(conditioning["style"]) + sum(conditioning["audio"]) + state
                return SimpleNamespace(
                    samples=np.full((1920, 2), value / 1000)
                ), state + 1

        class Encoder:
            initial = 0

            def frame(self, x, state):
                return [int(np.any(x))], state + 1

        live = SimpleNamespace(
            model=Model(),
            controller=SimpleNamespace(reset=lambda: None, u=np.zeros(6)),
            embed_style=lambda _: np.eye(6)[0],
            anchor_embs=np.eye(6),
            ROLE_NAMES=["bass+drums+other"],
            INPUT_SPECTROSTREAM=SimpleNamespace(key="audio", rvq_truncation_level=1),
            MUSICCOCA=SimpleNamespace(key="style", rvq_truncation_level=6),
            ROLE=SimpleNamespace(key="role"),
        )
        for group in ("F", "S", "B", "B0"):
            data = {
                b: replay(live, Encoder(), group, b, "test", 0, 5, 10) for b in BRANCHES
            }
            report = compare(data, 5, 10)
            self.assertTrue(report["repeat"]["pcm_identical"])
            self.assertEqual(report["high"]["pcm_identical"], group in ("F", "B0"))
            self.assertEqual(report["high"]["guide_change"] > 0, group == "B")
            self.assertEqual(report["high"]["style_change"] > 0, group == "S")
            self.assertEqual(data["low"][0].shape, (25 * BLOCK, 2))
            data["low"][0][0, 0] += 1
            with self.assertRaisesRegex(RuntimeError, "prefix"):
                compare(data, 5, 10)
