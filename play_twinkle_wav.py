"""
方案2: 使用 wav 采样文件混合钢琴+吉他音色弹奏小星星
通过加载真实乐器采样并混合播放
"""

import numpy as np
import sounddevice as sd
from scipy.io import wavfile
from pathlib import Path


class WavSamplePlayer:
    """基于 wav 采样的混合音色播放器"""

    def __init__(
        self,
        piano_dir: str = "data/instruments/piano",
        guitar_dir: str = "data/instruments/guitar",
        piano_weight: float = 0.5,
    ):
        """
        Args:
            piano_dir: 钢琴采样目录
            guitar_dir: 吉他采样目录
            piano_weight: 钢琴音色权重 (0-1)
        """
        self.piano_dir = Path(piano_dir)
        self.guitar_dir = Path(guitar_dir)
        self.piano_weight = piano_weight
        self.guitar_weight = 1.0 - piano_weight

        # 缓存已加载的采样
        self.piano_samples = {}
        self.guitar_samples = {}
        self.sample_rate = None

    def _find_closest_sample(self, freq: float, sample_dir: Path) -> Path | None:
        """找到最接近目标频率的采样文件"""
        wav_files = list(sample_dir.glob("*.wav"))
        if not wav_files:
            return None

        # 解析文件名中的频率
        freq_files = []
        for f in wav_files:
            try:
                file_freq = float(f.stem)
                freq_files.append((file_freq, f))
            except ValueError:
                continue

        if not freq_files:
            return None

        # 找最接近的
        closest = min(freq_files, key=lambda x: abs(x[0] - freq))
        return closest[1]

    def _load_sample(
        self, freq: float, instrument: str
    ) -> tuple[np.ndarray, int] | None:
        """加载指定频率的采样"""
        if instrument == "piano":
            cache = self.piano_samples
            sample_dir = self.piano_dir
        else:
            cache = self.guitar_samples
            sample_dir = self.guitar_dir

        # 检查缓存
        if freq in cache:
            return cache[freq]

        # 找到最接近的采样文件
        sample_path = self._find_closest_sample(freq, sample_dir)
        if sample_path is None:
            print(f"Warning: No sample found for {instrument} at {freq} Hz")
            return None

        # 加载采样
        sr, data = wavfile.read(sample_path)
        if self.sample_rate is None:
            self.sample_rate = sr

        # 转换为 float32 并归一化
        if data.dtype == np.int16:
            data = data.astype(np.float32) / 32768.0
        elif data.dtype == np.int32:
            data = data.astype(np.float32) / 2147483648.0
        elif data.dtype == np.uint8:
            data = (data.astype(np.float32) - 128) / 128.0

        # 如果是立体声，转为单声道
        if len(data.shape) > 1:
            data = np.mean(data, axis=1)

        cache[freq] = (data, sr)
        return data, sr

    def _adjust_duration(
        self, audio: np.ndarray, target_duration: float, sr: int
    ) -> np.ndarray:
        """调整音频时长，添加淡出效果"""
        target_samples = int(target_duration * sr)

        if len(audio) >= target_samples:
            # 截断并添加淡出
            result = audio[:target_samples].copy()
        else:
            # 填充静音
            result = np.zeros(target_samples)
            result[: len(audio)] = audio

        # 添加淡出 (最后 10% 的时间)
        fade_samples = int(target_samples * 0.1)
        if fade_samples > 0:
            fade = np.linspace(1.0, 0.0, fade_samples)
            result[-fade_samples:] *= fade

        return result

    def play_note(self, freq: float, duration: float = 0.5, amp: float = 0.8):
        """播放混合音色的音符"""
        # 加载两种乐器的采样
        piano_data = self._load_sample(freq, "piano")
        guitar_data = self._load_sample(freq, "guitar")

        if piano_data is None and guitar_data is None:
            print(f"Error: No samples available for {freq} Hz")
            return

        sr = self.sample_rate

        # 调整时长
        if piano_data is not None:
            piano_audio = self._adjust_duration(piano_data[0], duration, sr)
        else:
            piano_audio = np.zeros(int(duration * sr))

        if guitar_data is not None:
            guitar_audio = self._adjust_duration(guitar_data[0], duration, sr)
        else:
            guitar_audio = np.zeros(int(duration * sr))

        # 确保长度一致
        max_len = max(len(piano_audio), len(guitar_audio))
        if len(piano_audio) < max_len:
            piano_audio = np.pad(piano_audio, (0, max_len - len(piano_audio)))
        if len(guitar_audio) < max_len:
            guitar_audio = np.pad(guitar_audio, (0, max_len - len(guitar_audio)))

        # 混合两种音色
        mixed = (
            self.piano_weight * piano_audio + self.guitar_weight * guitar_audio
        ) * amp

        # 归一化防止削波
        max_val = np.max(np.abs(mixed))
        if max_val > 0.95:
            mixed = mixed * 0.95 / max_val

        # 播放
        sd.play(mixed.astype(np.float32), sr)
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

    # 创建播放器
    player = WavSamplePlayer(
        piano_dir="data/instruments/piano",
        guitar_dir="data/instruments/guitar",
        piano_weight=1,
    )

    print("Playing Twinkle Twinkle Little Star (WAV: Piano + Guitar)")
    print("=" * 50)

    for note_num, duration in melody:
        freq = notes[note_num]
        print(f"  Note: {note_num} ({freq:.2f} Hz), Duration: {duration}s")
        player.play_note(freq, duration)

    print("=" * 50)
    print("Done!")


if __name__ == "__main__":
    play_twinkle_star()
