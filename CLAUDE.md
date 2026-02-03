# EEG Music Agent + RL 架构设计文档（DDSP 版）

## 一、系统概述

本系统结合**强化学习（RL）**和**AI Agent**，实现两个核心场景：
1. **场景 1（RL 训练）**: 用户弹奏时，RL 学习如何通过音乐优化 EEG 状态，使用 Tianshou + LSTM
2. **场景 2（Agent 作曲）**: Agent 根据文本意图，调用训练好的 RL 模型自动作曲

音频合成从 **RAVE** 改为 **DDSP**，并通过四模型参数混合来实现基于强化学习的音色合成。

---

## 二、场景 1：RL 训练（弹奏中学习）

### 2.1 目标

训练两个 RL 模型，分别优化不同的 EEG 指标：
- **Policy Calm**: 最大化 $I_{calm} = \frac{\alpha}{\beta}$ （放松状态）
- **Policy Focus**: 最大化 $I_{focus} = \frac{\beta}{\alpha + \theta}$ （专注状态）

### 2.2 工作流程

```
用户戴 EEG 弹奏
    ↓
RL 观察状态: [current_action, EEG, sensor]
    ↓
RL 输出动作: [a0..a5]  (范围 [0, 1])
    ↓
基于 action 构建 DDSP 控制曲线 (F0 / Loudness)
    ↓
DDSP 四模型解码 + 参数混合
    ↓
合成并播放: play_ddsp_note(action, f0)
    ↓
等待 2 秒，读取新的 EEG
    ↓
计算奖励:
  - Calm 模式: reward = Δ(alpha/beta) - λ * ||action||
  - Focus 模式: reward = Δ(beta/(alpha+theta)) - λ * ||action||
    ↓
更新策略 → 继续训练
```

### 2.3 状态空间（State）

**维度**: 20 维（可扩展到 21 维）

```python
state = [
    current_action[0],      # 当前 a0
    current_action[1],      # 当前 a1
    current_action[2],      # 当前 a2
    current_action[3],      # 当前 a3
    current_action[4],      # 当前 a4
    current_action[5],      # 当前 a5
    prev_action[0],         # 上一步 a0
    prev_action[1],         # 上一步 a1
    prev_action[2],         # 上一步 a2
    prev_action[3],         # 上一步 a3
    prev_action[4],         # 上一步 a4
    prev_action[5],         # 上一步 a5
    distance_norm,          # 传感器距离（归一化）
    delta_distance,         # 距离变化
    potentiometer_norm,     # 电位器值
    attention_norm,         # 注意力（归一化）
    meditation_norm,        # 冥想度（归一化）
    alpha_beta_ratio_norm,  # alpha/beta 比例
    log_alpha_total,        # log(alpha 总功率)
    log_beta_total,         # log(beta 总功率)
    imu_trigger (可选)      # IMU 触发值
]
```

### 2.4 动作空间（Action）

**维度**: 6D 连续动作，范围均为 `[0, 1]`

```python
action = [a0, a1, a2, a3, a4, a5]
```

- **a0~a3: 音色配方 / Timbre Weights**
  - 通过 Softmax 得到四个权重，对应 Violin / Saxophone / Flute / Trumpet
  - 控制“木质感 vs 金属感”等音色质地的混合比例
- **a4: 演奏法 / Articulation**
  - `a4 ≈ 0`: 拨奏感（快速 Attack + 指数衰减）
  - `a4 ≈ 1`: 拉奏感（缓慢 Attack + Sustain）
- **a5: 情感波动 / Vibrato Depth**
  - `a5 ≈ 0`: 频率笔直
  - `a5 ≈ 1`: 大幅度揉弦/颤音

### 2.5 奖励函数（Reward）

#### Calm 模式
```python
# 目标：最大化 alpha/beta
alpha_total = low_alpha + high_alpha
beta_total = low_beta + high_beta

I_calm_current = alpha_total / (beta_total + 1e-6)
I_calm_prev = prev_alpha_total / (prev_beta_total + 1e-6)

reward = (I_calm_current - I_calm_prev) - smooth_lambda * ||action||
```

