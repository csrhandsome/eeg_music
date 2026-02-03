from __future__ import annotations


def clamp(value: float, min_value: float, max_value: float) -> float:
    if value < min_value:
        return min_value
    if value > max_value:
        return max_value
    return value


def min_max_norm(value: float, min_value: float, max_value: float, clip: bool = True) -> float:
    if max_value == min_value:
        return 0.0
    norm = (value - min_value) / (max_value - min_value)
    return clamp(norm, 0.0, 1.0) if clip else norm


def symmetric_norm(value: float, max_abs: float, clip: bool = True) -> float:
    if max_abs <= 0:
        return 0.0
    norm = value / max_abs
    return clamp(norm, -1.0, 1.0) if clip else norm


def safe_div(numerator: float, denominator: float, eps: float = 1e-6) -> float:
    return numerator / (denominator + eps)
