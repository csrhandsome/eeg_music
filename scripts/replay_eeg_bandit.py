"""Historical MindWave contexts with synthetic feedback, never a causal user study."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eeg_music.hybrid.policy import (  # noqa: E402
    DEFAULT_ACTION_BANK,
    EegAwarePolicy,
    FixedPolicy,
    GestureMusicPolicy,
)
from scripts.eval_stage4_online_rl import (  # noqa: E402
    _preference_scores,
    _sample_context,
)

DEFAULT_DATA_DIR = ROOT / "data/eeg"
DEFAULT_OUT_PATH = ROOT / "runs/hybrid_stage4/historical_replay.json"
REQUIRED_COLUMNS = (
    "timestamp",
    "attention",
    "meditation",
    "poorSignal",
    "lowAlpha",
    "highAlpha",
    "lowBeta",
    "highBeta",
    "theta",
    "mood",
)
MODES = ("signal_proxy", "mood_proxy", "gesture_only")
POLICY_NAMES = ("fixed", "gesture", "eeg", "shifted")
PAIRED_COMPARISONS = (
    ("eeg", "fixed"),
    ("eeg", "gesture"),
    ("eeg", "shifted"),
    ("gesture", "fixed"),
    ("shifted", "fixed"),
    ("shifted", "gesture"),
)
ACTION_NAMES = tuple(action.name for action in DEFAULT_ACTION_BANK)


def _parse_row(
    row: dict[str, Any],
    poor_signal_max: float = 25.0,
) -> tuple[str, tuple[float, float, float, float, float, float, float, float, float, int] | None]:
    """Parse and validate a single CSV row.

    Returns ``("ok", values)``, ``("quality_rejected", None)``, or ``("invalid", None)``.
    """
    parsed: list[float] = []
    for key in REQUIRED_COLUMNS:
        raw = row.get(key)
        if raw is None:
            return "invalid", None
        text = str(raw).strip()
        if not text:
            return "invalid", None
        try:
            value = float(text)
        except (ValueError, TypeError):
            return "invalid", None
        if not math.isfinite(value):
            return "invalid", None
        parsed.append(value)

    t, att, med, quality, la, ha, lb, hb, theta, mood = parsed
    if not mood.is_integer():
        return "invalid", None
    if not (0.0 < att <= 100.0 and 0.0 < med <= 100.0):
        return "invalid", None
    if la < 0.0 or ha < 0.0 or lb < 0.0 or hb < 0.0 or theta <= 0.0:
        return "invalid", None
    alpha = la + ha
    beta = lb + hb
    if not (alpha > 0.0 and beta > 0.0):
        return "invalid", None
    ab_ratio = alpha / beta
    tb_ratio = theta / beta
    if not (math.isfinite(ab_ratio) and math.isfinite(tb_ratio)):
        return "invalid", None
    if not (0.0 <= quality <= poor_signal_max):
        return "quality_rejected", None
    return "ok", (t, att, med, quality, la, ha, lb, hb, theta, int(mood))


def load_sessions(
    folder: Path,
    counts: Counter[str] | None = None,
    *,
    min_dt: float = 1.0,
    max_gap: float = 2.0,
    poor_signal_max: float = 25.0,
) -> list[list[tuple[dict[str, float], int]]]:
    """Load, validate, quality-gate, and rate-limit EEG sessions from CSV files in ``folder``."""
    if counts is None:
        counts = Counter()
    folder = Path(folder)
    sessions: list[list[tuple[dict[str, float], int]]] = []
    if not folder.is_dir():
        return sessions

    for path in sorted(folder.glob("*.csv")):
        if not path.is_file():
            continue
        counts["files"] += 1
        session: list[tuple[dict[str, float], int]] = []
        previous: tuple[float, float] | None = None
        last_time: float | None = None
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                fieldnames = reader.fieldnames
                if not fieldnames or not set(REQUIRED_COLUMNS).issubset(fieldnames):
                    counts["missing_header_files"] += 1
                    continue
                for row in reader:
                    counts["rows"] += 1
                    status, values = _parse_row(row, poor_signal_max=poor_signal_max)
                    if status != "ok" or values is None:
                        previous = None
                        counts["rejected_rows"] += 1
                        if status == "quality_rejected":
                            counts["quality_rejected_rows"] += 1
                        else:
                            counts["invalid_rows"] += 1
                        continue

                    t, att, med, quality, la, ha, lb, hb, theta, mood = values
                    if last_time is not None:
                        dt = t - last_time
                        if dt < 0.0:
                            previous = None
                            counts["rejected_rows"] += 1
                            counts["non_monotonic_rows"] += 1
                            continue
                        if dt < min_dt:
                            counts["subsampled_rows"] += 1
                            continue

                    if previous is None or (last_time is not None and t - last_time > max_gap):
                        if last_time is not None:
                            counts["breakpoints"] += 1
                        previous = (att, med)

                    beta = lb + hb
                    session.append(
                        (
                            {
                                "attention": att,
                                "meditation": med,
                                "poor_signal": quality,
                                "alpha_beta_ratio": (la + ha) / beta,
                                "theta_beta_ratio": theta / beta,
                                "delta_attention": att - previous[0],
                                "delta_meditation": med - previous[1],
                            },
                            mood,
                        )
                    )
                    previous = (att, med)
                    last_time = t
        except (OSError, UnicodeDecodeError, csv.Error):
            counts["invalid_files"] += 1
            continue

        if session:
            sessions.append(session)
            counts["steps"] += len(session)
    return sessions


def _choose_shift(rng: np.random.Generator, n_samples: int) -> int:
    """Choose a reproducible circular shift for the placebo ``shifted`` policy."""
    if n_samples <= 1:
        return 0
    if n_samples < 4:
        return int(rng.integers(1, n_samples))
    return int(rng.integers(n_samples // 4, (3 * n_samples) // 4))


def run_trial(
    sessions: list[list[tuple[dict[str, float], int]]],
    seed: int,
    mode: str,
) -> dict[str, Any]:
    """Run one seeded replay trial across all four policies on one directory's sessions."""
    if mode not in MODES:
        raise ValueError(f"Unknown mode: {mode!r}; expected one of {MODES}")
    # Each directory starts a fresh learner. Only the selected action earns feedback.
    samples = [item for session in sessions for item in session]
    if not samples:
        raise ValueError("Cannot run replay trial on empty sessions")

    rng = np.random.default_rng(seed)
    shift = _choose_shift(rng, len(samples))
    options = dict(seed=seed, ucb_alpha=0.3, temperature=0.25, epsilon=0.1)
    policies = {
        "fixed": FixedPolicy(),
        "gesture": GestureMusicPolicy(**options),
        "eeg": EegAwarePolicy(**options),
        "shifted": EegAwarePolicy(**options),
    }
    rewards: dict[str, list[float]] = {key: [] for key in POLICY_NAMES}
    action_counts: dict[str, list[int]] = {
        key: [0] * len(DEFAULT_ACTION_BANK) for key in POLICY_NAMES
    }

    for i, (fields, mood) in enumerate(samples):
        obs, latent = _sample_context(rng, "noise_eeg")
        # Hypothetical mapping only. Mood never enters the policy.
        space = mood in (1, 3) if mode == "mood_proxy" else fields["meditation"] > fields["attention"]
        latent["latent_calm"] = 1 if space else -1
        regime = "noise_eeg" if mode == "gesture_only" else "informative_eeg"
        noise_seed = int(rng.integers(2**32))
        shifted_fields = samples[(i - shift) % len(samples)][0]
        for key in POLICY_NAMES:
            policy = policies[key]
            context = replace(obs, **(shifted_fields if key == "shifted" else fields))
            decision = policy.select_action(context)
            reward, _ = _preference_scores(
                decision.action_id,
                context,
                latent,
                regime,
                np.random.default_rng(noise_seed),
            )
            policy.update(context, decision, reward)
            rewards[key].append(float(reward))
            action_counts[key][decision.action_id] += 1

    late_start = int(0.6 * len(samples))
    metrics = {
        name: [float(np.mean(r)), float(np.mean(r[late_start:]))]
        for name, r in rewards.items()
    }
    return {
        "metrics": metrics,
        "action_counts": action_counts,
        "n_steps": len(samples),
        "shift": shift,
    }


