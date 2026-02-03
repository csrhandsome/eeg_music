"""
SongPlayer - 用于播放完整曲子的播放器

用于场景 2(Agent 自动作曲）：播放由 MusicComposer 生成的音符序列
"""

import time
from typing import List, Dict, Any, Optional
from eeg_music.audio.NodePlayer import NodePlayer


class SongPlayer:
    """
    曲子播放器，用于播放完整的音符序列

    每个音符包含:
    - freq: 频率 (Hz)
    - xy: [x, y] 音色坐标
    - duration: 持续时间 (秒)
    """

    def __init__(self, music_player: NodePlayer):
        """
        初始化 SongPlayer

        Args:
            music_player: MusicPlayer 实例，用于播放单个音符
        """
        self.music_player = music_player
        self.is_playing = False
        self.current_note_index = 0

    def play_song(
        self, song: List[Dict[str, Any]], callback: Optional[callable] = None
    ):
        """
        播放完整曲子

        Args:
            song: 音符序列，每个音符是一个字典:
                  {"freq": 440.0, "latent": [z1, z2, ..., z8], "duration": 1.0}
                  或者 {"freq": 440.0, "xy": [x, y], "duration": 1.0} (向后兼容)
            callback: 可选的回调函数，在每个音符播放后调用
                     回调函数签名: callback(note_index, note_data)

        Example:
            song = [
                {"freq": 261.63, "latent": [0.1, 0.2, ...], "duration": 1.5},
                {"freq": 293.66, "latent": [0.15, 0.25, ...], "duration": 1.5},
            ]
            player.play_song(song)
        """
        if not song:
            print("警告: 曲子为空，无法播放")
            return

        self.is_playing = True
        self.current_note_index = 0

        print(f"开始播放曲子，共 {len(song)} 个音符")

        try:
            for i, note in enumerate(song):
                if not self.is_playing:
                    print("播放已停止")
                    break

                self.current_note_index = i

                # 提取音符参数
                freq = note.get("freq", 440.0)
                duration = note.get("duration", 1.0)
                volume = note.get("volume", 0.9)

                # 支持两种格式：latent 或 xy（向后兼容）
                if "latent" in note:
                    latent = note["latent"]
                    if not isinstance(latent, (list, tuple, np.ndarray)):
                        print(f"警告: 音符 {i} 的 latent 无效: {latent}，跳过")
                        continue
                    latent = np.array(latent, dtype=np.float32)
                    print(
                        f"播放音符 {i+1}/{len(song)}: freq={freq:.2f}Hz, latent shape={latent.shape}, duration={duration:.2f}s"
                    )
                elif "xy" in note:
                    # 向后兼容：如果提供 xy，转换为简单的 latent
                    xy = note["xy"]
                    if not isinstance(xy, (list, tuple)) or len(xy) != 2:
                        print(f"警告: 音符 {i} 的 xy 坐标无效: {xy}，跳过")
                        continue
                    # 简单映射：使用随机投影
                    latent = np.random.randn(8).astype(np.float32) * 2.0
                    print(
                        f"播放音符 {i+1}/{len(song)}: freq={freq:.2f}Hz, xy={xy} (转换为 latent), duration={duration:.2f}s"
                    )
                else:
                    print(f"警告: 音符 {i} 缺少 latent 或 xy，跳过")
                    continue

                # 使用 RAVE 播放音符
                self.music_player.play_rave_note(
                    latent, duration=duration, volume=volume
                )

                # 等待音符播放完毕
                time.sleep(duration)

                # 调用回调函数
                if callback:
                    callback(i, note)

        except KeyboardInterrupt:
            print("\n播放被用户中断")
            self.stop()
        except Exception as e:
            print(f"播放曲子时出错: {e}")
            import traceback

            traceback.print_exc()
        finally:
            self.is_playing = False
            print("曲子播放完毕")

    def stop(self):
        """停止播放"""
        self.is_playing = False
        print("停止播放曲子")

    def get_progress(self) -> Dict[str, Any]:
        """
        获取播放进度

        Returns:
            包含播放状态的字典:
            {
                "is_playing": bool,
                "current_note_index": int
            }
        """
        return {
            "is_playing": self.is_playing,
            "current_note_index": self.current_note_index,
        }


# 示例用法
if __name__ == "__main__":
    import numpy as np
    import torch

    # 初始化 MusicPlayer
    music_player = NodePlayer(
        rave_model_path="data/models/sol_full.ts",
    )

    # 加载模型的 latent_mean
    model = torch.jit.load("data/models/sol_full.ts", map_location="cpu")
    latent_mean = model.latent_mean.numpy()[:8]  # 使用前 8 维

    print(f"使用 latent_mean: {latent_mean}")
    print(f"范围: [{latent_mean.min():.4f}, {latent_mean.max():.4f}]")

    # 初始化 SongPlayer
    song_player = SongPlayer(music_player)

    # 定义一个简单的曲子（在 latent_mean 附近小范围变化）
    calm_song = []

    for i in range(5):
        # 在 latent_mean 附近小幅度随机游走
        latent = latent_mean + np.random.randn(8) * 0.05  # 很小的扰动

        calm_song.append(
            {
                "freq": 261.63 + i * 50,  # 频率递增（仅用于标识）
                "latent": latent.tolist(),
                "duration": 1.5 if i < 4 else 2.0,
            }
        )

    print(f"\n生成了 {len(calm_song)} 个音符，开始播放...")

    # 播放曲子
    song_player.play_song(calm_song)
