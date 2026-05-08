# EEG Music Agent + RL 架构设计文档（SignalFlow 模块化合成版）

## 一、系统概述

本系统结合**强化学习（RL）**和**AI Agent**，实现两个核心场景：
1. **场景 1（RL 训练）**: 用户弹奏时，RL 学习如何通过**操纵 AudioGraph 组件**优化 EEG 状态
2. **场景 2（Agent 作曲）**: Agent 根据文本意图，调用训练好的 RL 模型自动作曲

核心范式转变：RL 的 action 不再是"调参数"，而是**操纵模块化音频图的组件**——决定激活哪些模块、如何连接、设什么参数。这是"进化式合成"（Evolutionary Modular Synthesis），能创造出完全不存在的乐器结构。

音频引擎使用 **SignalFlow**，通过"组件池 + 动态激活"实现基于 RL 的模块化合成。

---

## 二、场景 1：RL 训练（弹奏中学习）

### 2.1 目标

训练两个 RL 模型，分别优化不同的 EEG 指标：
- **Policy Calm**: 最大化 $I_{calm} = \frac{\alpha}{\beta}$（放松状态）
- **Policy Focus**: 最大化 $I_{focus} = \frac{\beta}{\alpha + \theta}$（专注状态）

### 2.2 工作流程

```
用户戴 EEG 弹奏
    ↓
RL 观察状态: [module_gates, module_params, EEG, sensor]
    ↓
RL 输出动作: [gate_0..5, param_0..5]  (范围 [0, 1])
    ↓
根据 action 更新 SignalFlow AudioGraph:
  - gate > 0.5 → 激活该模块（patch.play()）
  - gate < 0.5 → 停用该模块（patch.stop()）
  - param → 设置模块参数
    ↓
AudioGraph 实时合成并播放
    ↓
等待 2 秒，读取新的 EEG
    ↓
计算奖励:
  - Calm: reward = Δ(alpha/beta) - λ * ||action||
  - Focus: reward = Δ(beta/(alpha+theta)) - λ * ||action||
    ↓
更新策略 → 继续训练
```

### 2.3 模块池（Module Pool）

预定义 6 个模块，RL 通过 gate 控制激活/停用：

| Slot | 模块      | SignalFlow 节点           | 参数含义                         |
| ---- | --------- | ------------------------- | -------------------------------- |
| 0    | 正弦谐波  | SineOscillator × N        | 谐波丰富度（1=纯音, 0=丰富泛音） |
| 1    | 方波/脉冲 | SquareOscillator          | 脉宽（音色锐度）                 |
| 2    | 噪声层    | WhiteNoise + BiquadFilter | 噪声亮度（暗→亮）                |
| 3    | 低通滤波  | BiquadFilter(LP)          | 截止频率（闷→亮）                |
| 4    | 延迟混响  | AllpassDelay chain        | 湿度（干→湿）                    |
| 5    | LFO 调制  | SineLFO → 目标参数        | 调制深度（静→动）                |

每个模块作为独立 Patch，通过 `patch.play()` / `patch.stop()` 动态加入/移除 AudioGraph。

### 2.4 动作空间（Action）

**维度**: 12D 连续动作，范围均为 `[0, 1]`

```python
action = [
    gate_0, param_0,   # 正弦谐波: 开关 + 谐波丰富度
    gate_1, param_1,   # 方波脉冲: 开关 + 脉宽
    gate_2, param_2,   # 噪声层:   开关 + 亮度
    gate_3, param_3,   # 低通滤波: 开关 + 截止频率
    gate_4, param_4,   # 延迟混响: 开关 + 湿度
    gate_5, param_5,   # LFO调制:  开关 + 调制深度
]
```

- **gate > 0.5**: 模块激活，加入 AudioGraph
- **gate ≤ 0.5**: 模块停用，从 AudioGraph 移除
- **param**: 控制该模块的核心参数（归一化到 [0, 1]）

### 2.5 状态空间（State）

**维度**: 29 维（可扩展到 30 维）

