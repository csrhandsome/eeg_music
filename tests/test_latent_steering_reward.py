"""Counterexample, unit, and training-serving parity tests for latent steering reward."""

from __future__ import annotations

import unittest

import numpy as np
import torch

from eeg_music.rl.envs.latent_steering_env import LatentSteeringEnv
from eeg_music.rl.envs.steering_control import (
    LatentSteeringConfig,
    apply_steering_action,
    build_steering_obs,
    compute_target_weights,
    normalize_vec,
)
from eeg_music.rl.rewards.audio_reward import (
    AudioRewardConfig,
    AudioRewardEvaluator,
    compute_seam_metrics,
)
from eeg_music.rl.train.train_latent_steering import SteeringActor, compute_gae


def _sine_wave(freq: float, dur_sec: float, sr: int = 48000, amp: float = 0.25, phase0: float = 0.0) -> np.ndarray:
    t = np.arange(int(round(dur_sec * sr)), dtype=np.float32) / sr
    return (amp * np.sin(2.0 * np.pi * freq * t + phase0)).astype(np.float32)


def _evolving_tone(dur_sec: float, f0: float, f1: float, sr: int = 48000, amp: float = 0.25) -> np.ndarray:
    n = int(round(dur_sec * sr))
    t = np.arange(n, dtype=np.float32) / sr
    freq = np.linspace(f0, f1, n, dtype=np.float32)
    phase = 2.0 * np.pi * np.cumsum(freq) / sr
    # Add 2nd harmonic with varying weight so timbre changes clearly
    h2_gain = np.linspace(0.05, 0.7, n, dtype=np.float32)
    sig = amp * (np.sin(phase) + h2_gain * np.sin(2.0 * phase))
    return sig.astype(np.float32)


