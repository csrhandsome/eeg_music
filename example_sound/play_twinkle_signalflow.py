"""
使用 signalflow 实时音频图合成钢琴音色弹奏小星星
相比 numpy+sounddevice 方案：代码更简洁，延迟更低，效果链原生支持
"""

import time
import random

from example_sound.melody_data import TWINKLE_MELODY

from signalflow import (
    AudioGraph,
    SineOscillator,
    SineLFO,
    ADSREnvelope,
    BiquadFilter,
    AllpassDelay,
    Tanh,
    Constant,
    WhiteNoise,
)


class SignalFlowPianoSynth:
    """基于 signalflow 的钢琴合成器"""

    def __init__(self):
        self.graph = AudioGraph()

    def play_note(self, freq: float, duration: float = 0.5, amp: float = 0.3):
        """播放单个音符：多谐波 + ADSR + 滤波 + 饱和 + 混响"""
        gate = Constant(1)

        # --- 加法合成：基频 + 谐波（含不谐和性） ---
        harmonics = [1.0, 0.5, 0.3, 0.18, 0.1, 0.05]
        tone = Constant(0)
        for i, h_amp in enumerate(harmonics):
            n = i + 1
            inharmonicity = 1.0 + 0.0001 * n * n  # 钢琴弦不谐和性
            # 3 根弦 unison 失谐
            for detune_cents in [-0.5, 0, 0.5]:
                detune_ratio = 2 ** (detune_cents / 1200)
                f = freq * n * inharmonicity * detune_ratio
                tone = tone + SineOscillator(f) * (h_amp / 3)

        # 加一点击键噪声
        noise = WhiteNoise() * 0.02
        noise = BiquadFilter(noise, "high_pass", freq * 2)
        noise_env = ADSREnvelope(0.001, 0.03, 0.0, 0.01, gate=gate)
        tone = tone + noise * noise_env

        # --- 包络 ---
        env = ADSREnvelope(0.008, 0.15, 0.7, 0.4, gate=gate)
        tone = tone * env

        # --- 轻微颤音 ---
        vibrato = SineLFO(4.5, 0.998, 1.002)
        tone = tone * vibrato

        # --- 低通滤波：模拟琴体共鸣 ---
        tone = BiquadFilter(tone, "low_pass", freq * 6, 0.3)

        # --- 软饱和 ---
        tone = Tanh(tone * 1.5) * (1 / 1.5)

        # --- 简单混响（allpass delay 链） ---
        for delay_ms in [23, 37, 53]:
            wet = AllpassDelay(tone, delay_ms / 1000, 0.25)
            tone = tone * 0.8 + wet * 0.2

        # --- 输出 ---
        output = tone * amp
        output.play()

        # 按住 gate 一段时间，然后释放触发 release
        time.sleep(max(0.05, duration - 0.4))
        gate.set_value(0)
        time.sleep(0.4)
        output.stop()


def play_twinkle_star():
    synth = SignalFlowPianoSynth()
    random.seed(42)

    print("Playing Twinkle Twinkle Little Star (SignalFlow Piano)")
    print("=" * 50)

    for i, step in enumerate(TWINKLE_MELODY.steps):
        note_num = step.degree
        duration = step.duration
        freq = TWINKLE_MELODY.notes.freq(note_num)

        # 人性化
        human_duration = duration * (1.0 + random.uniform(-0.08, 0.08))
        base_amp = 0.3
        if i % 7 == 0:
            base_amp *= 1.15
        if duration >= 1.0:
            base_amp *= 1.1
        human_amp = base_amp * (1.0 + random.uniform(-0.1, 0.1))

        print(f"  Note: {note_num} ({freq:.1f} Hz) {human_duration:.2f}s amp={human_amp:.2f}")
        synth.play_note(freq, human_duration, amp=human_amp)

    print("=" * 50)
    print("Done!")


if __name__ == "__main__":
    play_twinkle_star()
