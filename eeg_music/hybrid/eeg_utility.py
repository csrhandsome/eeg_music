"""Stage 4A: EEG incremental-prediction utility gate and IPS/SNIPS estimators."""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression, RidgeCV
from sklearn.metrics import r2_score, roc_auc_score
from sklearn.model_selection import KFold, StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


def _cv_ridge_r2(
    X: np.ndarray,
    y: np.ndarray,
    splits: list[tuple[np.ndarray, np.ndarray]],
    alphas: tuple[float, ...],
) -> float:
    oof = np.empty_like(y, dtype=np.float64)
    for tr, va in splits:
        model = make_pipeline(StandardScaler(), RidgeCV(alphas=list(alphas)))
        model.fit(X[tr], y[tr])
        oof[va] = model.predict(X[va])
    return float(r2_score(y, oof))


def _cv_logreg_auc(
    X: np.ndarray,
    y_bin: np.ndarray,
    splits: list[tuple[np.ndarray, np.ndarray]],
) -> float | None:
    if len(np.unique(y_bin)) < 2:
        return None
    oof = np.empty(y_bin.shape[0], dtype=np.float64)
    for tr, va in splits:
        if len(np.unique(y_bin[tr])) < 2:
            return None
        model = make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=500))
        model.fit(X[tr], y_bin[tr])
        oof[va] = model.predict_proba(X[va])[:, 1]
    return float(roc_auc_score(y_bin, oof))


def evaluate_eeg_utility(
    gm_features: np.ndarray,
    eeg_features: np.ndarray,
    targets: np.ndarray,
    *,
    binary_labels: np.ndarray | None = None,
    n_splits: int = 5,
    n_permutations: int = 100,
    alphas: tuple[float, ...] = (0.1, 1.0, 10.0, 100.0),
    seed: int = 0,
    r2_gain_threshold: float = 0.02,
    p_value_threshold: float = 0.05,
) -> dict[str, Any]:
    """Validate whether EEG adds predictive value beyond gesture + played music.

    Compares cross-validated Ridge R² (and ROC-AUC on binary preference labels) across:
    - ``gesture_music_only``
    - ``gesture_music_plus_eeg``
    - ``gesture_music_plus_shuffled_eeg`` (permutation control)
    """
    X_gm = np.asarray(gm_features, dtype=np.float64)
    X_eeg = np.asarray(eeg_features, dtype=np.float64)
    y = np.asarray(targets, dtype=np.float64).reshape(-1)
    if X_gm.ndim != 2 or X_eeg.ndim != 2:
        raise ValueError("gm_features and eeg_features must be 2D arrays")
    n = y.shape[0]
    if X_gm.shape[0] != n or X_eeg.shape[0] != n:
        raise ValueError("Feature and target sample counts must match")
    if not (np.all(np.isfinite(X_gm)) and np.all(np.isfinite(X_eeg)) and np.all(np.isfinite(y))):
        raise ValueError("Inputs must contain only finite values")

    n_splits = max(2, min(int(n_splits), n))
    kf = KFold(n_splits=n_splits, shuffle=True, random_state=seed)
    splits = list(kf.split(X_gm))

    if binary_labels is not None:
        y_bin = np.asarray(binary_labels, dtype=np.int64).reshape(-1)
    else:
        y_bin = (y >= float(np.median(y))).astype(np.int64)
    if len(np.unique(y_bin)) >= 2 and min(np.bincount(y_bin)) >= n_splits:
        cls_splits = list(
            StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=seed).split(X_gm, y_bin)
        )
    else:
        cls_splits = splits

    X_plus = np.concatenate([X_gm, X_eeg], axis=1)
    r2_gm = _cv_ridge_r2(X_gm, y, splits, alphas)
    r2_plus = _cv_ridge_r2(X_plus, y, splits, alphas)
    auc_gm = _cv_logreg_auc(X_gm, y_bin, cls_splits)
    auc_plus = _cv_logreg_auc(X_plus, y_bin, cls_splits)

    rng = np.random.default_rng(seed)
    perm_r2s: list[float] = []
    perm_aucs: list[float] = []
    for p_idx in range(int(n_permutations)):
        perm = rng.permutation(n)
        X_shuf = np.concatenate([X_gm, X_eeg[perm]], axis=1)
        perm_r2s.append(_cv_ridge_r2(X_shuf, y, splits, alphas))
        if p_idx < min(20, int(n_permutations)):
            a = _cv_logreg_auc(X_shuf, y_bin, cls_splits)
            if a is not None:
                perm_aucs.append(a)

    r2_shuf_mean = float(np.mean(perm_r2s)) if perm_r2s else r2_gm
    r2_shuf_p95 = float(np.percentile(perm_r2s, 95)) if perm_r2s else r2_gm
    auc_shuf_mean = float(np.mean(perm_aucs)) if perm_aucs else None

    exceed_count = sum(1 for val in perm_r2s if val >= r2_plus)
    p_value = (1.0 + exceed_count) / (1.0 + len(perm_r2s))

    delta_r2_gm = r2_plus - r2_gm
    delta_r2_shuf = r2_plus - r2_shuf_mean
    delta_auc_gm = (auc_plus - auc_gm) if (auc_plus is not None and auc_gm is not None) else None
    delta_auc_shuf = (
        (auc_plus - auc_shuf_mean)
        if (auc_plus is not None and auc_shuf_mean is not None)
        else None
    )

    eeg_adds_value = bool(
        delta_r2_gm >= r2_gain_threshold
        and delta_r2_shuf >= r2_gain_threshold
        and p_value < p_value_threshold
    )

    return {
        "n_samples": int(n),
        "n_splits": int(n_splits),
        "n_permutations": int(n_permutations),
        "cv_r2": {
            "gesture_music_only": round(r2_gm, 4),
            "gesture_music_plus_eeg": round(r2_plus, 4),
            "gesture_music_plus_shuffled_eeg": round(r2_shuf_mean, 4),
            "shuffled_eeg_p95": round(r2_shuf_p95, 4),
        },
        "cv_auc": {
            "gesture_music_only": round(auc_gm, 4) if auc_gm is not None else None,
            "gesture_music_plus_eeg": round(auc_plus, 4) if auc_plus is not None else None,
            "gesture_music_plus_shuffled_eeg": round(auc_shuf_mean, 4)
            if auc_shuf_mean is not None
            else None,
        },
        "delta_r2_vs_gm": round(delta_r2_gm, 4),
        "delta_r2_vs_shuffled": round(delta_r2_shuf, 4),
        "delta_auc_vs_gm": round(delta_auc_gm, 4) if delta_auc_gm is not None else None,
        "delta_auc_vs_shuffled": round(delta_auc_shuf, 4) if delta_auc_shuf is not None else None,
        "p_value": round(p_value, 4),
        "eeg_adds_value": eeg_adds_value,
    }