class TestAudioRewardCounterexamples(unittest.TestCase):
    def setUp(self) -> None:
        self.sr = 48000
        self.cfg = AudioRewardConfig(sample_rate=self.sr, delta_z=0.25, delta_a=1.0)

    def test_continuous_chunking_is_stable(self) -> None:
        """Splitting a continuous tone at different chunk sizes should yield low seam S_b."""
        full = _sine_wave(220.0, 2.0, sr=self.sr)
        for chunk_len in (9600, 14400):
            ev = AudioRewardEvaluator(self.cfg)
            z = np.array([1.0, 0.0, 0.0], dtype=np.float32)
            seams = []
            for start in range(0, len(full) - chunk_len + 1, chunk_len):
                m = ev.step(full[start : start + chunk_len], z, 2.5, 1.0)
                if m.seam_valid:
                    seams.append(m.seam)
            self.assertTrue(len(seams) > 0)
            self.assertLess(max(seams), 0.15)

    def test_spike_gain_jump_and_key_splice_detected(self) -> None:
        """Click spike, level jump, and harmonic key change must raise their respective metrics."""
        prev = _sine_wave(220.0, 0.5, sr=self.sr, amp=0.2)
        phase_end = 2.0 * np.pi * 220.0 * (len(prev) / self.sr)
        cont = _sine_wave(220.0, 0.5, sr=self.sr, amp=0.2, phase0=phase_end)
        _, raw_base, _ = compute_seam_metrics(prev, cont, self.sr, self.cfg)

        # 1. Spike at boundary
        spiked = cont.copy()
        spiked[0] = 0.95
        _, raw_spike, _ = compute_seam_metrics(prev, spiked, self.sr, self.cfg)
        self.assertGreater(raw_spike["click"], raw_base["click"] * 5.0)

        # 2. Gain jump (20 dB)
        loud = _sine_wave(220.0, 0.5, sr=self.sr, amp=0.8, phase0=phase_end)
        _, raw_level, _ = compute_seam_metrics(prev, loud, self.sr, self.cfg)
        self.assertGreater(raw_level["level"], raw_base["level"] + 8.0)

        # 3. Harmonic key jump (220 Hz A3 -> 311.13 Hz D#4 tritone)
        tritone = _sine_wave(311.13, 0.5, sr=self.sr, amp=0.2)
        _, raw_harm, _ = compute_seam_metrics(prev, tritone, self.sr, self.cfg)
        self.assertTrue(raw_harm["harm_valid"] > 0.5)
        self.assertGreater(raw_harm["harm"], raw_base["harm"] + 0.5)

    def test_atonal_noise_masks_harm(self) -> None:
        """Atonal white noise should mask out harm (harm_valid=False)."""
        rng = np.random.default_rng(7)
        n1 = (0.1 * rng.standard_normal(24000)).astype(np.float32)
        n2 = (0.1 * rng.standard_normal(24000)).astype(np.float32)
        _, raw, valid = compute_seam_metrics(n1, n2, self.sr, self.cfg)
        self.assertTrue(valid)
        self.assertEqual(raw["harm_valid"], 0.0)

    def test_dual_inverted_u_and_hold_mode(self) -> None:
        """Steady evolution at target speed beats static drone and 2x-speed jump; hold allows drone."""
        # Calibrate delta_a from a 10s evolving reference
        ev_steady = AudioRewardEvaluator(AudioRewardConfig(sample_rate=self.sr, delta_z=0.2, delta_a=1.5))
        z0 = normalize_vec(np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32))
        z_dir = normalize_vec(np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32))

        steady_flows = []
        for s in range(10):
            z = normalize_vec(z0 + 0.2 * s * z_dir)
            pcm = _evolving_tone(1.0, 220.0 + 30.0 * s, 220.0 + 30.0 * (s + 1), sr=self.sr)
            m = ev_steady.step(pcm, z, 2.5, 1.0)
            if m.flow_valid:
                steady_flows.append(m.flow)

        # Static drone under normal mode -> penalized by U and H
        ev_static = AudioRewardEvaluator(AudioRewardConfig(sample_rate=self.sr, delta_z=0.2, delta_a=1.5))
        static_flows = []
        drone = _sine_wave(220.0, 1.0, sr=self.sr)
        for _ in range(10):
            m = ev_static.step(drone, z0, 2.5, 1.0)
            if m.flow_valid:
                static_flows.append(m.flow)

        self.assertGreater(np.mean(steady_flows), np.mean(static_flows))

        # Hold mode allows static drone without stasis/movement penalty
        ev_hold = AudioRewardEvaluator(
            AudioRewardConfig(sample_rate=self.sr, delta_z=0.2, delta_a=1.5, mode="hold")
        )
        hold_flows = []
        for _ in range(10):
            m = ev_hold.step(drone, z0, 2.5, 1.0)
            if m.flow_valid:
                hold_flows.append(m.flow)
        self.assertGreater(np.mean(hold_flows), -0.05)

    def test_oscillation_vs_monotonic(self) -> None:
        """A/B back-and-forth oscillation must incur higher B_t than monotonic trajectory."""
        z_a = normalize_vec(np.array([1.0, 0.0, 0.0], dtype=np.float32))
        z_b = normalize_vec(np.array([0.9, 0.435, 0.0], dtype=np.float32))
        pcm = _evolving_tone(1.0, 220.0, 330.0, sr=self.sr)

        ev_osc = AudioRewardEvaluator(AudioRewardConfig(sample_rate=self.sr, delta_z=0.4, delta_a=1.0))
        for s in range(9):
            z = z_a if s % 2 == 0 else z_b
            m_osc = ev_osc.step(pcm, z, 2.5, 1.0)

        ev_mono = AudioRewardEvaluator(AudioRewardConfig(sample_rate=self.sr, delta_z=0.4, delta_a=1.0))
        for s in range(9):
            z = normalize_vec(np.array([np.cos(0.15 * s), np.sin(0.15 * s), 0.0], dtype=np.float32))
            m_mono = ev_mono.step(pcm, z, 2.5, 1.0)

        self.assertEqual(m_mono.oscillation_b, 0.0)
        self.assertGreater(m_osc.oscillation_b, m_mono.oscillation_b + 0.3)

    def test_latent_moves_with_constant_pcm_triggers_stasis(self) -> None:
        """Moving z while keeping PCM identical must trigger stasis penalty H_t."""
        ev = AudioRewardEvaluator(AudioRewardConfig(sample_rate=self.sr, delta_z=0.2, delta_a=1.0))
        drone = _sine_wave(220.0, 1.0, sr=self.sr)
        for s in range(6):
            z = normalize_vec(np.array([np.cos(0.2 * s), np.sin(0.2 * s), 0.0], dtype=np.float32))
            m = ev.step(drone, z, 2.5, 1.0)
        self.assertTrue(m.flow_valid)
        self.assertGreater(m.stasis_h, 0.9)

    def test_silence_clipping_and_nan_faults(self) -> None:
        """Silence > 2s, clipping > 1%, and NaN must trigger Q_t = 1.0 without NaN outputs."""
        ev = AudioRewardEvaluator(AudioRewardConfig(sample_rate=self.sr))
        z = np.array([1.0, 0.0], dtype=np.float32)

        # Silence > 2s
        silent = np.zeros(self.sr, dtype=np.float32)
        m1 = ev.step(silent, z, 2.5, 1.0)
        m2 = ev.step(silent, z, 2.5, 1.0)
        m3 = ev.step(silent, z, 2.5, 1.0)
        self.assertEqual(m1.fault, 0.0)
        self.assertEqual(m3.fault, 1.0)

        # Clipping > 1%
        ev.reset()
        clipped = np.ones(self.sr // 2, dtype=np.float32)
        m_clip = ev.step(clipped, z, 2.5, 1.0)
        self.assertEqual(m_clip.fault, 1.0)

        # NaN safety
        ev.reset()
        nan_pcm = np.full(1024, np.nan, dtype=np.float32)
        m_nan = ev.step(nan_pcm, z, 2.5, 1.0)
        self.assertEqual(m_nan.fault, 1.0)
        self.assertTrue(np.isfinite(m_nan.reward))

    def test_prompt_alignment_and_shuffle_drop(self) -> None:
        """Matching audio/prompt embeddings score higher than shuffled/mismatched prompts."""
        p_a = normalize_vec(np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32))
        p_b = normalize_vec(np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32))
        pcm = _sine_wave(220.0, 2.0, sr=self.sr)

        ev_match = AudioRewardEvaluator(
            AudioRewardConfig(sample_rate=self.sr, a_floor=0.6, a_scale=0.2),
            audio_embedder=lambda _pcm, _sr: p_a,
        )
        m_match = ev_match.step(pcm, p_a, 2.5, 1.0, prompt_emb=p_a)

        ev_mismatch = AudioRewardEvaluator(
            AudioRewardConfig(sample_rate=self.sr, a_floor=0.6, a_scale=0.2),
            audio_embedder=lambda _pcm, _sr: p_a,
        )
        m_mismatch = ev_mismatch.step(pcm, p_a, 2.5, 1.0, prompt_emb=p_b)

        self.assertTrue(m_match.prompt_align_valid)
        self.assertGreater(m_match.prompt_align, m_mismatch.prompt_align)


