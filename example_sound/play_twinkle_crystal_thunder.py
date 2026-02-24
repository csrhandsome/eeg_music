"""
水晶雷鸣琴 (Crystal Thunder Harp)
一种不存在的乐器：金属钟声泛音 + 风声气息 + 低频隆隆 + 环形调制的外星质感
使用 signalflow 实时音频图合成
"""

import time
import random

from example_sound.melody_data import TWINKLE_MELODY_SLOW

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


class CrystalThunderHarpSynth:
    """水晶雷鸣琴：虚构乐器合成器"""

    def __init__(self):
        self.graph = AudioGraph()

    def play_note(self, freq: float, duration: float = 0.5, amp: float = 0.3):
        gate = Constant(1)

        # === 层1: FM合成 — 金属钟声（非谐波泛音） ===
        # modulator 频率与 carrier 非整数比 → 产生钟声般的非谐波频谱
        mod_ratio = 1.4142  # √2，故意非整数
        mod_index = SineLFO(0.3, 3.0, 8.0)  # 调制深度缓慢呼吸
        modulator = SineOscillator(freq * mod_ratio) * mod_index * freq
        carrier = SineOscillator(freq + modulator)

        # 加入高次非谐波泛音（模拟金属共振）
        bell_partial = SineOscillator(freq * 2.7563) * 0.15
        bell_partial2 = SineOscillator(freq * 4.1231) * 0.08

        bell_layer = carrier + bell_partial + bell_partial2
        bell_env = ADSREnvelope(0.002, 0.3, 0.4, 0.8, gate=gate)
        bell_layer = bell_layer * bell_env

        # === 层2: 风声气息（滤波噪声） ===
        breath = WhiteNoise() * 0.06
        # 带通滤波：以基频的3倍为中心，模拟管腔共鸣
        breath = BiquadFilter(breath, "band_pass", freq * 3, 2.0)
        breath_env = ADSREnvelope(0.05, 0.2, 0.3, 0.6, gate=gate)
        breath = breath * breath_env

        # === 层3: 低频隆隆（sub-bass rumble） ===
        sub = SineOscillator(freq * 0.25) * 0.2
        # sub 用慢 attack 慢慢涌上来
        sub_env = ADSREnvelope(0.15, 0.4, 0.5, 1.0, gate=gate)
        sub = sub * sub_env

        # === 层4: 环形调制 — 外星质感 ===
        # 用一个与基频无关的低频去调制 bell 层
        ring_mod = SineOscillator(freq * 0.618)  # 黄金比例
        alien = bell_layer * ring_mod * 0.3
        alien_env = ADSREnvelope(0.01, 0.5, 0.2, 0.5, gate=gate)
        alien = alien * alien_env

        # === 混合 ===
        mix = bell_layer * 0.4 + breath + sub + alien

        # 轻微 shimmer：高频颤动
        shimmer = SineLFO(6.0, 0.92, 1.08)
        mix = mix * shimmer

        # 低通：去掉刺耳高频
        mix = BiquadFilter(mix, "low_pass", min(freq * 8, 12000), 0.5)

        # 软饱和
        mix = Tanh(mix * 1.8) * (1 / 1.8)

        # 长混响（allpass chain，比钢琴版更长更湿）
        for delay_ms in [31, 47, 71, 97]:
            wet = AllpassDelay(mix, delay_ms / 1000, 0.35)
            mix = mix * 0.7 + wet * 0.3

        output = mix * amp
        output.play()

        time.sleep(max(0.05, duration - 0.8))
        gate.set_value(0)
        time.sleep(0.8)  # 更长的释放尾巴
        output.stop()


def play_twinkle_star():
    synth = CrystalThunderHarpSynth()
    random.seed(42)

    print("Playing Twinkle Twinkle Little Star (Crystal Thunder Harp)")
    print("=" * 55)

    for i, step in enumerate(TWINKLE_MELODY_SLOW.steps):
        note_num = step.degree
        duration = step.duration
        freq = TWINKLE_MELODY_SLOW.notes.freq(note_num)
        human_duration = duration
        base_amp = 0.25
        if i % 7 == 0:
            base_amp *= 1.15
        if duration >= 1.0:
            base_amp *= 1.1
        human_amp = base_amp * (1.0 + random.uniform(-0.1, 0.1))

        print(
            f"  Note: {note_num} ({freq:.1f} Hz) {human_duration:.2f}s amp={human_amp:.2f}"
        )
        synth.play_note(freq, human_duration, amp=human_amp)

    print("=" * 55)
    print("Done!")


if __name__ == "__main__":
    play_twinkle_star()
