"""
使用 ModularSynth + PresetAction (8D 随机权重) 弹奏小星星。
RL Agent 的 action 是 8 个专家预设的偏好权重，softmax 插值后永远好听。
"""

from __future__ import annotations

import numpy as np

from eeg_music.audio.modular_synth import ModularSynth
from eeg_music.audio.type import PresetAction

from example_sound.melody_data import TWINKLE_MELODY


def play_twinkle_modular_macro() -> None:
    synth = ModularSynth()
    rng = np.random.default_rng(42)
    print("Playing Twinkle Twinkle Little Star (ModularSynth — PresetAction 8D Random)")
    print("=" * 65)

    for i, step in enumerate(TWINKLE_MELODY.steps):
        freq = TWINKLE_MELODY.notes.freq(step.degree)
        action = PresetAction(weights=rng.standard_normal(8))
        mod = action.to_modular()
        print(
            f"  Note {i + 1:02d}: freq={freq:.0f}Hz  {action}  "
            f"active={mod.active_slots}"
        )
        synth.play_note(freq=freq, action=action, duration=step.duration, amp=0.35)

    print("=" * 65)
    print("Done!")


if __name__ == "__main__":
    play_twinkle_modular_macro()
