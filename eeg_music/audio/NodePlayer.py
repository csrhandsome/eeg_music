import time
import os
import numpy as np
from typing import Any, cast, TYPE_CHECKING, Optional
from eeg_music.audio.utils import audio_util
from eeg_music.audio.utils.audio_util import ensure_server, make_fader
from eeg_music.audio.generate_wave import generate_pyo_source

# sudo apt-get install -y libsndfile1-dev libportmidi-dev liblo-dev portaudio19-dev libjack-jackd2-dev 记得先用这个来更新系统的依赖
import pyo

if TYPE_CHECKING:
    from eeg_music.audio.ddsp_player import DDSPLoader


class NodePlayer:
    """
    单音符播放器类 - 专注于播放单个音符

    支持三种播放模式：
    1. DDSP 模型播放 (play_ddsp_note) - 用于 RL 训练和 Agent 作曲
    2. WAV 文件播放 (play_wav_note) - 使用预录制的乐器音色
    3. 合成音符播放 (play_generated_note) - 实时合成音符
    """

    def __init__(
        self,
        max_sounds=100,
        ddsp_playe: Optional(DDSPLoader) = None,
    ):
        """初始化音乐播放器

        参数:
            max_sounds: 最大同时存在的声音对象数量
            ddsp_player: DDSP 播放器实例 (可选)
        """
        self.sound_objects = []  # 存储声音对象
        self.MAX_SOUNDS = max_sounds
        self.preloaded_sounds = {}  # 预加载的声音缓存
        self.server = ensure_server()

        # DDSP 组件 (延迟初始化)
        self._ddsp_player: DDSPLoader = ddsp_player

        # 预加载音频文件以提高性能
        self._preload_instrument_sounds()

        # 导入音阶数据
        try:
            from eeg_music.audio.scales import INSTRUMENT_SCALES, TRADITIONAL_SCALE

            self.instrument_scales = INSTRUMENT_SCALES
            self.traditional_scale = TRADITIONAL_SCALE
            self.scales_available = True
        except ImportError:
            print("警告: 未找到音阶数据，将使用默认频率")
            self.scales_available = False
            self.instrument_scales = {}
            self.traditional_scale = {}

    def _preload_instrument_sounds(self):
        """预加载所有乐器的音频文件以提高播放性能"""
        instruments = ["piano", "violin", "trumpet", "guzheng", "guitar"]
        frequencies = [
            "261.63",
            "293.66",
            "329.63",
            "349.23",
            "392.0",
            "440.0",
            "493.88",
            "523.25",
            "587.33",
            "659.25",
            "698.46",
            "739.99",
            "783.99",
            "880.0",
            "987.77",
            "1046.5",
        ]

        for instrument in instruments:
            self.preloaded_sounds[instrument] = {}
            for freq in frequencies:
                wav_file_path = f"data/instruments/{instrument}/{freq}.wav"
                if os.path.exists(wav_file_path):
                    try:
                        self.preloaded_sounds[instrument][freq] = pyo.SndTable(
                            wav_file_path
                        )
                    except Exception as e:
                        print(f"无法预加载 {wav_file_path}: {e}")
        # print(f"预加载完成，共加载 {sum(len(sounds) for sounds in self.preloaded_sounds.values())} 个音频文件")

    def play_generated_note(
        self,
        freq,
        duration=0.5,
        instrument="piano",
        intensity=0.8,
        wait=True,
        rate=None,
        cutoff=None,
        reverb=None,
    ):
        """播放单个电子合成器音符

        参数:
            freq: 频率 (Hz)
            duration: 持续时间 (秒)
            instrument: 乐器类型
            intensity: 音量强度 (0-1)
            wait: 是否等待音符播放完毕
            rate: 播放速率倍率 (建议 0.25-4.0)
            cutoff: 低通截止频率 (Hz) 或 0-1 归一化
            reverb: 混响强度 (0-1)
        """
        # 限制持续时间在合理范围内
        duration = min(max(duration, 0.1), 3.0)
        intensity = min(max(intensity, 0.0), 1.0)
        rate = audio_util.resolve_rate(rate)

        freq = float(freq) * rate
        env = make_fader(duration)
        player, synth_nodes = generate_pyo_source(freq, instrument, intensity, env)
        fx_signal, fx_nodes = audio_util.apply_fx(player, cutoff, reverb)
        fx_signal.out()

        # 保持对声音对象的引用
        self.sound_objects.append((player, env, synth_nodes, fx_nodes))

        # 如果超过最大数量限制，只保留最新的一部分
        if len(self.sound_objects) > self.MAX_SOUNDS:
            self.sound_objects = self.sound_objects[-self.MAX_SOUNDS :]

        if wait:
            # 等待音符播放完毕
            time.sleep(duration)

    def play_wav_note(
        self,
        freq,
        duration=0.5,
        instrument="piano",
        intensity=0.8,
        wait=True,
        playback_mode="truncate",
        rate=None,
        cutoff=None,
        reverb=None,
    ):
        """播放WAV文件中的音符(使用预加载的音频)

        参数:
            freq: 频率标识符 (用于构建文件路径)
            duration: 期望的播放持续时间 (秒)
            instrument: 乐器类型
            intensity: 音量强度 (0-1)
            wait: 是否等待播放完毕
            playback_mode: 播放模式
                - "truncate": 完整播放但在duration时间点停止 (推荐，保持音质)
                - "speedup": 在duration时间内快进播放完整个4秒文件 (会改变音调)
            rate: 播放速率倍率 (建议 0.25-4.0)
            cutoff: 低通截止频率 (Hz) 或 0-1 归一化
            reverb: 混响强度 (0-1)
        """
        # 优先使用预加载的声音
        table = None
        freq_str = str(freq)

        if (
            instrument in self.preloaded_sounds
            and freq_str in self.preloaded_sounds[instrument]
        ):
            table = self.preloaded_sounds[instrument][freq_str]
        else:
            # 回退到动态加载
            wav_file_path = f"data/instruments/{instrument}/{freq}.wav"
            try:
                table = cast(Any, pyo.SndTable(wav_file_path))
            except FileNotFoundError:
                print(f"错误: 找不到文件 {wav_file_path}")
                return
            except Exception as e:
                print(f"播放WAV文件时出错: {e}")
                return

        try:
            # 获取原始文件长度
            original_length = float(table.getDur())  # 应该是约4秒

            intensity = min(max(intensity, 0.0), 1.0)
            actual_duration = duration
            play_rate = float(table.getRate()) * audio_util.resolve_rate(rate)
            if playback_mode == "speedup" and duration < original_length:
                # 模式1: 变速播放 - 在duration时间内播放完整个文件
                speed_factor = original_length / duration
                play_rate = play_rate * speed_factor
                actual_duration = duration

            if playback_mode == "truncate":
                # 模式2: 截断播放 - 完整播放但在duration时间点停止
                actual_duration = min(duration, original_length)
            env = make_fader(actual_duration)
            table_read = cast(Any, pyo.TableRead)
            player = table_read(
                table=table, freq=float(play_rate), loop=False, mul=env * intensity
            )
            fx_signal, fx_nodes = audio_util.apply_fx(player, cutoff, reverb)
            fx_signal.out()

            if wait:
                # 等待实际播放时间
                time.sleep(actual_duration)

            # 保持对声音对象的引用，防止被垃圾回收
            self.sound_objects.append((player, env, fx_nodes))

            # 限制声音对象数量
            if len(self.sound_objects) > self.MAX_SOUNDS:
                self.sound_objects = self.sound_objects[-self.MAX_SOUNDS :]

            # print(f"播放WAV音符: 强度: {intensity:.2f}, 实际持续时间: {actual_duration:.2f}秒")

        except Exception as e:
            print(f"播放WAV文件时出错: {e}")
            return

    def play_note(
        self,
        freq,
        duration=0.5,
        instrument="piano",
        intensity=0.8,
        wait=True,
        playback_mode="truncate",
        rate=None,
        cutoff=None,
        reverb=None,
    ):
        """
        播放音符 - 优先使用 WAV 文件，如果不存在则使用合成音符

        参数:
            freq: 频率 (Hz) 或频率标识符
            duration: 持续时间 (秒)
            instrument: 乐器类型
            intensity: 音量强度 (0-1)
            wait: 是否等待音符播放完毕
            playback_mode: WAV播放模式 ("truncate" 或 "speedup")
            rate: 播放速率倍率 (建议 0.25-4.0)
            cutoff: 低通截止频率 (Hz) 或 0-1 归一化
            reverb: 混响强度 (0-1)
        """
        # 优先尝试使用 WAV 文件播放(创客比赛的版本，因为音质更好)
        try:
            wav_file_path = f"data/instruments/{instrument}/{freq}.wav"
            if os.path.exists(wav_file_path):
                self.play_wav_note(
                    freq,
                    duration,
                    instrument,
                    intensity,
                    wait,
                    playback_mode,
                    rate=rate,
                    cutoff=cutoff,
                    reverb=reverb,
                )
                return
        except Exception as e:
            print(f"WAV播放出错: {e}")

        self.play_generated_note(
            freq,
            duration,
            instrument,
            intensity,
            wait,
            rate=rate,
            cutoff=cutoff,
            reverb=reverb,
        )

    def play_ddsp_note(
        self,
        freq: float,
        action: np.ndarray,
        duration: float = 1.0,
        wait: bool = True,
    ):
        """
        使用 DDSP 模型播放音符 (新方法，替代 RAVE)

        参数:
            freq: 频率 (Hz)，例如 440 表示 A4
            action: 6 维动作向量 [a0, a1, a2, a3, a4, a5]
                - a0~a3: 音色权重 (Violin/Saxophone/Flute/Trumpet)
                - a4: 演奏法 (0=拨奏, 1=拉奏)
                - a5: 颤音深度 (0=直线, 1=大幅颤音)
            duration: 持续时间（秒）
            wait: 是否等待播放完成
        """
        waveform = self.ddsp_player.play_ddsp_note(
            freq=freq,
            action=action,
            duration=duration,
            wait=wait,
        )
        return waveform