```python
state = [
    # 当前模块状态 (12D)
    current_action[0..11],
    # 上一步模块状态 (12D)
    prev_action[0..11],
    # 传感器 (4D)
    distance_norm, delta_distance, potentiometer_norm,
    # EEG (5D)
    attention_norm, meditation_norm,
    alpha_beta_ratio_norm, log_alpha_total, log_beta_total,
    # IMU (可选 1D)
    imu_trigger,
]
```

### 2.6 奖励函数（Reward）

与之前相同，基于 EEG 指标变化：

```python
# Calm 模式: 最大化 alpha/beta
reward = Δ(alpha/beta) - smooth_lambda * ||action||

# Focus 模式: 最大化 beta/(alpha+theta)
reward = Δ(beta/(alpha+theta)) - smooth_lambda * ||action||
```

### 2.7 训练命令

```bash
# 训练 Calm 模型
python -m eeg_music.rl.train.train_ppo \
    --reward-mode calm \
    --action-dim 12 \
    --smooth-lambda 0.1 \
    --epoch 100 \
    --save-path data/models/policy_calm.pth

# 训练 Focus 模型
python -m eeg_music.rl.train.train_ppo \
    --reward-mode focus \
    --action-dim 12 \
    --smooth-lambda 0.1 \
    --epoch 100 \
    --save-path data/models/policy_focus.pth
```

---

## 三、场景 2：Agent 自动作曲

### 3.1 工作流程

```
用户输入: "I want to relax"
    ↓
Agent 分析意图 → goal = "calm"
    ↓
选择 RL 模型: policy_calm
    ↓
生成曲子（循环 N 次）:
  1. 选择频率: freq = choose_freq(goal, i)
  2. 构建假 EEG 状态，RL 输出 action（模块配置）
  3. 记录: {freq, action, duration}
    ↓
播放曲子: 逐音符更新 AudioGraph 并播放
```

### 3.2 MusicComposer

```python
class MusicComposer:
    def compose(self, prompt: str, num_notes: int = 10) -> list:
        goal = self._analyze_goal(prompt)
        policy = self.policy_calm if goal == "calm" else self.policy_focus
        song = []
        current_action = np.full(12, 0.5)  # 初始：全部模块半激活

        for i in range(num_notes):
            freq = self._choose_freq(goal, i, num_notes)
            fake_state = self._build_fake_state(current_action, goal)
            action = policy.predict(fake_state)
            song.append({"freq": freq, "action": action, "duration": ...})
            current_action = action
        return song
```

### 3.3 频率选择策略

- **Calm**: 低音区五声音阶 `[C4, D4, E4, G4, A4]`，duration = 1.5s
- **Focus**: 中高音区五声音阶 `[G4, A4, B4, C5, D5]`，duration = 0.8s

---

## 四、关键技术：SignalFlow 模块化合成

### 4.1 核心思路

不再是"4 个 DDSP 模型参数混合"，而是：
- 预定义一个**模块池**（振荡器、滤波器、效果器等）
- RL 每步决定**激活哪些模块 + 设什么参数**
- SignalFlow 的 `patch.play()` / `patch.stop()` 实现实时无中断的模块增删

### 4.2 AudioGraph 架构

```
[Module Pool]
  ├── Slot 0: SineHarmonic  ──┐
  ├── Slot 1: SquarePulse   ──┤
  ├── Slot 2: NoiseLayer     ──┼──→ [MixBus] → [Slot 3: LPFilter] → [Slot 4: Reverb] → Output
  └── Slot 5: LFO ───────────→ modulates target param
```

### 4.3 ModularSynth 实现要点

```python
class ModularSynth:
    def __init__(self):
        self.graph = AudioGraph()
        self.modules = self._create_module_pool()
        self.active = [False] * 6

    def apply_action(self, action: np.ndarray, freq: float):
        """根据 RL action 更新 AudioGraph"""
        for i in range(6):
            gate = action[i * 2]
            param = action[i * 2 + 1]
            should_active = gate > 0.5

            if should_active and not self.active[i]:
                self.modules[i].patch.play()  # 激活
                self.active[i] = True
            elif not should_active and self.active[i]:
                self.modules[i].patch.stop()  # 停用
                self.active[i] = False

            if self.active[i]:
                self.modules[i].set_param(param)  # 更新参数
```

