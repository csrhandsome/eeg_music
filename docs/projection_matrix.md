# 投影矩阵说明

## 什么是投影矩阵？

投影矩阵用于将 **2D 坐标 (x, y)** 投影到 **128 维 RAVE latent 空间**。

```
[x, y] (2D) --[投影矩阵 128x2]--> [z₁, z₂, ..., z₁₂₈] (128D) --[RAVE 解码器]--> 音频波形
```

## 两种使用方式

### 方式 1：不提供投影矩阵（自动生成）

```python
from eeg_music.audio.NodePlayer import NodePlayer

# 不提供 projection_matrix_path，会自动生成固定种子的随机矩阵
player = NodePlayer(
    rave_model_path="data/models/rave.ts"
    # projection_matrix_path 不提供
)

# 内部会使用 seed=42 生成可复现的随机投影矩阵
```

**优点**：
- 简单，不需要额外文件
- 使用固定种子（seed=42），保证可复现性
- 适合快速开始和测试

**缺点**：
- 每次初始化都会重新生成（虽然结果相同）
- 无法自定义投影方式

### 方式 2：使用预生成的投影矩阵（推荐）

```python
from eeg_music.audio.NodePlayer import NodePlayer

# 提供预生成的投影矩阵
player = NodePlayer(
    rave_model_path="data/models/rave.ts",
    projection_matrix_path="data/models/projection_matrix.npy"
)
```

**优点**：
- 加载更快（不需要重新生成）
- 可以使用训练好的投影矩阵（如果有的话）
- 多个实例共享同一个矩阵

**缺点**：
- 需要额外的文件

## 如何生成投影矩阵

### 方法 1：使用脚本生成（推荐）

```bash
# 使用默认参数生成
python scripts/generate_projection_matrix.py

# 自定义参数
python scripts/generate_projection_matrix.py \
    --output data/models/my_projection.npy \
    --latent-dim 128 \
    --action-dim 2 \
    --seed 42
```

### 方法 2：使用 Python 代码生成

```python
from eeg_music.audio.utils.projection import LatentProjector

# 创建投影器
projector = LatentProjector(
    latent_dim=128,
    action_dim=2,
    seed=42
)

# 保存到文件
projector.save("data/models/projection_matrix.npy")

# 测试投影
latent = projector.project([0.5, 0.5])
print(f"Latent shape: {latent.shape}")  # (128,)
```

### 方法 3：加载已有的投影矩阵

```python
from eeg_music.audio.utils.projection import LatentProjector

# 从文件加载
projector = LatentProjector.load("data/models/projection_matrix.npy")

# 使用
latent = projector.project([0.3, 0.7])
```

## 投影矩阵的作用

1. **降维到升维的桥梁**：
   - RL 模型输出 2D 动作 (Δx, Δy)
   - RAVE 需要 128D latent 输入
   - 投影矩阵连接两者

2. **可复现性**：
   - 使用固定种子（seed=42）
   - 相同的 (x, y) 总是产生相同的 latent
   - 保证训练和推理的一致性

3. **简单有效**：
   - 随机投影矩阵在高维空间中效果很好
   - 不需要训练，直接使用
   - 计算快速（矩阵乘法）

## 文件信息

- **路径**: `data/models/projection_matrix.npy`
- **大小**: 1.2 KB
- **格式**: NumPy 数组 (.npy)
- **形状**: (128, 2)
- **数据类型**: float32

## 常见问题

### Q1: 为什么使用随机投影矩阵？

**A**: 随机投影在高维空间中保持距离关系（Johnson-Lindenstrauss 定理）。对于 RAVE 这样的生成模型，随机投影足够有效。

### Q2: 可以训练投影矩阵吗？

**A**: 可以！如果你想优化投影方式，可以：
1. 收集大量 (x, y) 和对应的"好听的" latent
2. 训练一个神经网络或优化投影矩阵
3. 保存训练好的矩阵

但对于大多数情况，随机投影已经足够。

### Q3: 不同的 seed 会有什么影响？

**A**: 不同的 seed 会生成不同的投影矩阵，导致相同的 (x, y) 产生不同的音色。但只要 seed 固定，结果就是可复现的。

### Q4: 投影矩阵需要和 RAVE 模型匹配吗？

**A**: 投影矩阵的 `latent_dim` 必须与 RAVE 模型的 latent 维度匹配（通常是 128）。

## 总结

- ✅ **已生成**: `data/models/projection_matrix.npy`
- ✅ **可直接使用**: 在 NodePlayer 中指定路径即可
- ✅ **可复现**: 使用固定种子 seed=42
- ✅ **可选**: 不提供路径时会自动生成

现在你可以在 NodePlayer 和 SongPlayer 中使用这个投影矩阵了！