#### Focus 模式
```python
# 目标：最大化 beta/(alpha+theta)
I_focus_current = beta_total / (alpha_total + theta + 1e-6)
I_focus_prev = prev_beta_total / (prev_alpha_total + prev_theta + 1e-6)

reward = (I_focus_current - I_focus_prev) - smooth_lambda * ||action||
```

### 2.6 训练命令

```bash
# 训练 Calm 模型
python -m eeg_music.rl.train.train_ppo_ddsp \
    --reward-mode calm \
    --action-dim 6 \
    --smooth-lambda 0.1 \
    --epoch 100 \
    --save-path data/models/policy_calm.pth

# 训练 Focus 模型
python -m eeg_music.rl.train.train_ppo_ddsp \
    --reward-mode focus \
    --action-dim 6 \
    --smooth-lambda 0.1 \
    --epoch 100 \
    --save-path data/models/policy_focus.pth
```

### 2.7 需要修改的文件

#### 文件 1: `eeg_music/rl/envs/ddsp_env.py`

**修改点**:
1. 添加 `reward_mode` 配置（"calm" 或 "focus"）
2. 将动作维度改为 6
3. 添加 `set_reward_mode()` 方法支持动态切换
4. 调用 DDSP 合成器播放音符

#### 文件 2: `eeg_music/rl/train/train_ppo_ddsp.py`

**修改点**:
- 添加 `--reward-mode` 参数
- 支持 `action_dim=3`

#### 文件 3: `eeg_music/audio/ddsp_synth.py`（新增/替换）

**功能**:
- 加载 Violin / Saxophone / Flute / Trumpet 的 DDSP Checkpoint
- 根据 action 生成控制曲线
- 完成双模型解码与参数混合
- 输出 waveform

---

## 三、场景 2：Agent 自动作曲

### 3.1 目标

根据用户的文本输入，自动生成一段音乐，使用训练好的 RL 模型选择音色动作。

### 3.2 工作流程

```
用户输入: "I want to relax"
    ↓
Agent 分析意图: goal = "calm"
    ↓
Agent 选择 RL 模型: policy_calm
    ↓
生成曲子（循环 N 次）:
  1. 选择频率（旋律）: freq = choose_freq(goal, i)
  2. 使用 RL 模型选择 action:
     - 构建假状态（期望的 EEG）
     - action = policy.predict(fake_state)
  3. 记录音符: {freq, action, duration}
    ↓
播放曲子: play_song(song)
    ↓
（可选）用户戴 EEG 验证效果
```

### 3.3 核心组件

#### 组件 1: MusicComposer（作曲器）

**文件**: `eeg_music/agent/MusicComposer.py`

**功能**:
1. 分析用户意图（calm 还是 focus）
2. 选择对应的 RL 模型
3. 生成音符序列（频率 + action + 时长）

**关键方法**:
```python
class MusicComposer:
    def compose(self, prompt: str, num_notes: int = 10) -> list:
        """自动作曲

        返回: [{"freq": 440, "action": [0.2, 0.3, 0.1, 0.4, 0.5, 0.2], "duration": 1.0}, ...]
        """
        goal = self._analyze_goal(prompt)
        policy = self.policy_calm if goal == "calm" else self.policy_focus

        song = []
        current_action = [0.25, 0.25, 0.25, 0.25, 0.5, 0.2]

        for i in range(num_notes):
            freq = self._choose_freq(goal, i, num_notes)
            fake_state = self._build_fake_state(current_action, goal)
            action = policy.predict(fake_state)

            duration = self._choose_duration(goal, i)
            song.append({"freq": freq, "action": action, "duration": duration})

            current_action = action

        return song
```

#### 组件 2: SongPlayer（曲子播放器）

**文件**: `eeg_music/audio/song_player.py`

**功能**: 播放完整曲子

```python
class SongPlayer:
    def play_song(self, song: list):
        for note in song:
            self.player.play_ddsp_note(
                freq=note["freq"],
                action=note["action"],
                duration=note["duration"],
            )
```