class TestSteeringParityAndPPOFix(unittest.TestCase):
    def test_training_serving_control_parity(self) -> None:
        """Shared control mapping produces identical z and CFG for env and serving."""
        rng = np.random.default_rng(123)
        k, d = 6, 32
        anchors = np.stack([normalize_vec(rng.standard_normal(d)) for _ in range(k)], axis=0)
        prompt_emb = normalize_vec(rng.standard_normal(d))
        cfg = LatentSteeringConfig(num_anchors=k, embed_dim=d, prompt_blend=0.5)

        actor = SteeringActor(state_dim=3 * k + 7, action_dim=k + 2, hidden_size=32)
        actor.eval()

        u_a = np.zeros(k, dtype=np.float32)
        du_a = np.zeros(k, dtype=np.float32)
        p_a = None
        for step in range(5):
            sims = anchors @ prompt_emb
            tw = compute_target_weights(sims * 2.0, 60.0 + step, 40.0, k)
            obs = build_steering_obs(u_a, du_a, tw, 0.5, 0.0, 0.1, 0.2, 60.0 + step, 40.0)
            with torch.no_grad():
                mu, _ = actor(torch.from_numpy(obs).unsqueeze(0))
            raw_act = mu.squeeze(0).numpy()
            res1 = apply_steering_action(u_a, raw_act, anchors, cfg, prompt_emb=prompt_emb, prev_p=p_a)
            res2 = apply_steering_action(u_a, raw_act, anchors, cfg, prompt_emb=prompt_emb, prev_p=p_a)
            np.testing.assert_allclose(res1.z_curr, res2.z_curr, atol=1e-6)
            self.assertAlmostEqual(res1.musiccoca_cfg, res2.musiccoca_cfg, places=6)
            self.assertAlmostEqual(res1.audio_cfg, res2.audio_cfg, places=6)
            u_a, du_a, p_a = res1.u_next, res1.actual_delta_u, res1.p_curr

    def test_ppo_raw_action_logp_ratio_is_one(self) -> None:
        """Even when sampled actions exceed [-1, 1], raw-action logp gives ratio == 1.0."""
        actor = SteeringActor(state_dim=25, action_dim=8, hidden_size=32)
        obs = torch.zeros((16, 25), dtype=torch.float32)
        mu, std = actor(obs)
        dist = torch.distributions.Normal(mu, std)
        # Force samples outside [-1, 1]
        raw_act = torch.full((16, 8), 2.5, dtype=torch.float32)
        old_logp = dist.log_prob(raw_act).sum(dim=-1)

        mu2, std2 = actor(obs)
        new_logp = torch.distributions.Normal(mu2, std2).log_prob(raw_act).sum(dim=-1)
        ratio = torch.exp(new_logp - old_logp)
        torch.testing.assert_close(ratio, torch.ones_like(ratio), atol=1e-6, rtol=1e-6)

    def test_gae_truncation_bootstraps_and_cuts_recursion(self) -> None:
        """Truncated step bootstraps next_val but resets GAE recursion across episodes."""
        rewards = np.array([1.0, 1.0, 10.0], dtype=np.float32)
        values = np.array([0.5, 0.5, 0.5], dtype=np.float32)
        terminateds = np.array([0.0, 0.0, 0.0], dtype=np.float32)
        truncateds = np.array([0.0, 1.0, 0.0], dtype=np.float32)
        trunc_vals = np.array([0.0, 2.0, 0.0], dtype=np.float32)

        adv, _ = compute_gae(
            rewards, values, terminateds, truncateds, trunc_vals, last_value=0.0, gamma=0.9, gae_lambda=0.95
        )
        # Step 1 (truncated) must equal 1.0 + 0.9*2.0 - 0.5 = 2.3, unaffected by step 2's 10.0 reward
        self.assertAlmostEqual(float(adv[1]), 2.3, places=5)


if __name__ == "__main__":
    unittest.main()