### 4.4 SignalFlow 动态操作能力

| 操作         | 支持 | 方法                                        |
| ------------ | ---- | ------------------------------------------- |
| 添加子图     | ✅    | `patch.play()`                              |
| 移除子图     | ✅    | `patch.stop()` / `auto_free=True`           |
| 动态加减输入 | ✅    | `node.add_input()` / `remove_input()`       |
| 实时参数更新 | ✅    | `node.set_value()` / `Constant.set_value()` |
| 中间插入节点 | ⚠️    | 需要 crossfade，不推荐                      |

RL 每 2 秒可安全地增删模块，声音持续进化。

---

## 五、实施计划

### 阶段 1: SignalFlow 模块化合成器

1. 实现 `ModularSynth` 类（模块池 + 动态激活）
2. 每个模块封装为独立 Patch
3. 验证实时增删模块无爆音

### 阶段 2: RL 环境适配

1. 修改 `ddsp_env.py` → `modular_env.py`，action_dim=12
2. 接入 ModularSynth 作为 audio_backend
3. 保留 calm/focus 奖励函数

### 阶段 3: 训练两个 RL 模型

1. 收集训练数据（用户弹奏）
2. 训练 policy_calm / policy_focus
3. 验证 EEG 指标改善

### 阶段 4: Agent 作曲 + 前端集成

1. 实现 MusicComposer（调用 RL 模型输出模块配置）
2. Flask API `/api/compose`
3. 前端可视化 AudioGraph 拓扑变化

---

## 六、文件清单

### 需要新增/修改的文件

| 文件                               | 说明                                         |
| ---------------------------------- | -------------------------------------------- |
| `eeg_music/audio/modular_synth.py` | SignalFlow 模块化合成器（模块池 + 动态激活） |
| `eeg_music/rl/envs/modular_env.py` | 模块化合成 RL 环境（12D action）             |
| `eeg_music/rl/train/train_ppo.py`  | PPO 训练脚本（适配新 action_dim）            |
| `eeg_music/rl/utils/state.py`      | 状态构建器（适配 12D action）                |
| `eeg_music/agent/MusicComposer.py` | Agent 作曲器                                 |
| `eeg_music/audio/song_player.py`   | 曲子播放器（基于 ModularSynth）              |

### 可废弃的文件

| 文件                             | 原因                         |
| -------------------------------- | ---------------------------- |
| `eeg_music/audio/ddsp_synth.py`  | DDSP 方案已替换为 SignalFlow |
| `eeg_music/audio/ddsp_player.py` | 同上                         |
| `eeg_music/rl/envs/ddsp_env.py`  | 替换为 modular_env.py        |

---

## 七、总结

### 核心范式

**旧方案（DDSP）**: RL 调 6 个参数 → 4 个固定模型混合 → 音色在已知空间内插值

**新方案（SignalFlow）**: RL 操纵组件 → 动态增删模块 → 创造全新乐器结构

### 关键优势

1. **拓扑可变**: 不是在固定结构里调参，而是真正改变乐器的"骨架"
2. **组合爆炸**: 6 个模块的开关组合 = 64 种拓扑 × 连续参数 = 无限音色
3. **实时低延迟**: SignalFlow 原生支持动态图操作，无需离线渲染
4. **可解释**: 每步的 action 直接对应"加了什么模块"，比 DDSP latent 更直观

### 技术栈

- **RL**: PPO + LSTM（Tianshou）
- **Agent**: LangChain + DeepSeek LLM
- **音频**: SignalFlow（实时模块化合成）
- **前端**: React + TypeScript
- **后端**: Flask

---

**文档版本**: v2.0
**最后更新**: 2026-02-22
**作者**: 程思睿(codex，claude code的主人)