### 3.4 频率选择策略

#### Calm 模式
- **音域**: 低音区（C4-A4）
- **音阶**: 五声音阶 `[261.63, 293.66, 329.63, 392.00, 440.00]`
- **节奏**: 慢（duration = 1.5s）

#### Focus 模式
- **音域**: 中高音区（G4-D5）
- **音阶**: 五声音阶 `[392.00, 440.00, 493.88, 523.25, 587.33]`
- **节奏**: 快（duration = 0.8s）

### 3.5 假状态构建

由于场景 2 没有真实 EEG，需要构建"期望的 EEG 状态"：

```python
def _build_fake_state(self, current_action, goal):
    if goal == "calm":
        fake_eeg = {
            "lowAlpha": 50000,
            "highAlpha": 50000,
            "lowBeta": 20000,
            "highBeta": 20000,
            "attention": 50,
            "meditation": 70,
        }
    else:
        fake_eeg = {
            "lowAlpha": 20000,
            "highAlpha": 20000,
            "lowBeta": 50000,
            "highBeta": 50000,
            "attention": 70,
            "meditation": 50,
        }

    return builder.build(StateInput(
        sensor_data=fake_sensor,
        eeg_data=fake_eeg,
        current_action=current_action,
        prev_action=current_action,
    ))
```

### 3.6 使用示例

```python
from eeg_music.agent.MusicActionAgent import MusicActionAgent
from eeg_music.agent.MusicComposer import MusicComposer
from eeg_music.audio.ddsp_player import DDSPPlayer
from eeg_music.audio.song_player import SongPlayer

# 1. 加载 RL 模型
policy_calm = load_policy("data/models/policy_calm.pth")
policy_focus = load_policy("data/models/policy_focus.pth")

# 2. 初始化组件
agent = MusicActionAgent()
composer = MusicComposer(agent, policy_calm, policy_focus)
player = DDSPPlayer(
    violin_ckpt="data/models/violin",
    sax_ckpt="data/models/saxophone",
    flute_ckpt="data/models/flute",
    trumpet_ckpt="data/models/trumpet",
)
song_player = SongPlayer(player)

# 3. 用户输入
prompt = "I want to relax and feel calm"

# 4. 自动作曲
song = composer.compose(prompt, num_notes=10)

# 5. 播放曲子
song_player.play_song(song)
```

---

## 四、关键技术点

### 4.1 DDSP 音色生成（替代 RAVE）

**目标**: 通过 action 控制 DDSP 的控制曲线，并融合 4 套模型参数。

**流程**:
1. **初始化（Loading）**
   - 同时加载 Violin / Saxophone / Flute / Trumpet 的 DDSP Checkpoint
   - 目标是获取四个不同的 decoder

2. **信号生成（Signal Generation）**
   - 输入：`action = [a0..a5]` + `f0`
   - 将 action 扩展为固定帧长的控制曲线（如 1000 帧 ≈ 1 秒）
   - `a4` 决定 Loudness 曲线形状（拨奏/拉奏）
   - `a5` 决定 F0 颤音深度

3. **双模型推理（Dual Decoding）**
   - 同一组 F0 / Loudness 曲线分别喂给四个 Decoder
   - 输出四套 DDSP 参数（谐波分布、噪声分布等）

4. **基因混合（Parameter Morphing）**
   - 根据 Softmax(a0..a3) 得到权重 w0..w3，进行线性混合：\n+     `params = w0 * params_violin + w1 * params_sax + w2 * params_flute + w3 * params_trumpet`

5. **最终合成（Synthesis）**
   - 使用 `ddsp.synths.Harmonic()` + `ddsp.synths.FilteredNoise()` 合成
   - 输出 waveform，播放并计算 reward

