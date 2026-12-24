"""Stage 4A reproducible simulation benchmark: online policies & EEG utility gate.

Compares ``FixedPolicy``, ``GestureMusicPolicy``, and ``EegAwarePolicy`` across
two regimes:
1. ``informative_eeg``: preference depends on gesture+music AND physiological EEG state
2. ``noise_eeg``: EEG is pure uninformative noise

Run with:
    .venv/bin/python scripts/eval_stage4_online_rl.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eeg_music.hybrid.eeg_utility import (  # noqa: E402
    estimate_ips_policy_value,
    evaluate_eeg_utility,
)
from eeg_music.hybrid.policy import (  # noqa: E402
    DEFAULT_ACTION_BANK,
    EegAwarePolicy,
    FixedPolicy,
    GestureMusicPolicy,
    PolicyObservation,
)

OUT_DIR = REPO_ROOT / "runs" / "hybrid_stage4"


def _sample_context(
    rng: np.random.Generator,
    regime: str,
) -> tuple[PolicyObservation, dict[str, Any]]:
    """Sample a realistic gesture/music/EEG context and latent preference state."""
    # Gesture style: calm hovering vs active switching
    is_hover = bool(rng.random() < 0.5)
    pitch_stab = float(np.clip(rng.normal(0.88 if is_hover else 0.42, 0.10), 0.05, 1.0))
    switch_rate = float(np.clip(rng.normal(0.25 if is_hover else 1.4, 0.25), 0.0, 3.5))
    hover_s = float(np.clip(rng.exponential(3.0 if is_hover else 0.7), 0.0, 12.0))
    active_ratio = float(np.clip(rng.normal(0.90, 0.08), 0.2, 1.0))
    lead_rms = float(np.clip(rng.normal(0.11, 0.025), 0.02, 0.25))
    ai_rms = float(np.clip(rng.normal(0.08, 0.02), 0.01, 0.22))
    compat = float(np.clip(rng.normal(0.65, 0.15), 0.1, 1.0))

    # Latent physiological preference axis: wants_space (+1) vs wants_energy (-1)
    if regime == "informative_eeg":
        latent_calm = float(rng.choice([-1.0, 1.0]))
        att = float(np.clip(50.0 - 26.0 * latent_calm + rng.normal(0.0, 8.0), 0.0, 100.0))
        med = float(np.clip(50.0 + 26.0 * latent_calm + rng.normal(0.0, 8.0), 0.0, 100.0))
        ab_ratio = float(np.clip(np.exp(0.95 * latent_calm + rng.normal(0.0, 0.22)), 0.1, 10.0))
        tb_ratio = float(np.clip(np.exp(0.55 * latent_calm + rng.normal(0.0, 0.22)), 0.1, 10.0))
        d_att = float(np.clip(-15.0 * latent_calm + rng.normal(0.0, 5.0), -50.0, 50.0))
        d_med = float(np.clip(15.0 * latent_calm + rng.normal(0.0, 5.0), -50.0, 50.0))
    else:
        latent_calm = float(rng.choice([-1.0, 1.0]))
        # Pure noise EEG independent of preference
        att = float(np.clip(50.0 + rng.normal(0.0, 22.0), 0.0, 100.0))
        med = float(np.clip(50.0 + rng.normal(0.0, 22.0), 0.0, 100.0))
        ab_ratio = float(np.clip(np.exp(rng.normal(0.0, 0.6)), 0.1, 10.0))
        tb_ratio = float(np.clip(np.exp(rng.normal(0.0, 0.6)), 0.1, 10.0))
        d_att = float(np.clip(rng.normal(0.0, 15.0), -50.0, 50.0))
        d_med = float(np.clip(rng.normal(0.0, 15.0), -50.0, 50.0))

    # Realistic 15% occasional poorSignal > 25 dropouts
    poor_signal = float(rng.uniform(35.0, 120.0) if rng.random() < 0.15 else rng.uniform(0.0, 10.0))

    obs = PolicyObservation(
        pitch_stability=pitch_stab,
        switch_rate=switch_rate,
        hover_duration_s=hover_s,
        active_ratio=active_ratio,
        lead_rms=lead_rms,
        ai_rms=ai_rms,
        lead_to_ai_ratio=lead_rms / max(ai_rms, 1e-4),
        recent_chroma_compat=compat,
        attention=att,
        meditation=med,
        alpha_beta_ratio=ab_ratio,
        theta_beta_ratio=tb_ratio,
        delta_attention=d_att,
        delta_meditation=d_med,
        poor_signal=poor_signal,
    )
    return obs, {"is_hover": is_hover, "latent_calm": latent_calm, "poor_signal": poor_signal}


def _preference_scores(
    action_id: int,
    obs: PolicyObservation,
    latent: dict[str, Any],
    regime: str,
    rng: np.random.Generator,
) -> tuple[float, dict[str, float]]:
    """Simulate enjoyment, control, and collaboration preference feedback."""
    action = DEFAULT_ACTION_BANK[action_id]
    # Gesture+music preference: hovering prefers gentler support, switching prefers tighter follow
    gm_target_gain = 0.50 if latent["is_hover"] else 0.72
    gm_gain_fit = 1.0 - abs(action.ai_gain - gm_target_gain) / 0.50

    if regime == "informative_eeg":
        # Strong physiological modulation: calm state loves quiet space / soft pad;
        # focused state loves rich support / active duet / tight follow.
        wants_space = latent["latent_calm"] > 0
        eeg_preferred = {1, 2} if wants_space else {4, 5, 6}
        eeg_fit = 1.0 if action_id in eeg_preferred else (-0.45 if action_id != 0 else 0.05)
        enjoyment = 0.35 * gm_gain_fit + 0.65 * eeg_fit
        collaboration = 0.30 * gm_gain_fit + 0.70 * eeg_fit
    else:
        # Under noise_eeg, preference depends solely on gesture+music context
        preferred = {1, 2} if latent["is_hover"] else {4, 5}
        gm_fit = 1.0 if action_id in preferred else (-0.25 if action_id != 0 else 0.1)
        enjoyment = 0.45 * gm_gain_fit + 0.55 * gm_fit
        collaboration = 0.40 * gm_gain_fit + 0.60 * gm_fit

    # Control stays high because height->pitch mapping is ALWAYS fixed
    control = 0.92 - 0.08 * max(0.0, action.ai_gain - 0.75)

    reward = float(0.55 * enjoyment + 0.35 * collaboration + 0.10 * control + rng.normal(0.0, 0.08))
    return reward, {
        "enjoyment": float(np.clip(3.0 + 1.8 * enjoyment, 1.0, 5.0)),
        "control": float(np.clip(4.0 + 0.9 * control, 1.0, 5.0)),
        "collaboration": float(np.clip(3.0 + 1.8 * collaboration, 1.0, 5.0)),
    }


def simulate_regime(
    regime: str,
    seeds: tuple[int, ...] = (0, 1, 2, 3, 4),
    n_steps: int = 320,
    n_permutations: int = 100,
) -> dict[str, Any]:
    policy_metrics: dict[str, dict[str, list[float]]] = {
        name: {"cum_reward": [], "late_reward": [], "enjoyment": [], "control": [], "collaboration": []}
        for name in ("fixed", "gesture_music", "eeg_aware")
    }
    utility_gm_rows: list[np.ndarray] = []
    utility_eeg_rows: list[np.ndarray] = []
    utility_targets: list[float] = []
    ips_log: dict[str, list[Any]] = {"actions": [], "probs": [], "rewards": [], "target_probs": []}

    for seed in seeds:
        env_rng = np.random.default_rng(1000 + seed)
        contexts = [_sample_context(env_rng, regime) for _ in range(n_steps)]

        policies = {
            "fixed": FixedPolicy(),
            "gesture_music": GestureMusicPolicy(seed=seed, ucb_alpha=0.30, temperature=0.25, epsilon=0.10),
            "eeg_aware": EegAwarePolicy(seed=seed, ucb_alpha=0.30, temperature=0.25, epsilon=0.10, eeg_l2_reg=3.0),
        }

        for pname, pol in policies.items():
            r_rng = np.random.default_rng(2000 + seed * 17 + hash(pname) % 97)
            rewards: list[float] = []
            enjs: list[float] = []
            ctls: list[float] = []
            cols: list[float] = []

            for step_i, (obs, latent) in enumerate(contexts):
                dec = pol.select_action(obs)
                r, dims = _preference_scores(dec.action_id, obs, latent, regime, r_rng)
                pol.update(obs, dec, r)
                rewards.append(r)
                enjs.append(dims["enjoyment"])
                ctls.append(dims["control"])
                cols.append(dims["collaboration"])

                # Collect clean logged samples for EEG utility gate (from exploratory policy)
                if seed == 0 and pname == "eeg_aware" and dec.eeg_valid:
                    # Target: preference for quiet-space actions (1,2) vs active actions (4,5,6)
                    # measured using an oracle action-conditioned residual for clean gate testing
                    r_space, _ = _preference_scores(1, obs, latent, regime, np.random.default_rng(seed + step_i + 999))
                    r_active, _ = _preference_scores(4, obs, latent, regime, np.random.default_rng(seed + step_i + 1999))
                    eeg_vec, _ = obs.eeg_vector()
                    utility_gm_rows.append(obs.gesture_music_vector())
                    utility_eeg_rows.append(eeg_vec)
                    utility_targets.append(r_space - r_active)

                if seed == 0 and pname == "gesture_music":
                    # Record IPS evaluation comparing uniform logging vs learned policy probs
                    ips_log["actions"].append(dec.action_id)
                    ips_log["probs"].append(dec.prob)
                    ips_log["rewards"].append(r)
                    # Target: deterministic action 0 baseline
                    tgt = np.zeros(len(DEFAULT_ACTION_BANK), dtype=np.float64)
                    tgt[0] = 1.0
                    ips_log["target_probs"].append(tgt)

            late = slice(int(0.6 * n_steps), n_steps)
            policy_metrics[pname]["cum_reward"].append(float(np.sum(rewards)))
            policy_metrics[pname]["late_reward"].append(float(np.mean(rewards[late])))
            policy_metrics[pname]["enjoyment"].append(float(np.mean(enjs[late])))
            policy_metrics[pname]["control"].append(float(np.mean(ctls[late])))
            policy_metrics[pname]["collaboration"].append(float(np.mean(cols[late])))

    utility = evaluate_eeg_utility(
        np.vstack(utility_gm_rows),
        np.vstack(utility_eeg_rows),
        np.asarray(utility_targets),
        n_splits=5,
        n_permutations=n_permutations,
        seed=0,
    )
    ips_check = estimate_ips_policy_value(
        ips_log["actions"],
        ips_log["probs"],
        ips_log["rewards"],
        np.vstack(ips_log["target_probs"]),
        clip_weight=10.0,
    )

    summary = {
        pname: {
            k: round(float(np.mean(vals)), 4)
            for k, vals in metrics.items()
        }
        for pname, metrics in policy_metrics.items()
    }
    return {
        "regime": regime,
        "seeds": list(seeds),
        "n_steps": n_steps,
        "policies": summary,
        "eeg_utility": utility,
        "ips_check_target_fixed": ips_check,
    }


def run_benchmark(out_dir: Path = OUT_DIR) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "action_bank_size": len(DEFAULT_ACTION_BANK),
        "height_to_pitch_invariant": True,
        "regimes": {
            "informative_eeg": simulate_regime("informative_eeg"),
            "noise_eeg": simulate_regime("noise_eeg"),
        },
    }
    report_path = out_dir / "online_rl_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report


def main() -> None:
    report = run_benchmark()
    print(f"[stage4] Report -> {OUT_DIR / 'online_rl_report.json'}")
    for regime, data in report["regimes"].items():
        print(f"=== {regime} ===")
        for pname, stats in data["policies"].items():
            print(
                f"  {pname:14s}: late_r={stats['late_reward']:+.4f} "
                f"cum_r={stats['cum_reward']:+7.2f} "
                f"enj={stats['enjoyment']:.2f} ctl={stats['control']:.2f} col={stats['collaboration']:.2f}"
            )
        u = data["eeg_utility"]
        print(
            f"  EEG utility: r2_gm={u['cv_r2']['gesture_music_only']:.4f} "
            f"r2_plus={u['cv_r2']['gesture_music_plus_eeg']:.4f} "
            f"r2_shuf={u['cv_r2']['gesture_music_plus_shuffled_eeg']:.4f} "
            f"p={u['p_value']:.4f} eeg_adds_value={u['eeg_adds_value']}"
        )


if __name__ == "__main__":
    main()
