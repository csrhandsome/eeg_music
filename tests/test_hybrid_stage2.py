"""Offline unit tests for Stage 2A MRT3 accompaniment & analysis (no GPU/JAX required)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from eeg_music.hybrid.mrt_accompaniment import (
    AccompanimentConfig,
    StreamingGuideAdapter,
    build_mode_metrics,
    compute_response_lags,
    harmonic_compatibility_report,
    render_accompaniment_sequence,
)
from scripts.eval_stage2_accompaniment import run_paired_matrix

SR = 48000
FRAME = 1920


def _synth_tone(freq_hz: float, duration_s: float, sr: int = SR, amp: float = 0.2) -> np.ndarray:
    t = np.arange(int(round(duration_s * sr)), dtype=np.float32) / float(sr)
    mono = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    return np.repeat(mono[:, None], 2, axis=1)


def _synth_triad(freqs_hz: tuple[float, ...], duration_s: float, sr: int = SR) -> np.ndarray:
    parts = [_synth_tone(f, duration_s, sr=sr, amp=0.15) for f in freqs_hz]
    return np.sum(parts, axis=0).astype(np.float32)


class _MockGuideEncoder:
    """Deterministic mock matching GuideEncoder.frame(mono_1920, state) contract."""

    def __init__(self, n_rvq: int = 4, mask_first: bool = True) -> None:
        self.n = n_rvq
        self.mask_first = mask_first
        self.initial = 0
        self.seen_shapes: list[tuple[int, ...]] = []
        self.seen_rms: list[float] = []

    def frame(self, samples: np.ndarray, state: int) -> tuple[list[int], int]:
        assert samples.ndim == 1, f"Expected 1D mono frame, got {samples.shape}"
        assert samples.dtype == np.float32
        self.seen_shapes.append(samples.shape)
        rms = float(np.sqrt(np.mean(samples * samples)))
        self.seen_rms.append(rms)
        if state == 0 and self.mask_first:
            return [-1] * self.n, state + 1
        # Encode dominant frequency bucket into deterministic token IDs
        mag = np.abs(np.fft.rfft(samples))
        peak_bin = int(np.argmax(mag[1:]) + 1)
        tok = int(peak_bin % 1024)
        return [tok] * self.n, state + 1


class _MockLive:
    def __init__(self, n_rvq: int = 4, n_style: int = 6, mutate_ai_scale: float = 1.0) -> None:
        self.INPUT_SPECTROSTREAM = SimpleNamespace(key="audio", rvq_truncation_level=n_rvq)
        self.MUSICCOCA = SimpleNamespace(key="style", rvq_truncation_level=n_style)
        self.ROLE = SimpleNamespace(key="role")
        self.ROLE_NAMES = ["bass+drums+other", "drums"]
        self.mutate_ai_scale = mutate_ai_scale
        self.model = self._build_model()

    def embed_style(self, prompt: str) -> np.ndarray:
        val = float(len(prompt) % 7 + 1)
        v = np.full(6, val, dtype=np.float32)
        return v / np.linalg.norm(v)

    def _build_model(self) -> Any:
        outer = self

        class _Model:
            def tokenize_style(self, z: np.ndarray) -> np.ndarray:
                return np.rint(100.0 * z).astype(np.int32)

            def generate(
                self,
                conditioning: dict[str, Any],
                cfg_scales: dict[str, float],
                frames: int,
                state: dict[str, Any],
            ) -> tuple[Any, dict[str, Any]]:
                assert frames == 1
                tok = conditioning["audio"][0]
                seed = state["seed"]
                step = state["step"]
                # Map token deterministically to frequency so lead vs fixed diverge clearly
                if tok < 0:
                    freq = 261.63 + (seed % 5) * 2.0
                else:
                    freq = 150.0 + float((tok % 32) * 12.0) + (seed % 5) * 1.5
                t = (step * FRAME + np.arange(FRAME, dtype=np.float32)) / float(SR)
                wave = (0.15 * outer.mutate_ai_scale * np.sin(2.0 * np.pi * freq * t)).astype(
                    np.float32
                )
                pcm = np.repeat(wave[:, None], 2, axis=1)
                return SimpleNamespace(samples=pcm), {"seed": seed, "step": step + 1}

        return _Model()


def _mock_init_state(model: Any, seed: int) -> dict[str, Any]:
    return {"seed": int(seed), "step": 0}


class Stage2AccompanimentTests(unittest.TestCase):
    def test_framing_and_invalid_first_frame_masking(self) -> None:
        enc = _MockGuideEncoder(n_rvq=4, mask_first=True)
        adapter = StreamingGuideAdapter(enc, frame_samples=FRAME)
        stereo_frame = _synth_tone(261.63, FRAME / SR)
        toks0 = adapter.encode_frame(stereo_frame)
        self.assertEqual(toks0, [-1, -1, -1, -1])
        toks1 = adapter.encode_frame(stereo_frame)
        self.assertEqual(len(toks1), 4)
        self.assertTrue(all(t >= 0 for t in toks1))
        self.assertEqual(enc.seen_shapes, [(FRAME,), (FRAME,)])

        with self.assertRaises(ValueError):
            adapter.encode_frame(np.zeros((FRAME - 10, 2), dtype=np.float32))

    def test_zero_feedback_isolation_and_no_guide(self) -> None:
        lead = np.concatenate([_synth_tone(261.63, 0.4), _synth_tone(392.00, 0.4)], axis=0)
        cfg = AccompanimentConfig(prompt="test ambient", seed=0)

        enc_a = _MockGuideEncoder(n_rvq=4)
        enc_b = _MockGuideEncoder(n_rvq=4)
        live_a = _MockLive(n_rvq=4, mutate_ai_scale=1.0)
        live_b = _MockLive(n_rvq=4, mutate_ai_scale=3.5)

        res_a = render_accompaniment_sequence(
            lead, "lead_guided", cfg, live_a, encoder=enc_a, init_state_fn=_mock_init_state
        )
        res_b = render_accompaniment_sequence(
            lead, "lead_guided", cfg, live_b, encoder=enc_b, init_state_fn=_mock_init_state
        )
        # Mutating AI output dramatically must NEVER alter encoder inputs or guide tokens
        np.testing.assert_allclose(enc_a.seen_rms, enc_b.seen_rms, rtol=0.0, atol=1e-7)
        np.testing.assert_array_equal(res_a.guide_tokens, res_b.guide_tokens)

        # no_guide must produce all [-1] * n tokens
        res_ng = render_accompaniment_sequence(
            lead, "no_guide", cfg, live_a, encoder=None, init_state_fn=_mock_init_state
        )
        self.assertTrue(np.all(res_ng.guide_tokens == -1))
        self.assertEqual(res_ng.guide_tokens.shape[1], 4)

    def test_deterministic_seeding_and_lag_detection(self) -> None:
        lead = np.concatenate([_synth_tone(261.63, 0.4), _synth_tone(440.00, 0.4)], axis=0)
        fixed = _synth_tone(261.63, 0.8)
        cfg = AccompanimentConfig(prompt="chamber", seed=7)
        live = _MockLive(n_rvq=4)

        r1 = render_accompaniment_sequence(
            lead, "lead_guided", cfg, live, encoder=_MockGuideEncoder(4), init_state_fn=_mock_init_state
        )
        r2 = render_accompaniment_sequence(
            lead, "lead_guided", cfg, live, encoder=_MockGuideEncoder(4), init_state_fn=_mock_init_state
        )
        np.testing.assert_array_equal(r1.ai_only, r2.ai_only)
        np.testing.assert_array_equal(r1.guide_tokens, r2.guide_tokens)

        r_fixed = render_accompaniment_sequence(
            lead,
            "fixed_guide",
            cfg,
            live,
            encoder=_MockGuideEncoder(4),
            fixed_lead_audio=fixed,
            init_state_fn=_mock_init_state,
        )
        lags = compute_response_lags(r1, r_fixed, transition_times_s=(0.4,), chroma_threshold=0.05)
        self.assertFalse(lags["pcm_identical"])
        self.assertGreater(lags["guide_diff_frac"], 0.2)
        self.assertIsNotNone(lags["transitions"][0]["first_guide_diff_ms"])
        self.assertIsNotNone(lags["transitions"][0]["first_pcm_diff_ms"])
        self.assertLessEqual(lags["transitions"][0]["first_guide_diff_ms"], 80.0)

    def test_chroma_and_harmonic_compatibility_ai_only(self) -> None:
        # Build pure C/E/G/A triads: C major, E minor, G major, A minor (1.0s each)
        ai_triads = np.concatenate(
            [
                _synth_triad((261.63, 329.63, 392.00), 1.0),  # C/E/G
                _synth_triad((329.63, 392.00, 493.88), 1.0),  # E/G/B
                _synth_triad((392.00, 493.88, 293.66), 1.0),  # G/B/D
                _synth_triad((440.00, 261.63, 329.63), 1.0),  # A/C/E
            ],
            axis=0,
        )
        rep = harmonic_compatibility_report(
            ai_triads, segment_notes=("C4", "E4", "G4", "A4"), segment_duration_s=1.0, sr=SR
        )
        self.assertEqual(rep["analyzed_signal"], "ai_only")
        for seg in rep["segments"]:
            self.assertGreater(seg["target_triad_energy_frac"], 0.90)
            self.assertGreater(seg["diatonic_energy_frac"], 0.95)
            self.assertGreater(seg["triad_cosine_sim"], 0.90)

        # Ensure build_mode_metrics scores ai_only and NOT mix even if lead is completely off-key!
        cfg = AccompanimentConfig(prompt="test", seed=0)
        off_key_lead = _synth_tone(277.18, 1.0)  # C#4 clash!
        ai_c = _synth_tone(261.63, 1.0)  # pure C4
        mix = off_key_lead + 0.5 * ai_c
        res_a = AccompanimentResult_from_arrays(off_key_lead, ai_c, mix, cfg)
        res_b = AccompanimentResult_from_arrays(_synth_tone(311.13, 1.0), ai_c, _synth_tone(311.13, 1.0) + 0.5 * ai_c, cfg)
        m_a = build_mode_metrics(res_a, segment_notes=("C4",), segment_duration_s=1.0)
        m_b = build_mode_metrics(res_b, segment_notes=("C4",), segment_duration_s=1.0)
        self.assertEqual(m_a["harmonic_compatibility"], m_b["harmonic_compatibility"])
        self.assertGreater(
            m_a["harmonic_compatibility"]["summary"]["mean_target_note_energy_frac"], 0.90
        )

    def test_paired_matrix_schema_smoke(self) -> None:
        notes = ("C4", "E4", "G4")
        lead = np.concatenate(
            [_synth_tone(261.63, 0.4), _synth_tone(329.63, 0.4), _synth_tone(392.00, 0.4)],
            axis=0,
        )
        fixed = _synth_tone(261.63, 1.2)
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "stage2"
            summary = run_paired_matrix(
                out_dir=out_dir,
                prompts=["ambient test"],
                seeds=[0],
                live=_MockLive(4),
                encoder=_MockGuideEncoder(4),
                notes=notes,
                note_duration_s=0.4,
                lead_audio=lead,
                fixed_lead_audio=fixed,
                init_state_fn=_mock_init_state,
                calibration_path=None,
            )
            self.assertEqual(summary["num_pairs"], 1)
            self.assertTrue((out_dir / "summary.json").is_file())
            pair_json = out_dir / "p0_s0" / "pair_metrics.json"
            self.assertTrue(pair_json.is_file())
            pair = json.loads(pair_json.read_text())
            self.assertIn("lead_vs_fixed_guide", pair)
            self.assertIn("lead_vs_no_guide", pair)
            for mode in ("lead_guided", "no_guide", "fixed_guide"):
                mdir = out_dir / "p0_s0" / mode
                for fn in ("user_lead.wav", "ai_only.wav", "mix.wav", "metrics.json"):
                    self.assertTrue((mdir / fn).is_file(), f"Missing {mdir / fn}")


def AccompanimentResult_from_arrays(
    user_lead: np.ndarray,
    ai_only: np.ndarray,
    mix: np.ndarray,
    cfg: AccompanimentConfig,
) -> Any:
    from eeg_music.hybrid.mrt_accompaniment import AccompanimentResult

    n_frames = max(1, ai_only.shape[0] // cfg.frame_samples)
    return AccompanimentResult(
        mode="lead_guided",
        config=cfg,
        user_lead=user_lead,
        ai_only=ai_only,
        mix=mix,
        guide_tokens=np.zeros((n_frames, 4), dtype=np.int32),
        block_ms=[10.0],
        num_frames=n_frames,
        sample_rate=cfg.sample_rate,
    )


if __name__ == "__main__":
    unittest.main()
