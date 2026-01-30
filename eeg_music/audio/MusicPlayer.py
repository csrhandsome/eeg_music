import time
import os
import csv
from dataclasses import dataclass
from typing import Any, cast
from eeg_music.audio import audio_util
from eeg_music.audio.audio_util import ensure_server, make_fader
from eeg_music.audio.generate_wave import generate_pyo_source

# sudo apt-get install -y libsndfile1-dev libportmidi-dev liblo-dev portaudio19-dev libjack-jackd2-dev 记得先用这个来更新系统的依赖
import pyo


@dataclass
class MusicAction:
    rate: float = 1.0
    duration: float = 0.5
    intensity: float = 0.8
    cutoff: float | None = None
    reverb: float = 0.0
    instrument: str = "piano"


class MusicPlayer:
    """音乐播放器类，管理声音对象的创建和生命周期"""

    def __init__(self, max_sounds=100):
        """初始化音乐播放器

        参数:
            max_sounds: 最大同时存在的声音对象数量
        """
        self.sound_objects = []  # 存储声音对象
        self.MAX_SOUNDS = max_sounds
        self.preloaded_sounds = {}  # 预加载的声音缓存
        self.server = ensure_server()
        self.rl_music_action = MusicAction()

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

    def apply_action(
        self, rate, duration, intensity, cutoff, reverb, instrument
    ) -> MusicAction:
        """应用RL动作参数，更新默认播放设置

        参数:
            rate: 播放速率倍率 (建议 0.25-4.0)
            duration: 持续时间 (秒)
            intensity: 音量强度 (0-1)
            cutoff: 低通截止频率 (Hz) 或 0-1 归一化
            reverb: 混响强度 (0-1)
            instrument: 乐器类型
        """
        self.rl_music_action = MusicAction(
            rate=audio_util.clamp(rate, 0.25, 4.0),
            duration=audio_util.clamp(duration, 0.1, 3.0),
            intensity=audio_util.clamp(intensity, 0.0, 1.0),
            cutoff=cutoff,
            reverb=audio_util.clamp(reverb, 0.0, 1.0),
            instrument=instrument or "piano",
        )
        return self.rl_music_action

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

    def play_csv_file(self, csv_file_path, data_callback=None):
        """
        播放CSV文件中的音符,支持可视化数据回调

        参数:
            csv_file_path: CSV文件路径
            data_callback: 可选的回调函数，用于发送可视化数据
                          回调函数签名: callback(data_dict)

        CSV格式应包含以下列:
        timestamp, freq, duration, instrument, intensity, note_name, session_name,
        distance, scale, note, potentiometer, rotary_potentiometer, button_state
        """
        print(f"开始播放CSV文件: {csv_file_path}")

        try:
            with open(csv_file_path, "r", encoding="utf-8") as file:
                reader = csv.DictReader(file)

                # 读取所有行并按timestamp排序
                rows = list(reader)
                rows.sort(key=lambda r: float(r.get("timestamp", 0)))

                last_timestamp = None

                for row in rows:
                    try:
                        # 解析音符数据
                        freq = float(row.get("freq", 0))
                        duration = float(row.get("duration", 0.5))
                        instrument = row.get("instrument", "piano")
                        intensity = float(row.get("intensity", 0.8))

                        # 解析时间戳，计算相对延迟
                        current_timestamp = float(row.get("timestamp", 0))
                        if last_timestamp is not None:
                            wait_time = current_timestamp - last_timestamp
                            if wait_time > 0:
                                time.sleep(min(wait_time, 2.0))  # 最大等待2秒

                        # 播放音符
                        if freq > 0:
                            self.play_wav_note(
                                freq, duration, instrument, intensity, wait=False
                            )
                            # print(f"播放音符: 频率 {freq:.2f} Hz, 持续时间 {duration:.2f}秒, 乐器 {instrument}")

                            # 如果提供了回调函数，发送可视化数据
                            if data_callback:
                                # 构造与Arduino数据兼容的数据包
                                visualization_data = {
                                    "freq": freq,
                                    "scale": row.get("scale", "C Major"),
                                    "note": int(row.get("note", 0)),
                                    "distance": float(row.get("distance", 25)),
                                    "potentiometer": float(
                                        row.get("potentiometer", 2.5)
                                    ),
                                    "rotary_potentiometer": row.get(
                                        "rotary_potentiometer", "2.5"
                                    ),
                                    "button_state": int(row.get("button_state", 0)),
                                    "timestamp": time.time(),
                                    # 标记这是回放数据
                                    "playback_mode": True,
                                    "playback_file": csv_file_path,
                                    "mood": int(row.get("mood", 0)),
                                }
                                data_callback(visualization_data)

                        last_timestamp = current_timestamp

                    except (ValueError, KeyError) as e:
                        print(f"跳过无效行: {e}")
                        continue

        except FileNotFoundError:
            print(f"错误: 找不到文件 {csv_file_path}")
        except Exception as e:
            print(f"播放CSV文件时出错: {e}")

        print("CSV文件播放完毕")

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
        use_action=True,
    ):
        """尝试播放音符,优先使用WAV文件,如果文件不存在则使用生成的音符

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
            use_action: 是否使用 apply_action 设置的默认动作
        """
        # 用rl的action来合成音乐
        if use_action:
            rl_action = self.rl_music_action
            duration = rl_action.duration
            instrument = rl_action.instrument
            intensity = rl_action.intensity
            rate = rl_action.rate
            cutoff = rl_action.cutoff
            reverb = rl_action.reverb
            # 文件不存在，直接使用生成音符
            print(f"play generated note: {freq}, {duration}, {instrument}, {intensity}")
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
        else:
            # 用wav来播放音符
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
                print(f"WAV播放出错,检查是否有{instrument}乐器的{freq}Hz WAV文件: {e}")
