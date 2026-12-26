"""Synthetic unit tests for scripts/replay_eeg_bandit.py (never touches real EEG/CSV)."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from eeg_music.hybrid.policy import DEFAULT_ACTION_BANK
from scripts import replay_eeg_bandit as rb

REPO_ROOT = Path(__file__).resolve().parents[1]
HEADER = list(rb.REQUIRED_COLUMNS)


def _row(
    timestamp: object,
    *,
    attention: object = 55.0,
    meditation: object = 45.0,
    poor_signal: object = 0.0,
    low_alpha: object = 100.0,
    high_alpha: object = 80.0,
    low_beta: object = 60.0,
    high_beta: object = 40.0,
    theta: object = 120.0,
    mood: object = 1,
) -> dict[str, object]:
    return {
        "timestamp": timestamp,
        "attention": attention,
        "meditation": meditation,
        "poorSignal": poor_signal,
        "lowAlpha": low_alpha,
        "highAlpha": high_alpha,
        "lowBeta": low_beta,
        "highBeta": high_beta,
        "theta": theta,
        "mood": mood,
    }


def _write_csv(
    path: Path,
    rows: list[dict[str, object]],
    *,
    fieldnames: list[str] | None = None,
    encoding: str = "utf-8",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = HEADER if fieldnames is None else fieldnames
    with path.open("w", encoding=encoding, newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=cols)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def _make_synthetic_rows(
    n: int,
    *,
    start_t: float = 0.0,
    dt: float = 1.0,
    mood_fn=None,
    att_fn=None,
    med_fn=None,
) -> list[dict[str, object]]:
    rows = []
    for i in range(n):
        att = 35.0 + (i % 2) * 40.0 if att_fn is None else att_fn(i)
        med = 75.0 - (i % 2) * 45.0 if med_fn is None else med_fn(i)
        mood = 1 if i % 2 == 0 else 2 if mood_fn is None else mood_fn(i)
        rows.append(
            _row(
                start_t + i * dt,
                attention=att,
                meditation=med,
                poor_signal=0.0 if i % 3 else 15.0,
                low_alpha=120.0 if i % 2 == 0 else 40.0,
                high_alpha=80.0 if i % 2 == 0 else 30.0,
                low_beta=40.0 if i % 2 == 0 else 90.0,
                high_beta=30.0 if i % 2 == 0 else 60.0,
                theta=100.0 + (i % 5) * 10.0,
                mood=mood,
            )
        )
    return rows


class TemporalSamplingAndBreakpointTests(unittest.TestCase):
    def test_temporal_sampling_and_negative_start_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "sub"
            rows = [
                _row(-25.0, attention=40, meditation=60),
                _row(-24.6, attention=90, meditation=10),  # subsampled (< 1s)
                _row(-24.1, attention=80, meditation=20),  # subsampled (< 1s)
                _row(-24.0, attention=50, meditation=55),  # accepted (exact 1.0s)
                _row(-23.5, attention=70, meditation=30),  # subsampled (< 1s)
                _row(-22.0, attention=65, meditation=40),  # accepted (exact 2.0s, no break)
            ]
            _write_csv(folder / "s1.csv", rows)

            counts: Counter[str] = Counter()
            sessions = rb.load_sessions(folder, counts)
            self.assertEqual(len(sessions), 1)
            steps = sessions[0]
            self.assertEqual(len(steps), 3)
            self.assertEqual(counts["rows"], 6)
            self.assertEqual(counts["steps"], 3)
            self.assertEqual(counts["subsampled_rows"], 3)
            self.assertEqual(counts["rejected_rows"], 0)
            self.assertEqual(counts["breakpoints"], 0)

            # Deltas follow kept rows only; subsampled rows do not alter previous state
            self.assertAlmostEqual(steps[0][0]["delta_attention"], 0.0)
            self.assertAlmostEqual(steps[0][0]["delta_meditation"], 0.0)
            self.assertAlmostEqual(steps[1][0]["delta_attention"], 10.0)
            self.assertAlmostEqual(steps[1][0]["delta_meditation"], -5.0)
            self.assertAlmostEqual(steps[2][0]["delta_attention"], 15.0)
            self.assertAlmostEqual(steps[2][0]["delta_meditation"], -15.0)

    def test_breakpoints_on_gap_rejected_row_non_monotonic_and_new_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "sub"
            rows_a = [
                _row(0.0, poor_signal=80),  # rejected before first accepted: NOT a breakpoint
                _row(1.0, attention=40, meditation=60),
                _row(2.0, attention=50, meditation=50),  # continuous: delta = (+10, -10)
                _row(2.5, poor_signal=90),  # rejected mid-session -> breaks delta
                _row(3.0, attention=70, meditation=30),  # breakpoint 1: delta = (0, 0)
                _row(5.5, attention=35, meditation=75),  # gap 2.5s > 2.0s -> breakpoint 2
                _row(4.5, attention=10, meditation=90),  # backwards timestamp -> rejected & breaks
                _row(6.5, attention=45, meditation=65),  # breakpoint 3: delta = (0, 0)
            ]
            rows_b = [
                _row(0.0, attention=80, meditation=20),  # new file starts clean
                _row(1.0, attention=85, meditation=25),
            ]
            _write_csv(folder / "a.csv", rows_a)
            _write_csv(folder / "b.csv", rows_b)

            counts: Counter[str] = Counter()
            sessions = rb.load_sessions(folder, counts)
            self.assertEqual(len(sessions), 2)
            a_steps, b_steps = sessions
            self.assertEqual(len(a_steps), 5)
            self.assertEqual(len(b_steps), 2)
            self.assertEqual(counts["breakpoints"], 3)
            self.assertEqual(counts["quality_rejected_rows"], 2)
            self.assertEqual(counts["non_monotonic_rows"], 1)
            self.assertEqual(counts["rejected_rows"], 3)
            self.assertEqual(
                counts["rows"],
                counts["steps"] + counts["subsampled_rows"] + counts["rejected_rows"],
            )

            # Check deltas at each step of file A
            expected_deltas = [(0.0, 0.0), (10.0, -10.0), (0.0, 0.0), (0.0, 0.0), (0.0, 0.0)]
            actual_deltas = [
                (fields["delta_attention"], fields["delta_meditation"])
                for fields, _ in a_steps
            ]
            self.assertEqual(actual_deltas, expected_deltas)
            # File B is independent
            self.assertEqual(
                (b_steps[0][0]["delta_attention"], b_steps[0][0]["delta_meditation"]),
                (0.0, 0.0),
            )
            self.assertEqual(
                (b_steps[1][0]["delta_attention"], b_steps[1][0]["delta_meditation"]),
                (5.0, 5.0),
            )


class QualityGatingAndBadValueTests(unittest.TestCase):
    def test_quality_gating_and_malformed_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "sub"
            bad_rows = [
                _row(0.0, poor_signal=0.0, attention=1.0, meditation=100.0, mood=1),  # OK
                _row(1.0, poor_signal=25.0, attention=100.0, meditation=1.0, mood=3),  # OK (boundary)
                _row(2.0, poor_signal=25.1),  # quality rejected
                _row(3.0, poor_signal=-1.0),  # quality rejected
                _row(4.0, attention=0.0),  # invalid
                _row(5.0, meditation=100.1),  # invalid
                _row(6.0, low_alpha=0.0, high_alpha=0.0),  # zero alpha
                _row(7.0, low_beta=0.0, high_beta=0.0),  # zero beta
                _row(8.0, theta=0.0),  # zero theta
                _row(9.0, low_alpha=-5.0, high_alpha=10.0),  # negative band
                _row(10.0, low_alpha="1e308", low_beta="1e-308", high_beta=0.0),  # inf ratio
                _row(11.0, attention="NaN"),  # NaN
                _row(12.0, meditation="inf"),  # inf
                _row(13.0, theta="abc"),  # non-numeric
                _row(14.0, mood=""),  # empty
                _row(15.0, mood="1.5"),  # non-integer mood
                _row("bad"),  # bad timestamp
            ]
            path = _write_csv(folder / "mixed.csv", bad_rows, encoding="utf-8-sig")
            # Append a short malformed CSV row missing trailing columns
            with path.open("a", encoding="utf-8", newline="") as stream:
                stream.write("16.0,50,50\n")

            # Missing required column file
            _write_csv(folder / "missing_col.csv", [{"timestamp": 0, "attention": 50}], fieldnames=["timestamp", "attention"])
            # Empty 0-byte CSV file
            (folder / "empty.csv").write_text("", encoding="utf-8")
            # Invalid UTF-8 file
            (folder / "corrupt.csv").write_bytes(b"\xff\xfe\x00\x00")

            counts: Counter[str] = Counter()
            sessions = rb.load_sessions(folder, counts)
            self.assertEqual(counts["files"], 4)
            self.assertEqual(counts["missing_header_files"], 2)
            self.assertEqual(counts["invalid_files"], 1)
            self.assertEqual(len(sessions), 1)
            self.assertEqual(counts["steps"], 2)
            self.assertEqual(counts["rows"], 18)
            self.assertEqual(counts["quality_rejected_rows"], 2)
            self.assertEqual(counts["invalid_rows"], 14)
            self.assertEqual(counts["rejected_rows"], 16)
            self.assertEqual(
                counts["rows"],
                counts["steps"] + counts["subsampled_rows"] + counts["rejected_rows"],
            )


class EmptyDirectoryAndEdgeCaseTests(unittest.TestCase):
    def test_missing_data_dir_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                rb.run_replay(Path(tmp) / "does_not_exist", out_path=None, n_seeds=2)

    def test_empty_and_all_rejected_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "eeg"
            data_dir.mkdir()
            # No subdirectories at all
            empty_report = rb.run_replay(data_dir, out_path=None, n_seeds=2)
            self.assertEqual(empty_report["steps_by_directory"], [])
            self.assertEqual(empty_report["directories"], [])
            for mode in rb.MODES:
                self.assertEqual(empty_report["modes"][mode], {})
                self.assertEqual(empty_report["by_mode"][mode]["by_directory"], {})

            # Two subdirectories with zero valid rows
            (data_dir / "secret_empty_a").mkdir()
            _write_csv(
                data_dir / "secret_bad_b" / "only_bad.csv",
                [_row(0.0, poor_signal=99.0), _row(1.0, attention=0.0)],
            )
            report = rb.run_replay(data_dir, out_path=None, n_seeds=2)
            self.assertEqual(report["steps_by_directory"], [0, 0])
            self.assertEqual(report["counts"]["empty_directories"], 2)
            self.assertEqual([d["id"] for d in report["directories"]], ["dir_00", "dir_01"])
            self.assertTrue(all(d["skipped"] for d in report["directories"]))
            blob = json.dumps(report)
            self.assertNotIn("secret_empty_a", blob)
            self.assertNotIn("secret_bad_b", blob)

    def test_tiny_directories_and_empty_trial_guard(self) -> None:
        with self.assertRaises(ValueError):
            rb.trial([], seed=0, mode="signal_proxy")

        for n in (1, 2, 3, 4):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / "tiny"
                _write_csv(folder / "s.csv", _make_synthetic_rows(n))
                sessions = rb.load_sessions(folder)
                res = rb.run_trial(sessions, seed=0, mode="signal_proxy")
                self.assertEqual(res["n_steps"], n)
                if n == 1:
                    self.assertEqual(res["shift"], 0)
                else:
                    self.assertTrue(1 <= res["shift"] < n)


class ReproducibilityAndOutputCompatibilityTests(unittest.TestCase):
    def _build_fixture_dir(self, root: Path) -> Path:
        data_dir = root / "eeg"
        _write_csv(data_dir / "private_alice" / "s1.csv", _make_synthetic_rows(24, start_t=0.0))
        _write_csv(data_dir / "private_bob" / "s1.csv", _make_synthetic_rows(18, start_t=10.0))
        (data_dir / "private_empty").mkdir(parents=True)
        return data_dir

    def test_reproducibility_compatibility_paired_diffs_and_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = self._build_fixture_dir(root)
            out1 = root / "r1.json"
            out2 = root / "r2.json"

            rep1 = rb.run_replay(data_dir, out_path=out1, n_seeds=3)
            rep2 = rb.run_replay(data_dir, out_path=out2, n_seeds=3)
            self.assertEqual(out1.read_text(encoding="utf-8"), out2.read_text(encoding="utf-8"))
            self.assertEqual(rep1, rep2)

            # Backward-compatible top-level keys
            for key in ("real", "simulated", "counts", "steps_by_directory", "seeds", "modes"):
                self.assertIn(key, rep1)
            self.assertEqual(rep1["seeds"], 3)
            self.assertEqual(rep1["steps_by_directory"], [24, 18, 0])

            # Zero leakage of real directory names
            serialized = json.dumps(rep1)
            for forbidden in ("private_alice", "private_bob", "private_empty"):
                self.assertNotIn(forbidden, serialized)

            # Anonymous directories mapped in sorted order: alice=dir_00, bob=dir_01, empty=dir_02
            expected_active = {"dir_00": 24, "dir_01": 18}
            self.assertEqual(set(rep1["modes"].keys()), set(rb.MODES))
            action_names = [a.name for a in DEFAULT_ACTION_BANK]

            for mode in rb.MODES:
                self.assertEqual(set(rep1["modes"][mode].keys()), set(rb.POLICY_NAMES))
                for p in rb.POLICY_NAMES:
                    self.assertEqual(set(rep1["modes"][mode][p].keys()), {"mean", "last_40pct"})

                by_dir = rep1["by_mode"][mode]["by_directory"]
                self.assertEqual(set(by_dir.keys()), set(expected_active.keys()))

                for anon_id, n_steps in expected_active.items():
                    entry = by_dir[anon_id]
                    self.assertEqual(entry["steps"], n_steps)
                    self.assertEqual(entry["n_runs"], 3)

                    # Paired differences match policy metric differences
                    paired = entry["paired_diffs"]
                    expected_pairs = {f"{a}_minus_{b}" for a, b in rb.PAIRED_COMPARISONS}
                    self.assertEqual(set(paired.keys()), expected_pairs)
                    for a, b in rb.PAIRED_COMPARISONS:
                        pair = paired[f"{a}_minus_{b}"]
                        self.assertAlmostEqual(
                            pair["mean"],
                            entry["policies"][a]["mean"] - entry["policies"][b]["mean"],
                            delta=1e-3,
                        )
                        self.assertAlmostEqual(
                            pair["last_40pct"],
                            entry["policies"][a]["last_40pct"] - entry["policies"][b]["last_40pct"],
                            delta=1e-3,
                        )
                        self.assertGreaterEqual(pair["std_mean"], 0.0)
                        self.assertGreaterEqual(pair["std_last_40pct"], 0.0)

                    # Action distributions sum correctly and FixedPolicy always picks default
                    dists = entry["action_distributions"]
                    self.assertEqual(set(dists.keys()), set(rb.POLICY_NAMES))
                    for p in rb.POLICY_NAMES:
                        c_map = dists[p]["counts"]
                        f_map = dists[p]["fractions"]
                        self.assertEqual(list(c_map.keys()), action_names)
                        self.assertEqual(sum(c_map.values()), n_steps * 3)
                        self.assertAlmostEqual(sum(f_map.values()), 1.0, delta=1e-3)
                    self.assertEqual(dists["fixed"]["counts"]["balanced_default"], n_steps * 3)
                    self.assertAlmostEqual(dists["fixed"]["fractions"]["balanced_default"], 1.0)

            # Backward-compatible trial() matches run_replay() for single seed
            sessions_alice = rb.load_sessions(data_dir / "private_alice")
            single = rb.trial(sessions_alice, seed=0, mode="signal_proxy")
            self.assertEqual(set(single.keys()), set(rb.POLICY_NAMES))
            for p in rb.POLICY_NAMES:
                self.assertEqual(len(single[p]), 2)

    def test_mood_proxy_depends_on_mood_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a_dir = root / "a"
            b_dir = root / "b"
            _write_csv(a_dir / "s.csv", _make_synthetic_rows(20, mood_fn=lambda i: 1))
            _write_csv(b_dir / "s.csv", _make_synthetic_rows(20, mood_fn=lambda i: 2))
            res_a = rb.run_trial(rb.load_sessions(a_dir), seed=0, mode="mood_proxy")
            res_b = rb.run_trial(rb.load_sessions(b_dir), seed=0, mode="mood_proxy")
            # Fixed action 0 has symmetric eeg_fit=0.05; adaptive policies see mood-driven rewards.
            self.assertNotEqual(res_a["metrics"]["eeg"], res_b["metrics"]["eeg"])

    def test_cli_invocation_from_outside_repo_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = self._build_fixture_dir(root)
            out_path = root / "cli_out.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "replay_eeg_bandit.py"),
                    "--data-dir",
                    str(data_dir),
                    "--out",
                    str(out_path),
                    "--seeds",
                    "2",
                ],
                cwd=str(root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(out_path.exists())
            parsed = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed, json.loads(proc.stdout))
            self.assertEqual(parsed["seeds"], 2)


if __name__ == "__main__":
    unittest.main()
