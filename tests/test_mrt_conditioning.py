import unittest

import numpy as np

from eeg_music.rl.envs.latent_steering_env import (
    LatentSteeringConfig,
    LatentSteeringEnv,
)
from eeg_music.rl.envs.steering_control import (
    apply_steering_action,
    compute_target_weights,
    normalize_vec,
)


class ConditioningTest(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.anchors = np.stack(
            [normalize_vec(row) for row in rng.normal(size=(6, 16))]
        )
        self.prompt = normalize_vec(rng.normal(size=16))
        self.cfg = LatentSteeringConfig(step_eta=0.15, prompt_blend=0.37)
        self.env = LatentSteeringEnv(config=self.cfg, anchor_embeddings=self.anchors)

    def test_zero_actions_isolate_eeg_from_text(self):
        def trajectory(attention):
            self.env.reset(seed=7, options={"prompt_emb": self.prompt})
            rows = []
            for t in range(12):
                a = attention if 3 <= t < 9 else 50
                self.env.observe_replay(a, 100 - a)
                _, _, _, _, info = self.env.step(np.zeros(8))
                rows.append(info)
            return rows

        high, low = trajectory(80), trajectory(20)
        self.assertGreater(np.linalg.norm(high[4]["target"] - low[4]["target"]), 0.1)
        for h, l in zip(high, low, strict=True):
            np.testing.assert_array_equal(h["z"], l["z"])

    def test_non_anchor_prompt_and_actions(self):
        self.env.reset(seed=1, options={"prompt_emb": self.prompt})
        u = np.zeros(6, dtype=np.float32)
        previous = None
        for i, action in enumerate(np.random.default_rng(31).uniform(-1, 1, (30, 8))):
            att = 20 if i < 10 else 80
            obs = self.env.observe_replay(att, 100 - att)
            goal = compute_target_weights(
                2 * (self.anchors @ self.prompt), att, 100 - att, 6
            )
            np.testing.assert_allclose(obs[12:18], goal)
            result = apply_steering_action(
                u,
                action,
                self.anchors,
                self.cfg,
                prompt_emb=self.prompt,
                prev_p=previous,
            )
            _, _, _, _, info = self.env.step(action)
            np.testing.assert_array_equal(info["z"], result.z_curr)
            self.assertEqual(info["audio_cfg"], result.audio_cfg)
            self.assertEqual(info["musiccoca_cfg"], result.musiccoca_cfg)
            u, previous = result.u_next, result.p_curr

    def test_default_training_prompt_is_a_fixed_anchor(self):
        self.env.reset(seed=42)
        zs = [self.env.step(np.zeros(8))[4]["z"] for _ in range(16)]
        expected = [
            apply_steering_action(
                np.zeros(6), np.zeros(8), self.anchors, self.cfg, prompt_emb=p
            ).z_curr
            for p in self.anchors
        ]
        self.assertTrue(any(np.allclose(zs[0], z) for z in expected))
        np.testing.assert_allclose(zs, np.broadcast_to(zs[0], (16, 16)), atol=1e-6)

    def test_invalid_prompt_rejected(self):
        for invalid in (np.zeros(16), np.ones(12), np.full(16, np.nan)):
            with self.assertRaises(ValueError):
                self.env.reset(options={"prompt_emb": invalid})
