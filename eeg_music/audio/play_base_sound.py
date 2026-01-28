import time
from typing import Any, cast
from eeg_music.audio.audio_util import ensure_server, make_fader
import pyo


def play_note(base_file, target_freq):
    # 加载基础采样（如C4.wav）
    ensure_server()
    table = cast(Any, pyo.SndTable(base_file))

    # 计算原始频率（假设采样是C4=261.63Hz）
    base_freq = 261.63
    speed_factor = target_freq / base_freq
    if speed_factor <= 0:
        return

    play_rate = float(table.getRate()) * speed_factor
    duration = float(table.getDur()) / speed_factor
    env = make_fader(float(duration))

    # 播放
    table_read = cast(Any, pyo.TableRead)
    table_read(table=table, freq=float(play_rate), loop=False, mul=env).out()
    time.sleep(float(duration))
