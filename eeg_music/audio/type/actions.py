from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class MacroAction:
    """RL 输出的 4D 感知动作。"""

    complexity: float = 0.5  # 音色复杂度 [0,1] 简→繁
    brightness: float = 0.5  # 明暗 [0,1] 暗→亮
    space: float = 0.5       # 空间感 [0,1] 干→湿
    movement: float = 0.5    # 律动感 [0,1] 静→动

    @classmethod
    def from_array(cls, arr) -> MacroAction:
        a = np.clip(np.asarray(arr, dtype=np.float64), 0.0, 1.0)
        return cls(*a[:4])

    def to_array(self) -> np.ndarray:
        return np.array(
            [self.complexity, self.brightness, self.space, self.movement],
            dtype=np.float64,
        )

    def __repr__(self) -> str:
        return (
            f"MacroAction(complexity={self.complexity:.2f}, "
            f"brightness={self.brightness:.2f}, "
            f"space={self.space:.2f}, "
            f"movement={self.movement:.2f})"
        )


@dataclass
class ModularAction:
    """12D action 的结构化表示，方便可视化和调试。"""

    # Slot 0: 正弦谐波
    sine_gate: float = 0.0  # >0.5 激活
    sine_richness: float = 0.5  # 1=纯音, 0=丰富泛音

    # Slot 1: 方波/脉冲
    square_gate: float = 0.0
    square_width: float = 0.5  # 脉宽 (音色锐度)

    # Slot 2: 噪声层
    noise_gate: float = 0.0
    noise_brightness: float = 0.5  # 暗→亮

    # Slot 3: 低通滤波
    lpf_gate: float = 0.0
    lpf_cutoff: float = 0.5  # 闷→亮

    # Slot 4: 延迟混响
    reverb_gate: float = 0.0
    reverb_wet: float = 0.5  # 干→湿

    # Slot 5: LFO 调制
    lfo_gate: float = 0.0
    lfo_depth: float = 0.5  # 静→动

    @classmethod
    def from_array(cls, arr) -> ModularAction:
        a = np.clip(np.asarray(arr, dtype=np.float64), 0.0, 1.0)
        return cls(*a[:12])

    @classmethod
    def from_macro(cls, macro: MacroAction) -> ModularAction:
        """从 4D MacroAction 映射生成 ModularAction。"""
        from eeg_music.audio.utils.macro_mapping import macro_to_action

        return cls.from_array(macro_to_action(macro))

    def to_array(self) -> np.ndarray:
        return np.array(
            [
                self.sine_gate, self.sine_richness,
                self.square_gate, self.square_width,
                self.noise_gate, self.noise_brightness,
                self.lpf_gate, self.lpf_cutoff,
                self.reverb_gate, self.reverb_wet,
                self.lfo_gate, self.lfo_depth,
            ],
            dtype=np.float64,
        )

    @property
    def active_slots(self) -> list[str]:
        names = ["sine", "square", "noise", "lpf", "reverb", "lfo"]
        arr = self.to_array()
        return [names[i] for i in range(6) if arr[i * 2] > 0.5]

    def __repr__(self) -> str:
        lines = [f"ModularAction(active={self.active_slots})"]
        slots = [
            ("sine", self.sine_gate, self.sine_richness, "richness"),
            ("square", self.square_gate, self.square_width, "width"),
            ("noise", self.noise_gate, self.noise_brightness, "brightness"),
            ("lpf", self.lpf_gate, self.lpf_cutoff, "cutoff"),
            ("reverb", self.reverb_gate, self.reverb_wet, "wet"),
            ("lfo", self.lfo_gate, self.lfo_depth, "depth"),
        ]
        for name, gate, param, param_name in slots:
            on = "ON " if gate > 0.5 else "off"
            lines.append(f"  {name:7s} [{on}] {param_name}={param:.2f}")
        return "\n".join(lines)


# ============================================================
# 8 个专家预设（Expert Presets）
# RL 通过 PresetAction (8D softmax 权重) 在这些之间插值
# ============================================================

