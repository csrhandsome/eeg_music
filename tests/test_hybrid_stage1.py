"""Unit tests for Stage 1 hybrid air instrument components."""

from __future__ import annotations

import unittest

import numpy as np

from eeg_music.hybrid.height_controller import (
    HeightZoneConfig,
    HeightZoneController,
    parse_distance_line,
)
from eeg_music.hybrid.lead_sampler import (
    LocalLeadSampler,
    estimate_f0_hz,
    measure_harmonic_balance,
)
from eeg_music.hybrid.sample_audit import summarize_instrument_directory


class DistanceParserTests(unittest.TestCase):
    def test_valid_formats(self) -> None:
        self.assertAlmostEqual(parse_distance_line("Distance: 34.79 cm, Pot: 512"), 34.79)
        self.assertAlmostEqual(parse_distance_line("Distance=34cm"), 34.0)
        self.assertAlmostEqual(parse_distance_line("distance = 12.5 cm"), 12.5)
        self.assertAlmostEqual(parse_distance_line("Distance: 0.0 cm"), 0.0)
        self.assertAlmostEqual(parse_distance_line("Distance=25"), 25.0)

    def test_invalid_formats(self) -> None:
        for line in (
            "",
            "   ",
            "Distance=Invalid",
            "Distance: Invalid cm",
            "Distance=NaN",
            "Distance=inf",
            "Distance=-5.0 cm",
            "Distance=34mm",
            "no sensor value here",
        ):
            self.assertIsNone(parse_distance_line(line), f"Expected None for {line!r}")


class HeightZoneControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = HeightZoneConfig()
        self.ctrl = HeightZoneController(self.cfg)

    def test_hover_sustain_no_retriggers(self) -> None:
        # Enter G4 zone (29..37 cm) -> immediate note_on
        ev0 = self.ctrl.update(33.0, 0.0)
        self.assertEqual(ev0.kind, "note_on")
        self.assertEqual(ev0.note, "G4")
        self.assertEqual(ev0.midi, 67)

        # Stay inside zone with small wobble -> zero retriggers
        for i in range(1, 50):
            ev = self.ctrl.update(33.0 + 0.8 * np.sin(i * 0.3), i * 0.02)
            self.assertEqual(ev.kind, "none")

    def test_hysteresis_and_jitter_rejection(self) -> None:
        # Start in C4 zone (5..13 cm); boundary with D4 is 13.0 cm.
        # hysteresis_frac=0.18 * 8.0 = 1.44 cm -> margin up to 14.44 cm.
        ev0 = self.ctrl.update(9.0, 0.0)
        self.assertEqual(ev0.kind, "note_on")
        self.assertEqual(ev0.note, "C4")

        # Slow drift to 14.3 cm (inside hysteresis band) must never trigger even after 1s
        for i in range(1, 50):
            ev = self.ctrl.update(14.3, i * 0.02)
            self.assertEqual(ev.kind, "none")

        # Rapid +/-1.5 cm jitter around 13.0 cm boundary at 50 Hz -> rejected by hysteresis+debounce
        for i in range(50, 120):
            d = 13.0 + (1.5 if i % 2 == 0 else -1.5)
            ev = self.ctrl.update(d, i * 0.02)
            self.assertEqual(ev.kind, "none")

        # Sustained move clearly into D4 (17.0 cm) triggers note_change after debounce_ms (40 ms)
        e1 = self.ctrl.update(17.0, 3.00)
        e2 = self.ctrl.update(17.0, 3.02)
        e3 = self.ctrl.update(17.0, 3.04)
        self.assertEqual(e1.kind, "none")
        self.assertEqual(e2.kind, "none")
        self.assertEqual(e3.kind, "note_change")
        self.assertEqual(e3.note, "D4")

    def test_dropout_grace_vs_true_exit(self) -> None:
        self.assertEqual(self.ctrl.update(25.0, 0.0).kind, "note_on")  # E4

        # 80 ms dropout (<= 140 ms grace) -> holds note
        for t in (0.10, 0.12, 0.14, 0.16, 0.18):
            self.assertEqual(self.ctrl.update(None, t).kind, "none")
        # Recovering inside grace keeps E4 active with no re-trigger
        self.assertEqual(self.ctrl.update(25.0, 0.20).kind, "none")
        self.assertEqual(self.ctrl.active_note, "E4")

        # Prolonged dropout (> 140 ms) -> emits note_off
        self.assertEqual(self.ctrl.update(None, 0.30).kind, "none")
        self.assertEqual(self.ctrl.update(None, 0.44).kind, "none")
        ev_drop = self.ctrl.update(None, 0.46)
        self.assertEqual(ev_drop.kind, "note_off")
        self.assertIsNone(self.ctrl.active_note)

        # Re-enter E4 -> immediate note_on
        ev_re = self.ctrl.update(25.0, 0.50)
        self.assertEqual(ev_re.kind, "note_on")
        self.assertEqual(ev_re.note, "E4")

        # Out-of-range brief excursion (<= 80 ms) holds note
        self.assertEqual(self.ctrl.update(60.0, 0.60).kind, "none")
        self.assertEqual(self.ctrl.update(60.0, 0.68).kind, "none")
        # Beyond 80 ms -> note_off
        ev_exit = self.ctrl.update(60.0, 0.70)
        self.assertEqual(ev_exit.kind, "note_off")

    def test_calibration(self) -> None:
        self.ctrl.calibrate(10.0, 60.0)
        self.assertAlmostEqual(self.ctrl.zone_width_cm, 10.0)
        self.assertEqual(self.ctrl.update(8.0, 0.0).kind, "none")
        ev = self.ctrl.update(12.0, 0.02)
        self.assertEqual(ev.kind, "note_on")
        self.assertEqual(ev.note, "C4")
        with self.assertRaises(ValueError):
            self.ctrl.calibrate(30.0, 20.0)


class LocalLeadSamplerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sampler = LocalLeadSampler(instrument="violin", sample_rate=48000)

    def test_pentatonic_notes_loaded_and_loop_bounds_valid(self) -> None:
        notes = self.sampler.available_notes()
        for target in ("C4", "D4", "E4", "G4", "A4"):
            self.assertIn(target, notes)
            sample = self.sampler.get_sample(target)
            self.assertGreater(sample.loop_end, sample.loop_start)
            self.assertGreater(sample.loop_period_samples, int(0.4 * 48000))
            self.assertTrue(np.all(np.isfinite(sample.buffer)))
            self.assertLessEqual(sample.peak_after_norm, 0.96)
            self.assertGreater(sample.loop_correlation, 0.30)
            self.assertLess(abs(np.log(sample.loop_rms_ratio)), 0.05)
            # Loop seam continuity check
            mono = sample.buffer.mean(axis=1).astype(np.float64)
            body_diffs = np.abs(np.diff(mono[sample.loop_start : sample.loop_end]))
            seam_step = abs(mono[sample.loop_start] - mono[sample.loop_end - 1])
            p99 = float(np.percentile(body_diffs, 99)) + 1e-12
            self.assertLess(seam_step, 1.5 * p99, f"Clicky loop seam on {target}")

    def test_raw_violin_audit_flags_octave_mismatch(self) -> None:
        raw_report = summarize_instrument_directory("violin")
        pent_files = {
            f["note_name"]: f
            for f in raw_report["files"]
            if f["note_name"] in {"C4", "D4", "E4", "G4", "A4"}
        }
        self.assertEqual(set(pent_files.keys()), {"C4", "D4", "E4", "G4", "A4"})
        for note, info in pent_files.items():
            # Raw violin WAVs are recorded ~1 octave (+1200 cents) higher than filename labels
            self.assertGreater(
                info["cents_error"],
                1150.0,
                f"Expected raw {note} to flag ~+1200c mismatch, got {info['cents_error']}",
            )
            self.assertLess(
                info["cents_error"],
                1250.0,
                f"Expected raw {note} to flag ~+1200c mismatch, got {info['cents_error']}",
            )
            self.assertLess(
                info["h1_vs_h2_db_at_target"],
                -25.0,
                f"Expected suppressed h1 at nominal target on raw {note}",
            )

    def test_octave_safe_pitch_matching_metadata_and_harmonics(self) -> None:
        for target, expected_hz in (
            ("C4", 261.63),
            ("D4", 293.66),
            ("E4", 329.63),
            ("G4", 392.00),
            ("A4", 440.00),
        ):
            sample = self.sampler.get_sample(target)
            meta = sample.to_metadata()
            self.assertGreater(meta["raw_cents_error"], 1150.0)
            self.assertGreater(meta["pitch_ratio_applied"], 1.9)
            self.assertLess(meta["pitch_ratio_applied"], 2.1)
            self.assertLess(abs(meta["cents_error"]), 10.0, f"{target}: {meta}")
            self.assertGreater(
                meta["post_h1_vs_h2_db"],
                -10.0,
                f"Fundamental buried after pitch matching on {target}: {meta['post_h1_vs_h2_db']}",
            )
            self.assertAlmostEqual(meta["target_freq_hz"], expected_hz, places=2)
            # Check raw vs matched default release_ms
            self.assertEqual(self.sampler.release_ms, 120.0)

    def test_stream_continuity_legato_and_pitch(self) -> None:
        sampler = LocalLeadSampler(instrument="violin", sample_rate=48000)
        targets = (("C4", 261.63), ("D4", 293.66), ("E4", 329.63), ("G4", 392.00), ("A4", 440.00))
        all_chunks: list[np.ndarray] = []

        for name, expected_hz in targets:
            sampler.note_on(name)
            blocks = [sampler.render_block(960) for _ in range(75)]  # 1.5 s per note
            seg = np.concatenate(blocks, axis=0)
            self.assertEqual(seg.shape, (75 * 960, 2))
            self.assertEqual(seg.dtype, np.float32)
            self.assertTrue(np.all(np.isfinite(seg)))

            # Verify pitch accuracy AND octave integrity from rendered audio (wide search range!)
            steady = seg[int(0.25 * 48000) : int(1.3 * 48000)].mean(axis=1)
            f0 = estimate_f0_hz(steady, 48000, fmin=80.0, fmax=4000.0)
            cents = abs(1200.0 * np.log2(f0 / expected_hz))
            self.assertLess(cents, 15.0, f"Pitch/octave error on {name}: {f0:.2f} Hz ({cents:.2f}c)")
            harm = measure_harmonic_balance(steady, 48000, expected_hz, max_harmonics=8)
            self.assertGreater(
                harm["h1_vs_h2_db"],
                -10.0,
                f"Buried fundamental on rendered {name}: h1-h2={harm['h1_vs_h2_db']} dB",
            )
            all_chunks.append(seg)

        # Continuous 6s G4 loop stress test (also check no severe sustain sag!)
        sampler.note_on("G4")
        g4_long = np.concatenate([sampler.render_block(512) for _ in range(563)], axis=0)
        self.assertTrue(np.all(np.isfinite(g4_long)))
        g4_mono = g4_long.mean(axis=1).astype(np.float64)
        g4_diffs = np.abs(np.diff(g4_mono))
        p99_g4 = float(np.percentile(g4_diffs, 99)) + 1e-12
        self.assertLess(float(np.max(g4_diffs)), 3.0 * p99_g4)
        rms_early = float(np.sqrt(np.mean(g4_mono[int(1.0 * 48000) : int(2.0 * 48000)] ** 2)))
        rms_mid = float(np.sqrt(np.mean(g4_mono[int(3.0 * 48000) : int(4.0 * 48000)] ** 2)))
        rms_late = float(np.sqrt(np.mean(g4_mono[int(4.5 * 48000) : int(5.5 * 48000)] ** 2)))
        for label, val in (("mid", rms_mid), ("late", rms_late)):
            sag_db = abs(20.0 * np.log10(max(val, 1e-12) / max(rms_early, 1e-12)))
            self.assertLess(sag_db, 4.0, f"G4 6s hold sagged at {label}: {sag_db:.2f} dB")

        # Release fades to silence cleanly
        sampler.note_off()
        tail = np.concatenate([sampler.render_block(512) for _ in range(20)], axis=0)
        self.assertTrue(np.all(np.isfinite(tail)))
        end_rms = float(np.sqrt(np.mean(tail[-512:] ** 2)))
        self.assertLess(end_rms, 1e-4)

        # Full legato stream must have bounded step discontinuities across all transitions
        full = np.concatenate(all_chunks, axis=0).mean(axis=1).astype(np.float64)
        full_diffs = np.abs(np.diff(full))
        seg_len = 75 * 960
        for idx in range(1, len(all_chunks)):
            seam = idx * seg_len
            local_p99 = float(np.percentile(full_diffs[seam - 12000 : seam + 12000], 99)) + 1e-12
            trans_max = float(np.max(full_diffs[seam - 64 : seam + 2048]))
            self.assertLess(
                trans_max,
                2.5 * local_p99,
                f"Click detected at legato transition {idx}",
            )


if __name__ == "__main__":
    unittest.main()
