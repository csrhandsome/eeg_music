"""Unit tests for Stage 4A online personalization policies and EEG utility gate."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from eeg_music.hybrid.eeg_utility import (
    estimate_ips_policy_value,
    evaluate_eeg_utility,
)
from eeg_music.hybrid.engine import HybridInstrumentEngine
from eeg_music.hybrid.policy import (
    DEFAULT_ACTION_BANK,
    EegAwarePolicy,
    FixedPolicy,
    GestureMusicPolicy,
    PolicyObservation,
)
from eeg_music.hybrid.session_logger import EEG_BAND_KEYS, SessionLogger
from scripts.eval_stage4_online_rl import simulate_regime


class PolicyContractTests(unittest.TestCase):
    def test_probs_sum_to_one_and_match_decision_prob(self) -> None:
        obs = PolicyObservation(pitch_stability=0.8, attention=65.0, meditation=40.0, poor_signal=0.0)
        for pol in (FixedPolicy(), GestureMusicPolicy(seed=0), EegAwarePolicy(seed=0)):
            dec = pol.select_action(obs)
            self.assertAlmostEqual(sum(dec.all_probs), 1.0, places=9)
            self.assertAlmostEqual(dec.prob, dec.all_probs[dec.action_id], places=12)
            self.assertEqual(len(dec.all_probs), len(DEFAULT_ACTION_BANK))
            self.assertTrue(0 <= dec.action_id < len(DEFAULT_ACTION_BANK))

    def test_poor_signal_gating_zeroes_eeg_features(self) -> None:
        bad_obs = PolicyObservation(
            attention=95.0,
            meditation=10.0,
            alpha_beta_ratio=8.0,
            poor_signal=60.0,
        )
        vec, ok = bad_obs.eeg_vector(poor_signal_max=25.0)
        self.assertFalse(ok)
        np.testing.assert_array_equal(vec, np.zeros(6))

        pol = EegAwarePolicy(seed=0)
        dec_bad = pol.select_action(bad_obs)
        self.assertFalse(dec_bad.eeg_valid)
        # Updating on bad EEG must leave all EEG weight slots (indices 9:) untouched
        pol.update(bad_obs, dec_bad, reward=1.5)
        b_eeg = pol._b[dec_bad.action_id][9:]
        np.testing.assert_array_equal(b_eeg, np.zeros(7))

        good_obs = PolicyObservation(attention=95.0, meditation=10.0, poor_signal=5.0)
        dec_good = pol.select_action(good_obs)
        self.assertTrue(dec_good.eeg_valid)


class OnlineSimulationAndUtilityTests(unittest.TestCase):
    def test_informative_and_noise_eeg_regimes(self) -> None:
        info = simulate_regime("informative_eeg", seeds=(0, 1, 2), n_steps=260, n_permutations=40)
        p_info = info["policies"]
        self.assertGreater(p_info["gesture_music"]["late_reward"], p_info["fixed"]["late_reward"])
        self.assertGreater(p_info["eeg_aware"]["late_reward"], p_info["fixed"]["late_reward"])
        self.assertGreater(
            p_info["eeg_aware"]["late_reward"],
            p_info["gesture_music"]["late_reward"],
        )
        self.assertTrue(info["eeg_utility"]["eeg_adds_value"])

        noise = simulate_regime("noise_eeg", seeds=(0, 1, 2), n_steps=260, n_permutations=40)
        p_noise = noise["policies"]
        self.assertGreater(p_noise["gesture_music"]["late_reward"], p_noise["fixed"]["late_reward"])
        self.assertFalse(noise["eeg_utility"]["eeg_adds_value"])
        # EegAwarePolicy must not collapse under uninformative noise EEG
        self.assertGreater(
            p_noise["eeg_aware"]["late_reward"],
            p_noise["gesture_music"]["late_reward"] - 0.15,
        )

    def test_eeg_utility_gate_synthetic(self) -> None:
        rng = np.random.default_rng(42)
        n = 180
        gm = rng.normal(size=(n, 4))
        eeg_good = rng.normal(size=(n, 3))
        y_good = 0.8 * gm[:, 0] + 1.4 * eeg_good[:, 1] + rng.normal(0.0, 0.25, size=n)
        rep_good = evaluate_eeg_utility(gm, eeg_good, y_good, n_splits=5, n_permutations=40, seed=0)
        self.assertTrue(rep_good["eeg_adds_value"])
        self.assertGreater(rep_good["delta_r2_vs_gm"], 0.15)
        self.assertLess(rep_good["p_value"], 0.05)

        eeg_noise = rng.normal(size=(n, 3))
        y_gm_only = 1.2 * gm[:, 0] - 0.6 * gm[:, 1] + rng.normal(0.0, 0.25, size=n)
        rep_noise = evaluate_eeg_utility(gm, eeg_noise, y_gm_only, n_splits=5, n_permutations=40, seed=0)
        self.assertFalse(rep_noise["eeg_adds_value"])

    def test_ips_and_snips_sanity(self) -> None:
        rng = np.random.default_rng(7)
        n = 4000
        # Logging policy is uniform [0.5, 0.5]; true mean reward is 0.0 for action 0, 2.0 for action 1
        actions = rng.integers(0, 2, size=n)
        p_log = np.full(n, 0.5)
        rewards = np.where(actions == 1, 2.0, 0.0) + rng.normal(0.0, 0.1, size=n)
        # Target policy always picks action 1 -> expected value = 2.0
        tgt = np.tile(np.array([0.0, 1.0]), (n, 1))
        est = estimate_ips_policy_value(actions, p_log, rewards, tgt)
        self.assertAlmostEqual(est["ips"], 2.0, delta=0.1)
        self.assertAlmostEqual(est["snips"], 2.0, delta=0.05)
        self.assertAlmostEqual(est["ess_fraction"], 0.5, delta=0.05)


class EnginePolicyIntegrationTests(unittest.TestCase):
    def test_engine_logs_policy_propensities_without_altering_pitch(self) -> None:
        pol = EegAwarePolicy(seed=3)
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "sess"
            with SessionLogger(sdir) as logger:
                engine = HybridInstrumentEngine(policy=pol, logger=logger)
                for i in range(5):
                    eeg = {
                        "bands": {k: 500.0 for k in EEG_BAND_KEYS},
                        "attention": 65.0,
                        "meditation": 45.0,
                        "poorSignal": 0 if i % 2 == 0 else 80,
                    }
                    # Hold G4 zone (33.0 cm) across all steps
                    out = engine.step_block(33.0, i * 0.2, eeg_sample=eeg)
                    # Height -> pitch mapping must stay strictly G4 (MIDI 67)
                    self.assertEqual(engine.controller.active_note, "G4")
                    self.assertEqual(engine.sampler.current_midi, 67)
                    self.assertIsNotNone(out["policy_decision"])
                logger.finalize()

            events = [json.loads(line) for line in (sdir / "events.jsonl").read_text().splitlines()]
            pol_events = [e for e in events if e["type"] == "policy"]
            self.assertEqual(len(pol_events), 5)
            for idx, ev in enumerate(pol_events):
                self.assertAlmostEqual(sum(ev["all_probs"]), 1.0, places=9)
                self.assertAlmostEqual(ev["action_prob"], ev["all_probs"][ev["action_id"]], places=12)
                self.assertEqual(ev["eeg_valid"], idx % 2 == 0)
                self.assertIn("ai_gain", ev["action_params"])


if __name__ == "__main__":
    unittest.main()
