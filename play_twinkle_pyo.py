"""
方案1: 使用纯 numpy + sounddevice 合成钢琴+吉他混合音色弹奏小星星
通过加法合成模拟两种乐器的谐波特征并混合
"""

import numpy as np
import sounddevice as sd


class PianoGuitarSynth:
    """钢琴+吉他混合音色合成器"""

    def __init__(self, sample_rate: int = 44100, piano_weight: float = 1):
        """
        Args:
            sample_rate: 采样率
            piano_weight: 钢琴音色权重 (0-1)，吉他权重为 1 - piano_weight
        """
        self.sample_rate = sample_rate
        self.piano_weight = piano_weight
        self.guitar_weight = 1.0 - piano_weight

    def _adsr_envelope(
        self,
        n_samples: int,
        attack: float,
        decay: float,
        sustain: float,
        release: float,
    ) -> np.ndarray:
        """生成 ADSR 包络"""
        sr = self.sample_rate
        attack_samples = int(attack * sr)
        decay_samples = int(decay * sr)
        release_samples = int(release * sr)
        sustain_samples = n_samples - attack_samples - decay_samples - release_samples

        if sustain_samples < 0:
            # 时间太短，简化包络
            env = np.linspace(0, 1, n_samples // 2)
            env = np.concatenate([env, np.linspace(1, 0, n_samples - len(env))])
            return env

        # Attack
        attack_env = np.linspace(0, 1, attack_samples)
        # Decay
        decay_env = np.linspace(1, sustain, decay_samples)
        # Sustain
        sustain_env = np.ones(sustain_samples) * sustain
        # Release
        release_env = np.linspace(sustain, 0, release_samples)

        return np.concatenate([attack_env, decay_env, sustain_env, release_env])

    def _piano_sound(self, freq: float, duration: float, amp: float) -> np.ndarray:
        """生成钢琴音色：Unison + Modulation + Effects"""
        n_samples = int(duration * self.sample_rate)
        t = np.linspace(0, duration, n_samples, dtype=np.float32)

        sound = np.zeros(n_samples, dtype=np.float32)

        # ========== 1. UNISON: 多个略微失谐的振荡器 ==========
        # 模拟钢琴每个键有 3 根弦（中高音区）
        unison_detunes = [-0.5, 0, 0.5]  # 以 cents 为单位的失谐
        unison_count = len(unison_detunes)

        # 谐波结构
        harmonic_amps = [1.0, 0.5, 0.3, 0.18, 0.1, 0.05, 0.025]

        for detune_cents in unison_detunes:
            # 将 cents 转换为频率比例
            detune_ratio = 2 ** (detune_cents / 1200)
            detuned_freq = freq * detune_ratio

            for i, h_amp in enumerate(harmonic_amps):
                harmonic_num = i + 1
                # 钢琴弦的不谐和性
                inharmonicity = 1.0 + 0.0001 * harmonic_num * harmonic_num
                actual_freq = detuned_freq * harmonic_num * inharmonicity

                # 高次泛音衰减更快
                decay_rate = 0.6 + i * 0.25
                harmonic_env = np.exp(-decay_rate * t / duration)

                sound += (
                    (h_amp / unison_count)
                    * np.sin(2 * np.pi * actual_freq * t)
                    * harmonic_env
                )

        # ========== 2. MODULATION: LFO 让声音"活"起来 ==========
        # 轻微的音高颤动 (模拟琴弦振动的不稳定)
        vibrato_freq = 4.5  # Hz
        vibrato_depth = 0.002  # 很轻微
        vibrato = 1.0 + vibrato_depth * np.sin(2 * np.pi * vibrato_freq * t)

        # 轻微的音量颤动
        tremolo_freq = 3.0
        tremolo_depth = 0.03
        tremolo = 1.0 + tremolo_depth * np.sin(2 * np.pi * tremolo_freq * t)

        sound = sound * vibrato * tremolo

        # ========== 3. ENVELOPE: 钢琴特有的包络 ==========
        attack_time = 0.008
        decay_time = 0.15
        sustain_level = 0.75
        release_time = 0.4

        attack_samples = int(attack_time * self.sample_rate)
        decay_samples = int(decay_time * self.sample_rate)
        release_samples = int(release_time * self.sample_rate)
        sustain_samples = n_samples - attack_samples - decay_samples - release_samples

        if sustain_samples < 0:
            envelope = np.exp(-0.8 * t / duration)
            envelope[: min(attack_samples, n_samples)] *= np.linspace(
                0, 1, min(attack_samples, n_samples)
            )
        else:
            attack_env = np.linspace(0, 1, attack_samples)
            decay_env = np.linspace(1, sustain_level, decay_samples)
            sustain_env = np.ones(sustain_samples) * sustain_level
            release_env = sustain_level * np.exp(
                -2.5 * np.linspace(0, 1, release_samples)
            )
            envelope = np.concatenate([attack_env, decay_env, sustain_env, release_env])

        if len(envelope) < n_samples:
            envelope = np.pad(
                envelope, (0, n_samples - len(envelope)), constant_values=0
            )
        elif len(envelope) > n_samples:
            envelope = envelope[:n_samples]

        sound = sound * envelope

        # ========== 4. EFFECTS ==========
        # 4a. Soft Saturation (温暖的饱和)
        sound = np.tanh(sound * 1.5) / 1.5

        # 4b. Chorus (合唱效果 - 让声音更宽)
        chorus_delay_ms = 15
        chorus_depth_ms = 3
        chorus_rate = 1.2
        delay_samples = int(chorus_delay_ms * self.sample_rate / 1000)
        depth_samples = int(chorus_depth_ms * self.sample_rate / 1000)

        chorus_lfo = np.sin(2 * np.pi * chorus_rate * t)
        chorus_out = np.zeros_like(sound)
        for i in range(n_samples):
            delay = int(delay_samples + depth_samples * chorus_lfo[i])
            if i - delay >= 0:
                chorus_out[i] = sound[i] * 0.7 + sound[i - delay] * 0.3

        sound = chorus_out

        # 4c. Simple Reverb (简单混响 - 空间感)
        reverb_decay = 0.3
        reverb_delays = [int(d * self.sample_rate / 1000) for d in [23, 37, 53, 71]]
        reverb_out = sound.copy()
        for delay in reverb_delays:
            delayed = np.zeros_like(sound)
            if delay < n_samples:
                delayed[delay:] = sound[:-delay] * reverb_decay
            reverb_out += delayed
            reverb_decay *= 0.6

        sound = reverb_out * 0.7  # 混合干湿比

        return sound * amp

    def _guitar_sound(self, freq: float, duration: float, amp: float) -> np.ndarray:
        """生成吉他音色：拨弦感，有明显的弦振动特征"""
        n_samples = int(duration * self.sample_rate)
        t = np.linspace(0, duration, n_samples, dtype=np.float32)

        # 吉他谐波分布：2、3次谐波突出，模拟弦振动
        harmonic_amps = [1.0, 0.9, 0.7, 0.3, 0.2, 0.1]

        sound = np.zeros(n_samples, dtype=np.float32)
        for i, h_amp in enumerate(harmonic_amps):
            sound += h_amp * np.sin(2 * np.pi * freq * (i + 1) * t)

        # 添加轻微的非谐波成分（模拟弦的不完美振动）
        inharmonic = 0.05 * np.sin(2 * np.pi * freq * 1.002 * t)
        sound += inharmonic

        # 吉他包络：快速起音，线性衰减后保持
        envelope = self._adsr_envelope(
            n_samples, attack=0.002, decay=0.3, sustain=0.5, release=0.2
        )

        # 添加轻微的颤音效果
        vibrato = 1.0 + 0.003 * np.sin(2 * np.pi * 5 * t)
        sound = sound * vibrato

        return sound * envelope * amp

    def play_note(self, freq: float, duration: float = 0.5, amp: float = 0.3):
        """播放一个混合音色的音符"""
        piano = self._piano_sound(freq, duration, self.piano_weight)
        guitar = self._guitar_sound(freq, duration, self.guitar_weight)

        # 混合
        mixed = (piano + guitar) * amp

        # 归一化
        max_val = np.max(np.abs(mixed))
        if max_val > 0.95:
            mixed = mixed * 0.95 / max_val

        # 播放
        sd.play(mixed, self.sample_rate)
        sd.wait()


def play_twinkle_star():
    """弹奏小星星"""
    # 音符频率映射 (C大调)
    notes = {
        1: 261.63,  # C4
        2: 293.66,  # D4
        3: 329.63,  # E4
        4: 349.23,  # F4
        5: 392.00,  # G4
        6: 440.00,  # A4
    }

    # 小星星旋律
    melody = [
        (1, 0.5),
        (1, 0.5),
        (5, 0.5),
        (5, 0.5),
        (6, 0.5),
        (6, 0.5),
        (5, 1.0),
        (4, 0.5),
        (4, 0.5),
        (3, 0.5),
        (3, 0.5),
        (2, 0.5),
        (2, 0.5),
        (1, 1.0),
        (5, 0.5),
        (5, 0.5),
        (4, 0.5),
        (4, 0.5),
        (3, 0.5),
        (3, 0.5),
        (2, 1.0),
        (5, 0.5),
        (5, 0.5),
        (4, 0.5),
        (4, 0.5),
        (3, 0.5),
        (3, 0.5),
        (2, 1.0),
        (1, 0.5),
        (1, 0.5),
        (5, 0.5),
        (5, 0.5),
        (6, 0.5),
        (6, 0.5),
        (5, 1.0),
        (4, 0.5),
        (4, 0.5),
        (3, 0.5),
        (3, 0.5),
        (2, 0.5),
        (2, 0.5),
        (1, 1.0),
    ]

    # 创建合成器 (纯钢琴)
    synth = PianoGuitarSynth(piano_weight=1)

    print("Playing Twinkle Twinkle Little Star (Synth: Piano + Guitar)")
    print("=" * 50)

    # 人性化参数
    import random

    random.seed(42)  # 可重复的随机

    for i, (note_num, duration) in enumerate(melody):
        freq = notes[note_num]

        # 时值微调：±8% 随机波动
        human_duration = duration * (1.0 + random.uniform(-0.08, 0.08))

        # 力度变化：
        # - 小节开头稍强
        # - 长音稍强
        # - 随机微调
        base_amp = 0.3
        if i % 7 == 0:  # 小节开头
            base_amp *= 1.15
        if duration >= 1.0:  # 长音
            base_amp *= 1.1
        human_amp = base_amp * (1.0 + random.uniform(-0.1, 0.1))

        # 音符间隙：模拟手指抬起的微小停顿
        gap = random.uniform(0.01, 0.03)

        print(
            f"  Note: {note_num} ({freq:.2f} Hz), Duration: {human_duration:.2f}s, Amp: {human_amp:.2f}"
        )
        synth.play_note(freq, human_duration, amp=human_amp)

    print("=" * 50)
    print("Done!")


if __name__ == "__main__":
    play_twinkle_star()
