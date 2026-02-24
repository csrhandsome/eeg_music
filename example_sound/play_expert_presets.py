"""
逐个试听 EXPERT_PRESETS 的音色。
"""

from __future__ import annotations

import time

import numpy as np

from eeg_music.audio.modular_synth import ModularSynth
from eeg_music.audio.type import ModularAction


EXPERT_PRESET_NAMES = [
    "abyss_pad",
    "crystal_pluck",
    "lofi_wobble",
    "dreamy_rhodes",
    "arcade_lead",
    "ghost_flute",
    "metal_chime",
    "neuro_pulsar",
]

EXPERT_PRESETS: np.ndarray = np.array(
    [
        # 0 abyss_pad: 温暖底色 + 暗滤波 + 大空间 + 轻微呼吸
        [1.0, 0.65, 1.0, 0.55, 0.0, 0.30, 1.0, 0.22, 1.0, 0.82, 1.0, 0.22],
        # 1 crystal_pluck: 偏纯正弦 + 窄PWM攻击 + 明亮噪声点击 + 中短空间
        [1.0, 0.88, 1.0, 0.18, 1.0, 0.75, 1.0, 0.93, 1.0, 0.38, 0.0, 0.50],
        # 2 lofi_wobble: 方波主体 + 低截止 + 明显慢摆动
        [1.0, 0.55, 1.0, 0.62, 0.0, 0.40, 1.0, 0.24, 1.0, 0.18, 1.0, 0.72],
        # 3 dreamy_rhodes: 正弦/方波混合 + 中高滤波 + 柔和空间 + 轻微律动
        [1.0, 0.45, 1.0, 0.46, 0.0, 0.30, 1.0, 0.58, 1.0, 0.46, 1.0, 0.28],
        # 4 arcade_lead: 稳定亮音前景，窄脉宽 + 全开滤波，几乎干声
        [1.0, 0.86, 1.0, 0.12, 0.0, 0.20, 1.0, 0.98, 0.0, 0.50, 0.0, 0.50],
        # 5 ghost_flute: 纯净主音 + 轻气息 + 高频通透 + 深空间 + 慢颤
        [1.0, 0.96, 0.0, 0.50, 1.0, 0.35, 1.0, 0.72, 1.0, 0.86, 1.0, 0.18],
        # 6 metal_chime: 高泛音 + 噪声金属边缘 + 明亮截止 + 轻空间
        [1.0, 0.08, 1.0, 0.22, 1.0, 0.82, 1.0, 0.88, 1.0, 0.32, 0.0, 0.50],
        # 7 neuro_pulsar: 暗滤波 + 快速幅度切分 + 冷硬脉冲感
        [1.0, 0.52, 1.0, 0.16, 1.0, 0.25, 1.0, 0.12, 0.0, 0.50, 1.0, 0.95],
    ],
    dtype=np.float64,
)


def play_expert_presets() -> None:
    synth = ModularSynth()
    test_notes = [220.00, 440.00]  # A3, A4（同名音，方便横向比较音色）

    print("Playing EXPERT_PRESETS one by one...")
    print("=" * 72)
    for i, preset in enumerate(EXPERT_PRESETS):
        name = EXPERT_PRESET_NAMES[i] if i < len(EXPERT_PRESET_NAMES) else f"preset_{i}"
        action = ModularAction.from_array(preset)
        print(f"[{i}] {name}")
        print(action)

        for freq in test_notes:
            synth.play_note(freq=freq, action=action, duration=1.1, amp=0.58)
        time.sleep(0.30)
        print("-" * 72)

    print("Done.")


if __name__ == "__main__":
    play_expert_presets()
