"""
SongPlayer - 用于播放完整曲子的播放器

用于场景 2（Agent 自动作曲）：播放由 MusicComposer 生成的音符序列。
每个音符包含 freq + MacroAction (4D) 或 ModularAction (12D)。
"""

from __future__ import annotations

import time
from typing import List, Dict, Any, Optional

from eeg_music.audio.NodePlayer import NodePlayer
from eeg_music.audio.type import MacroAction, ModularAction


class SongPlayer:
    """
    曲子播放器，播放完整的音符序列。

    每个音符:
        {"freq": 440.0, "macro": MacroAction(...), "duration": 1.0}
        或
        {"freq": 440.0, "action": ModularAction(...), "duration": 1.0}
    """

    def __init__(self, music_player: NodePlayer):
        self.music_player = music_player
        self.is_playing = False
        self.current_note_index = 0

    def play_song(
        self, song: List[Dict[str, Any]], callback: Optional[callable] = None
    ):
        """
        播放完整曲子。

        Args:
            song: 音符序列，每个音符:
                  {"freq": 440.0, "macro": MacroAction(...), "duration": 1.0}
                  或 {"freq": 440.0, "action": ModularAction(...), "duration": 1.0}
            callback: 可选回调，每个音符播放后调用 callback(note_index, note_data)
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

                freq = note.get("freq", 440.0)
                duration = note.get("duration", 1.0)
                amp = note.get("amp", 0.3)

                # 优先使用 macro (4D)，其次 action (12D ModularAction)
                action: MacroAction | ModularAction | None = None
                if "macro" in note:
                    action = note["macro"]
                    if not isinstance(action, MacroAction):
                        print(f"警告: 音符 {i} 的 macro 类型不是 MacroAction，跳过")
                        continue
                elif "action" in note:
                    action = note["action"]
                    if not isinstance(action, ModularAction):
                        print(f"警告: 音符 {i} 的 action 类型不是 ModularAction，跳过")
                        continue
                else:
                    print(f"警告: 音符 {i} 缺少 macro 或 action，跳过")
                    continue

                print(
                    f"  音符 {i+1}/{len(song)}: freq={freq:.1f}Hz, "
                    f"{action}, dur={duration:.2f}s"
                )

                self.music_player.play_modular_note(
                    freq=freq, action=action, duration=duration, amp=amp, wait=True,
                )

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
        return {
            "is_playing": self.is_playing,
            "current_note_index": self.current_note_index,
        }