PRESET_NAMES: list[str] = [
    "abyss_pad",        # 0: 幽深海底 — 温暖深邃的持续音
    "crystal_pluck",    # 1: 碎钻星光 — 清脆空灵颗粒感
    "lofi_wobble",      # 2: 褪色磁带 — 复古毛茸茸颤音
    "dreamy_rhodes",    # 3: 呼吸电钢 — 弹性 wah 动态
    "arcade_lead",      # 4: 纯粹红白机 — 干瘪直接 8-bit
    "ghost_flute",      # 5: 幽谷气鸣 — 有机风声木管
    "metal_chime",      # 6: 锈蚀金属钟 — 冰冷不协和拍频
    "neuro_pulsar",     # 7: 神经脉冲低音 — 黑暗驱动力
]

# 每行 12D: [sine_g, sine_p, sq_g, sq_p, noise_g, noise_p, lpf_g, lpf_p, rev_g, rev_p, lfo_g, lfo_p]
EXPERT_PRESETS: np.ndarray = np.array([
    # 0 abyss_pad: unison宽失谐 + 滤波闷暗 + chorus空间
    [1.0, 0.9,  0.0, 0.5,  0.0, 0.5,  1.0, 0.15,  1.0, 0.7,  0.0, 0.5],
    # 1 crystal_pluck: unison纯净 + 气息高亮 + 滤波全开 + chorus
    [1.0, 0.05, 0.0, 0.5,  1.0, 0.9,  1.0, 0.95,  1.0, 0.6,  0.0, 0.5],
    # 2 lofi_wobble: PWM方波 + 滤波中低 + LFO扫频
    [0.0, 0.5,  1.0, 0.7,  0.0, 0.5,  1.0, 0.3,   0.0, 0.5,  1.0, 0.5],
    # 3 dreamy_rhodes: unison + PWM + 滤波中高 + LFO呼吸
    [1.0, 0.3,  1.0, 0.4,  0.0, 0.5,  1.0, 0.6,   1.0, 0.4,  1.0, 0.6],
    # 4 arcade_lead: PWM窄脉宽 + 滤波全开 + 无效果
    [0.0, 0.5,  1.0, 0.1,  0.0, 0.5,  1.0, 1.0,   0.0, 0.5,  0.0, 0.5],
    # 5 ghost_flute: 气息长共鸣 + chorus + LFO慢颤
    [0.0, 0.5,  0.0, 0.5,  1.0, 0.4,  0.0, 0.5,   1.0, 0.8,  1.0, 0.2],
    # 6 metal_chime: unison极宽失谐 + 气息短 + 滤波高
    [1.0, 1.0,  0.0, 0.5,  1.0, 0.8,  1.0, 0.85,  0.0, 0.5,  0.0, 0.5],
    # 7 neuro_pulsar: unison + PWM + 滤波极闷 + LFO快切
    [1.0, 0.6,  1.0, 0.2,  0.0, 0.5,  1.0, 0.05,  0.0, 0.5,  1.0, 0.95],
], dtype=np.float64)


@dataclass
class PresetAction:
    """
    RL 输出的 8D 动作：对 8 个专家预设的偏好权重。
    经 softmax 归一化后加权插值为 12D ModularAction。
    """

    weights: np.ndarray = field(
        default_factory=lambda: np.full(8, 1.0 / 8)
    )

    @classmethod
    def from_array(cls, arr) -> PresetAction:
        a = np.asarray(arr, dtype=np.float64)[:8]
        return cls(weights=a)

    def to_array(self) -> np.ndarray:
        return self.weights.copy()

    def to_modular(self) -> ModularAction:
        """softmax 归一化 → 加权插值 8 个专家 → ModularAction。"""
        # 数值稳定 softmax
        w = self.weights - self.weights.max()
        exp_w = np.exp(w)
        probs = exp_w / exp_w.sum()
        # 加权插值
        blended = probs @ EXPERT_PRESETS  # (8,) @ (8,12) → (12,)
        return ModularAction.from_array(blended)

    @property
    def top_presets(self) -> list[str]:
        """返回权重最高的前 3 个预设名。"""
        w = self.weights - self.weights.max()
        exp_w = np.exp(w)
        probs = exp_w / exp_w.sum()
        top3 = np.argsort(probs)[-3:][::-1]
        return [f"{PRESET_NAMES[i]}({probs[i]:.0%})" for i in top3]

    def __repr__(self) -> str:
        return f"PresetAction(top={self.top_presets})"