def estimate_ips_policy_value(
    logged_actions: np.ndarray | list[int],
    logged_probs: np.ndarray | list[float],
    logged_rewards: np.ndarray | list[float],
    target_policy_probs: np.ndarray,
    *,
    clip_weight: float | None = None,
) -> dict[str, Any]:
    """Compute IPS, self-normalized SNIPS, and effective sample size (ESS)."""
    actions = np.asarray(logged_actions, dtype=np.int64).reshape(-1)
    p_log = np.asarray(logged_probs, dtype=np.float64).reshape(-1)
    rewards = np.asarray(logged_rewards, dtype=np.float64).reshape(-1)
    p_tgt_mat = np.asarray(target_policy_probs, dtype=np.float64)

    n = actions.shape[0]
    if n == 0:
        raise ValueError("Cannot estimate IPS on empty log")
    if p_log.shape[0] != n or rewards.shape[0] != n or p_tgt_mat.shape[0] != n:
        raise ValueError("Logged arrays and target_policy_probs must share length N")
    if np.any(p_log <= 0.0):
        raise ValueError("All logged propensities must be strictly positive")

    p_tgt = p_tgt_mat[np.arange(n), actions]
    weights = p_tgt / p_log
    if clip_weight is not None:
        weights = np.minimum(weights, float(clip_weight))

    w_sum = float(np.sum(weights))
    w_sq_sum = float(np.sum(weights * weights))
    ips = float(np.mean(weights * rewards))
    snips = float(np.sum(weights * rewards) / w_sum) if w_sum > 1e-12 else 0.0
    ess = float((w_sum * w_sum) / w_sq_sum) if w_sq_sum > 1e-12 else 0.0

    return {
        "n_samples": int(n),
        "ips": round(ips, 4),
        "snips": round(snips, 4),
        "ess": round(ess, 2),
        "ess_fraction": round(ess / float(n), 4),
        "mean_weight": round(float(np.mean(weights)), 4),
        "max_weight": round(float(np.max(weights)), 4),
        "mean_logged_reward": round(float(np.mean(rewards)), 4),
    }
