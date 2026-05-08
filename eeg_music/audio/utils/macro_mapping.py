"""
4D Macro → 12D ModularAction 映射

RL 只需学习 4 个正交的感知维度，映射函数负责展开成 12D 模块配置。
四个维度：
  complexity [0,1] — 音色复杂度（几个声源叠加、泛音丰富度）
  brightness [0,1] — 明暗（滤波截止、噪声亮度、泛音可见度）
  space      [0,1] — 空间感（混响干湿）
  movement   [0,1] — 律动感（LFO 调制深度、脉宽微颤）
"""

from __future__ import annotations

import numpy as np

from eeg_music.audio.type import MacroAction


def macro_to_action(macro: MacroAction) -> np.ndarray:
    """
    将 MacroAction (4D) 映射为 12D ModularAction 数组。

    Returns:
        12D np.ndarray [gate0,param0, ..., gate5,param5]
    """
    c = float(np.clip(macro.complexity, 0.0, 1.0))
    b = float(np.clip(macro.brightness, 0.0, 1.0))
    s = float(np.clip(macro.space, 0.0, 1.0))
    m = float(np.clip(macro.movement, 0.0, 1.0))

    # ---- Slot 0: 正弦谐波 (始终开启，是基底音色) ----
    sine_gate = 1.0
    # richness: 1=纯音, 0=丰富泛音
    # complexity 高 → 泛音丰富(richness↓)，brightness 高 → 高次泛音更可见(richness↓)
    sine_richness = max(0.0, 1.0 - c ** 1.5 * 0.7 - b * 0.3)

    # ---- Slot 1: 方波/脉冲 (complexity > 0.3 激活) ----
    square_gate = 1.0 if c > 0.3 else 0.0
    # 脉宽：complexity 越高越窄(更尖锐)，movement 加入微颤
    base_width = float(np.interp(c, [0.3, 1.0], [0.5, 0.08]))
    square_width = float(np.clip(base_width + m * 0.04 * np.sin(c * 20), 0.05, 0.9))

    # ---- Slot 2: 噪声层 (complexity > 0.6 激活) ----
    noise_gate = 1.0 if c > 0.6 else 0.0
    # 噪声亮度主要由 brightness 驱动，complexity 控制强度
    noise_raw = float(np.interp(c, [0.6, 1.0], [0.0, 1.0]))
    noise_brightness = 0.15 + 0.85 * (noise_raw ** 2) * (0.3 + 0.7 * b)

    # 交互：噪声极强时压制正弦泛音，防止糊成一团
    if c > 0.85 and noise_gate > 0.5:
        sine_richness = float(np.interp(c, [0.85, 1.0], [sine_richness, 0.4]))

    # ---- Slot 3: 低通滤波 (始终开启，brightness 的主控) ----
    lpf_gate = 1.0
    # b=0 → 很闷(cutoff=0.05)，b=1 → 全开(cutoff=0.95)
    # 用 S 曲线让中间区域更敏感
    lpf_cutoff = float(0.05 + 0.9 / (1.0 + np.exp(-8 * (b - 0.5))))

    # ---- Slot 4: 延迟混响 (space > 0.15 激活) ----
    reverb_gate = 1.0 if s > 0.15 else 0.0
    reverb_wet = float(np.interp(s, [0.15, 1.0], [0.05, 0.85]))

    # ---- Slot 5: LFO 调制 (movement > 0.15 激活) ----
    lfo_gate = 1.0 if m > 0.15 else 0.0
    lfo_depth = float(np.interp(m, [0.15, 1.0], [0.05, 0.9]))

    return np.array([
        sine_gate, sine_richness,
        square_gate, square_width,
        noise_gate, noise_brightness,
        lpf_gate, lpf_cutoff,
        reverb_gate, reverb_wet,
        lfo_gate, lfo_depth,
    ], dtype=np.float64)
