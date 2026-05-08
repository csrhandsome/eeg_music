#!/usr/bin/env python3
"""
生成并保存投影矩阵
因为“随机生成”只决定初始分布，但一旦你要训练、演奏或做用户体验，就必须固定映射。否则每次启动都会换一张音色地图：
- 可复现：同一 (x,y) 始终对应同样音色，便于调参/演示/对比
实验
- 稳定训练:RL 需要稳定环境；映射漂移会让策略失效
- 跨设备一致：团队/用户拿到同一矩阵，体验一致
- 方便升级：以后你可能用“学习出来的矩阵”，保存路径就直接兼
容
所以即使是随机的，也要“生成一次，保存下来，当作固定地图使用”。
用于将 2D 坐标 (x, y) 投影到 128 维 RAVE latent 空间
"""

import sys
from pathlib import Path

# 添加项目根目录到 Python 路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from eeg_music.audio.utils.projection import LatentProjector


def generate_projection_matrix(
    output_path: str = "data/models/projection_matrix.npy",
    latent_dim: int = 128,
    action_dim: int = 2,
    seed: int = 42,
):
    """
    生成并保存投影矩阵

    参数:
        output_path: 输出文件路径
        latent_dim: RAVE latent 空间维度（默认 128）
        action_dim: 动作空间维度（默认 2，即 x, y）
        seed: 随机种子（默认 42，保证可复现性）
    """
    print(f"生成投影矩阵...")
    print(f"  - Latent 维度: {latent_dim}")
    print(f"  - 动作维度: {action_dim}")
    print(f"  - 随机种子: {seed}")

    # 创建投影器
    projector = LatentProjector(latent_dim=latent_dim, action_dim=action_dim, seed=seed)

    # 保存到文件
    projector.save(output_path)
    print(f"\n✅ 投影矩阵已保存到: {output_path}")
    print(f"   矩阵形状: {projector.matrix.shape}")

    # 测试投影
    print("\n测试投影:")
    test_coords = [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.5, 0.5]]
    for xy in test_coords:
        latent = projector.project(xy)
        print(f"  {xy} -> latent[0:5] = {latent[:5]}")

    return projector


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="生成投影矩阵")
    parser.add_argument(
        "--output",
        type=str,
        default="data/models/projection_matrix.npy",
        help="输出文件路径",
    )
    parser.add_argument(
        "--latent-dim", type=int, default=128, help="RAVE latent 空间维度"
    )
    parser.add_argument("--action-dim", type=int, default=2, help="动作空间维度")
    parser.add_argument("--seed", type=int, default=42, help="随机种子")

    args = parser.parse_args()

    generate_projection_matrix(
        output_path=args.output,
        latent_dim=args.latent_dim,
        action_dim=args.action_dim,
        seed=args.seed,
    )