def trial(
    sessions: list[list[tuple[dict[str, float], int]]],
    seed: int,
    mode: str,
) -> dict[str, list[float]]:
    """Backward-compatible wrapper returning ``{policy: [mean, last_40pct]}``."""
    return run_trial(sessions, seed, mode)["metrics"]


def _summarize_runs(
    runs: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]], dict[str, dict[str, dict[str, Any]]]]:
    """Aggregate policy rewards, paired differences, and action distributions across runs."""
    if not runs:
        return {}, {}, {}

    policies_summary: dict[str, dict[str, float]] = {}
    action_distributions: dict[str, dict[str, dict[str, Any]]] = {}
    for key in POLICY_NAMES:
        means = np.mean([r["metrics"][key] for r in runs], axis=0)
        policies_summary[key] = {
            "mean": round(float(means[0]), 4),
            "last_40pct": round(float(means[1]), 4),
        }
        total_counts = np.sum([r["action_counts"][key] for r in runs], axis=0)
        total = int(np.sum(total_counts))
        action_distributions[key] = {
            "counts": {name: int(c) for name, c in zip(ACTION_NAMES, total_counts)},
            "fractions": {
                name: round(float(c / total), 4) if total > 0 else 0.0
                for name, c in zip(ACTION_NAMES, total_counts)
            },
        }

    paired_diffs: dict[str, dict[str, float]] = {}
    for a, b in PAIRED_COMPARISONS:
        diffs_mean = [r["metrics"][a][0] - r["metrics"][b][0] for r in runs]
        diffs_late = [r["metrics"][a][1] - r["metrics"][b][1] for r in runs]
        paired_diffs[f"{a}_minus_{b}"] = {
            "mean": round(float(np.mean(diffs_mean)), 4),
            "last_40pct": round(float(np.mean(diffs_late)), 4),
            "std_mean": round(float(np.std(diffs_mean, ddof=0)), 4),
            "std_last_40pct": round(float(np.std(diffs_late, ddof=0)), 4),
        }

    return policies_summary, paired_diffs, action_distributions


