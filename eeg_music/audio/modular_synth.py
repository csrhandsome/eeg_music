"""
ModularSynth - SignalFlow 模块化合成器

RL 通过 4D MacroAction 控制音色，内部映射为 12D ModularAction 驱动 6 个模块。

AudioGraph 拓扑:
  [Slot0 + Slot1 + Slot2] → MixBus → [Slot3: LP] → [Slot4: Reverb] → Output
  Slot5: LFO → modulates amplitude
"""

from __future__ import annotations

import time

from signalflow import (
    AudioGraph,
    SineOscillator,
    SquareOscillator,
    WhiteNoise,
    BiquadFilter,
    AllpassDelay,
    SineLFO,
    ADSREnvelope,
    Constant,
)

from eeg_music.audio.type import MacroAction, ModularAction, PresetAction

# 确保全局只有一个 AudioGraph
_GRAPH: AudioGraph | None = None


def ensure_graph() -> AudioGraph:
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = AudioGraph()
    return _GRAPH


class ModularSynth:
    """SignalFlow 模块化合成器。接受 PresetAction (8D), MacroAction (4D) 或 ModularAction (12D)。"""

    def __init__(self):
        self.graph = ensure_graph()

    @staticmethod
    def _resolve_action(action: PresetAction | MacroAction | ModularAction) -> ModularAction:
        """统一将输入转为 ModularAction。"""
        if isinstance(action, PresetAction):
            return action.to_modular()
        if isinstance(action, MacroAction):
            return ModularAction.from_macro(action)
        return action

    def _build_chain(self, freq: float, mod: ModularAction, envelope=None):
        """
        根据 ModularAction 构建信号链。
        设计原则：每个模块只"加性格"，不"减可听性"。
        全随机 action 都应该好听——这是 RL 收敛的前提。
        """
        arr = mod.to_array()
        gates = [arr[i * 2] > 0.5 for i in range(6)]
        params = [float(arr[i * 2 + 1]) for i in range(6)]

        # === 锚点：始终存在的基频纯音，保证音高可辨 ===
        anchor = SineOscillator(freq) * 0.15

        # ---------- 声源层 (Slot 0-2): 叠加在锚点上 ----------
        sources = Constant(0)

        # Slot 0: Detuned Unison（厚度）
        # param: 失谐量 (0=纯净, 1=宽合唱)
        if gates[0]:
            detune = 1.0 + params[0] * 0.025
            v1 = SineOscillator(freq * detune)
            v2 = SineOscillator(freq / detune)
            sub = SineOscillator(freq * 0.5) * 0.25
            sources = sources + (v1 + v2) * 0.25 + sub

        # Slot 1: PWM 方波（锐度/鼻音）
        # param: 脉宽 (窄=尖锐, 宽=空洞)
        if gates[1]:
            width = 0.15 + params[1] * 0.7
            pw_a = SquareOscillator(freq * 1.003, width)
            pw_b = SquareOscillator(freq * 0.997, width)
            sources = sources + (pw_a + pw_b) * 0.15

        # Slot 2: 共振气息（人声/木管质感）
        # param: 共振峰位置 (低=暗哼, 高=气声)
        if gates[2]:
            formant = params[2]
            breath = WhiteNoise() * 0.08
            f1 = freq * (2.0 + formant * 2.0)
            r1 = BiquadFilter(breath, "band_pass", min(f1, 8000.0), 4.0)
            sources = sources + r1

        mix = anchor + sources

        if envelope is not None:
            mix = mix * envelope

        # ---------- 效果层 (Slot 3-4): 只染色，不闷杀 ----------

        # Slot 3: 共振低通（温暖/明亮）
        # param: 截止频率，但地板足够高，不会闷死
        if gates[3]:
            cutoff = freq * 2.0 + params[3] * 6000.0  # 最低 = 2x基频，永远能听到基音
            mix = BiquadFilter(mix, "low_pass", cutoff, 2.0)

        # Slot 4: 合唱延迟（空间加宽）
        # param: 合唱深度
        if gates[4]:
            depth = params[4]
            chorus_lfo = SineLFO(0.8, 0.005, 0.005 + depth * 0.015)
            wet = AllpassDelay(mix, chorus_lfo, 0.0)
            mix = mix * 0.6 + wet * 0.4

        # ---------- 调制层 (Slot 5) ----------

        # Slot 5: 慢滤波扫频（呼吸感）
        # 地板足够高，不会把声音吃掉
        if gates[5]:
            depth = params[5]
            sweep_lo = freq * 3.0  # 最低 = 3x基频
            sweep_hi = sweep_lo + depth * 4000.0
            sweep = SineLFO(0.3, sweep_lo, sweep_hi)
            mix = BiquadFilter(mix, "low_pass", sweep, 1.2)

        return mix

    def play_note(
        self,
        freq: float,
        action: PresetAction | MacroAction | ModularAction,
        duration: float = 1.0,
        amp: float = 0.3,
    ):
        """
        阻塞式播放单个音符（带 ADSR 包络）。

        Args:
            freq: 频率 (Hz)
            action: PresetAction (8D), MacroAction (4D) 或 ModularAction (12D)
            duration: 持续时间 (秒)
            amp: 总音量
        """
        mod = self._resolve_action(action)

        # 根据时值自适应包络：长音更大气，短音更灵动
        attack = min(0.08, duration * 0.08)
        decay = min(0.3, duration * 0.25)
        sustain = 0.45
        release = min(0.8, duration * 0.6)

        gate_ctrl = Constant(1)
        env = ADSREnvelope(attack, decay, sustain, release, gate=gate_ctrl)

        output = self._build_chain(freq, mod, envelope=env) * amp
        output.play()

        hold = max(0.05, duration - release)
        time.sleep(hold)
        gate_ctrl.set_value(0)
        time.sleep(release)
        output.stop()

    def apply_action(
        self,
        action: PresetAction | MacroAction | ModularAction,
        freq: float,
        amp: float = 0.3,
    ):
        """
        非阻塞式播放（用于 RL 环境），返回 output 节点供外部 stop。

        Args:
            action: PresetAction (8D), MacroAction (4D) 或 ModularAction (12D)
            freq: 频率 (Hz)
            amp: 总音量
        """
        mod = self._resolve_action(action)
        output = self._build_chain(freq, mod) * amp
        output.play()
        return output
