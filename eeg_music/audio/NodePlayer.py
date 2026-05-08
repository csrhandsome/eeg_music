import time
import os
import numpy as np
from typing import Any, cast, Optional
from eeg_music.audio.utils import audio_util
from eeg_music.audio.utils.audio_util import ensure_server, make_fader
from eeg_music.audio.modular_synth import ModularSynth
from eeg_music.audio.type import MacroAction, ModularAction

# sudo apt-get install -y libsndfile1-dev libportmidi-dev liblo-dev portaudio19-dev libjack-jackd2-dev 记得先用这个来更新系统的依赖
import pyo


class NodePlayer:
    """
    单音符播放器类 - 专注于播放单个音符

    支持三种播放模式：
    1. 模块化合成播放 (play_modular_note) - 用于 RL 训练和 Agent 作曲，12D action 控制 6 个模块
    2. WAV 文件播放 (play_wav_note) - 使用预录制的乐器音色
    3. 合成音符播放 (play_generated_note) - 实时 pyo 合成音符
    """

    def __init__(self, max_sounds=100):
        """初始化音乐播放器

        参数:
            max_sounds: 最大同时存在的声音对象数量
        """
        self.sound_objects = []
        self.MAX_SOUNDS = max_sounds
        self.preloaded_sounds = {}
        self.server = ensure_server()

        # SignalFlow 模块化合成器
        self._modular_synth: Optional[ModularSynth] = None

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

    @property
    def modular_synth(self) -> ModularSynth:
        """延迟初始化 ModularSynth（避免未使用时创建 AudioGraph）"""
        if self._modular_synth is None:
            self._modular_synth = ModularSynth()
        return self._modular_synth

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
        """播放单个电子合成器音符（pyo 引擎）"""
        duration = min(max(duration, 0.1), 3.0)
        intensity = min(max(intensity, 0.0), 1.0)
        rate = audio_util.resolve_rate(rate)

        freq = float(freq) * rate
        env = make_fader(duration)
        player, synth_nodes = generate_pyo_source(freq, instrument, intensity, env)
        fx_signal, fx_nodes = audio_util.apply_fx(player, cutoff, reverb)
        fx_signal.out()

        self.sound_objects.append((player, env, synth_nodes, fx_nodes))
        if len(self.sound_objects) > self.MAX_SOUNDS:
            self.sound_objects = self.sound_objects[-self.MAX_SOUNDS :]

        if wait:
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
        """播放WAV文件中的音符(使用预加载的音频)"""
        table = None
        freq_str = str(freq)

        if (
            instrument in self.preloaded_sounds
            and freq_str in self.preloaded_sounds[instrument]
        ):
            table = self.preloaded_sounds[instrument][freq_str]
        else:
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
            original_length = float(table.getDur())
            intensity = min(max(intensity, 0.0), 1.0)
            actual_duration = duration
            play_rate = float(table.getRate()) * audio_util.resolve_rate(rate)
            if playback_mode == "speedup" and duration < original_length:
                speed_factor = original_length / duration
                play_rate = play_rate * speed_factor
                actual_duration = duration

            if playback_mode == "truncate":
                actual_duration = min(duration, original_length)
            env = make_fader(actual_duration)
            table_read = cast(Any, pyo.TableRead)
            player = table_read(
                table=table, freq=float(play_rate), loop=False, mul=env * intensity
            )
            fx_signal, fx_nodes = audio_util.apply_fx(player, cutoff, reverb)
            fx_signal.out()

            if wait:
                time.sleep(actual_duration)

            self.sound_objects.append((player, env, fx_nodes))
            if len(self.sound_objects) > self.MAX_SOUNDS:
                self.sound_objects = self.sound_objects[-self.MAX_SOUNDS :]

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
        """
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

    def play_modular_note(
        self,
        freq: float,
        action: MacroAction | ModularAction,
        duration: float = 1.0,
        amp: float = 0.3,
        wait: bool = True,
    ):
        """
        使用 SignalFlow 模块化合成器播放音符

        参数:
            freq: 频率 (Hz)，例如 440 表示 A4
            action: MacroAction (4D) 或 ModularAction (12D)
            duration: 持续时间（秒）
            amp: 总音量 (0-1)
            wait: 是否等待播放完成
        """
        self.modular_synth.play_note(
            freq=freq, action=action, duration=duration, amp=amp
        )
        # play_note 内部已经 sleep 了，所以 wait=False 时不额外等待