**简化伪代码**:
```python
loudness = build_loudness_curve(a4, n_frames)
f0 = base_f0 + build_vibrato(a5, n_frames)

params_violin = violin_decoder(f0, loudness)
params_sax = sax_decoder(f0, loudness)
params_flute = flute_decoder(f0, loudness)
params_trumpet = trumpet_decoder(f0, loudness)

w = softmax([a0, a1, a2, a3])
params = w[0] * params_violin + w[1] * params_sax + w[2] * params_flute + w[3] * params_trumpet
waveform = harmonic(params) + filtered_noise(params)
```

### 4.2 RL 模型推理

```python
state = builder.build(StateInput(...))
action, _ = policy.predict(state, deterministic=True)
```

### 4.3 Agent 意图理解

```python
mood = agent.extract_mood(prompt)  # "calm", "happy", "sad", ...
goal = MOOD_TO_GOAL[mood]         # "calm" 或 "focus"
```

---

## 五、实施计划

### 阶段 1: DDSP 训练环境与奖励函数（1-2 天）

**任务**:
1. 新建或替换 `ddsp_env.py`，使用 DDSP 合成器
2. 动作改为 6 维，接入控制曲线生成
3. 添加 calm/focus 两种奖励模式

**验证**:
```python
env = DdspEEGEnv(config=DdspEnvConfig(reward_mode="calm"))
reward = env._compute_reward(eeg_data, prev_eeg_data, action)
print(f"Calm reward: {reward}")
```

### 阶段 2: 训练两个 RL 模型（3-5 天）

**任务**:
1. 收集训练数据（用户弹奏 20-30 分钟）
2. 训练 policy_calm.pth
3. 训练 policy_focus.pth
4. 评估模型效果

**验证**:
- Calm 模型能否提高 alpha/beta？
- Focus 模型能否提高 beta/(alpha+theta)？

### 阶段 3: 实现 Agent 作曲（2-3 天）

**任务**:
1. 实现 `MusicComposer` 类
2. 实现 `SongPlayer` 类
3. 集成 Agent + RL 模型 + DDSP Player

### 阶段 4: 前端集成（2-3 天）

**任务**:
1. 添加 Flask API 端点 `/api/compose`
2. 前端添加文本输入框
3. 播放生成的曲子
4. 显示 action 轨迹可视化

### 阶段 5: 效果验证（1-2 天）

**成功标准**:
- Calm 曲子能提高 alpha/beta > 10%
- Focus 曲子能提高 beta/(alpha+theta) > 10%

---

## 六、文件清单

### 需要修改/新增的文件

1. **`eeg_music/rl/envs/ddsp_env.py`**
   - 3 维 action
   - DDSP 合成
   - reward_mode 切换

2. **`eeg_music/rl/train/train_ppo_ddsp.py`**
   - 添加 `--reward-mode`
   - 动作维度 = 3

3. **`eeg_music/audio/ddsp_synth.py`**
   - DDSP 控制曲线生成
   - 双模型解码 + 参数混合

4. **`eeg_music/audio/ddsp_player.py`**
   - 播放 DDSP 生成的 waveform

5. **`eeg_music/agent/MusicComposer.py`**
   - action-based 作曲逻辑

### 已有资源（确认存在）

- `data/models/violin`
- `data/models/saxophone`
- `data/models/flute`
- `data/models/trumpet`

---

## 七、总结

### 核心思想

**场景 1（RL 训练）**:
- 用户弹奏 → RL 学习"什么音色动作能优化 EEG" → 训练出两个模型

**场景 2（Agent 作曲）**:
- 用户输入文本 → Agent 理解意图 → 调用 RL 模型输出 action → DDSP 合成曲子

### 关键优势

1. **动作更丰富**: 3 维 action 同时控制演奏法、音色基因、颤音
2. **可探索性强**: Violin + Sax 参数混合带来“缝合怪”音色
3. **可验证**: 用 EEG 指标量化效果

### 技术栈

- **RL**: PPO + LSTM（Tianshou 框架）
- **Agent**: LangChain + DeepSeek LLM
- **音频**: DDSP + pyo
- **前端**: React + TypeScript
- **后端**: Flask

---

**文档版本**: v1.1
**最后更新**: 2026-02-03
**作者**: Claude + User