def run_replay(
    data_dir: Path = DEFAULT_DATA_DIR,
    out_path: Path | None = DEFAULT_OUT_PATH,
    *,
    n_seeds: int = 5,
    min_dt: float = 1.0,
    max_gap: float = 2.0,
    poor_signal_max: float = 25.0,
) -> dict[str, Any]:
    """Run historical EEG replay across anonymous subdirectories under ``data_dir``."""
    if n_seeds <= 0:
        raise ValueError("n_seeds must be positive")
    if min_dt < 0.0:
        raise ValueError("min_dt must be non-negative")
    if max_gap < min_dt:
        raise ValueError("max_gap must be >= min_dt")
    if poor_signal_max < 0.0:
        raise ValueError("poor_signal_max must be non-negative")

    data_dir = Path(data_dir)
    if not data_dir.exists() or not data_dir.is_dir():
        raise FileNotFoundError(f"EEG data directory not found: {data_dir}")

    counts: Counter[str] = Counter()
    folders = sorted(path for path in data_dir.iterdir() if path.is_dir())
    directory_entries: list[tuple[str, list[list[tuple[dict[str, float], int]]]]] = []
    directory_meta: list[dict[str, Any]] = []
    steps_by_directory: list[int] = []

    for idx, folder in enumerate(folders):
        anon_id = f"dir_{idx:02d}"
        dir_counts: Counter[str] = Counter()
        sessions = load_sessions(
            folder,
            dir_counts,
            min_dt=min_dt,
            max_gap=max_gap,
            poor_signal_max=poor_signal_max,
        )
        counts.update(dir_counts)
        steps = sum(len(s) for s in sessions)
        steps_by_directory.append(steps)
        skipped = steps == 0
        if skipped:
            counts["empty_directories"] += 1
        directory_meta.append(
            {
                "id": anon_id,
                "steps": steps,
                "sessions": len(sessions),
                "files": int(dir_counts["files"]),
                "rejected_rows": int(dir_counts["rejected_rows"]),
                "skipped": skipped,
            }
        )
        if not skipped:
            directory_entries.append((anon_id, sessions))

    counts_dict = {
        "files": int(counts["files"]),
        "rows": int(counts["rows"]),
        "rejected_rows": int(counts["rejected_rows"]),
        "steps": int(counts["steps"]),
        "invalid_rows": int(counts["invalid_rows"]),
        "quality_rejected_rows": int(counts["quality_rejected_rows"]),
        "non_monotonic_rows": int(counts["non_monotonic_rows"]),
        "subsampled_rows": int(counts["subsampled_rows"]),
        "breakpoints": int(counts["breakpoints"]),
        "missing_header_files": int(counts["missing_header_files"]),
        "invalid_files": int(counts["invalid_files"]),
        "empty_directories": int(counts["empty_directories"]),
    }

    report: dict[str, Any] = {
        "real": "EEG and mood",
        "simulated": "gesture, music and all rewards",
        "counts": counts_dict,
        "steps_by_directory": steps_by_directory,
        "seeds": int(n_seeds),
        "modes": {},
        "action_bank": [
            {"action_id": action.action_id, "name": action.name}
            for action in DEFAULT_ACTION_BANK
        ],
        "directories": directory_meta,
        "by_mode": {},
    }

    for mode in MODES:
        all_runs: list[dict[str, Any]] = []
        by_directory: dict[str, Any] = {}
        for anon_id, sessions in directory_entries:
            dir_runs = [run_trial(sessions, seed, mode) for seed in range(n_seeds)]
            all_runs.extend(dir_runs)
            policies_sum, paired_sum, action_sum = _summarize_runs(dir_runs)
            by_directory[anon_id] = {
                "steps": sum(len(s) for s in sessions),
                "n_runs": len(dir_runs),
                "policies": policies_sum,
                "paired_diffs": paired_sum,
                "action_distributions": action_sum,
            }
        overall_policies, overall_paired, overall_actions = _summarize_runs(all_runs)
        report["modes"][mode] = overall_policies
        report["by_mode"][mode] = {
            "paired_diffs": overall_paired,
            "action_distributions": overall_actions,
            "by_directory": by_directory,
        }

    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Replay historical MindWave EEG contexts with synthetic bandit feedback."
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--min-dt", type=float, default=1.0)
    parser.add_argument("--max-gap", type=float, default=2.0)
    parser.add_argument("--poor-signal-max", type=float, default=25.0)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    report = run_replay(
        data_dir=args.data_dir,
        out_path=args.out,
        n_seeds=args.seeds,
        min_dt=args.min_dt,
        max_gap=args.max_gap,
        poor_signal_max=args.poor_signal_max,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
