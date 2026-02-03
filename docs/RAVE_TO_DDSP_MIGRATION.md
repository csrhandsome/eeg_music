# RAVE to DDSP Migration Guide

## Overview

The EEG Music system has been migrated from RAVE-based audio synthesis to DDSP-based synthesis. This document outlines the changes and how to update your code.

## Key Changes

### 1. Action Space

**RAVE (Old)**:
- 8D latent space: `[z0, z1, z2, z3, z4, z5, z6, z7]`
- Range: `[-10, 10]`

**DDSP (New)**:
- 6D action space: `[a0, a1, a2, a3, a4, a5]`
- Range: `[0, 1]`
- Meaning:
  - `a0~a3`: Timbre weights for Violin/Saxophone/Flute/Trumpet (softmax normalized)
  - `a4`: Articulation (0=plucked, 1=bowed)
  - `a5`: Vibrato depth (0=straight, 1=heavy vibrato)

### 2. State Space

**RAVE (Old)**:
- Dimension: 25 (or 26 with IMU)
- Structure: `current_latent(8) + prev_action(8) + sensor(4) + eeg(5) + imu(1)`

**DDSP (New)**:
- Dimension: 21 (or 22 with IMU)
- Structure: `current_action(6) + prev_action(6) + sensor(4) + eeg(5) + imu(1)`

### 3. Environment

**RAVE (Old)**:
```python
from eeg_music.rl.envs import RaveEEGEnv, RaveEnvConfig

config = RaveEnvConfig(
    step_duration=2.0,
    action_scale=0.3,
    reward_mode="calm",
    latent_dim=8,
)
env = RaveEEGEnv(config=config)
```

**DDSP (New)**:
```python
from eeg_music.rl.envs import DdspEEGEnv, DdspEnvConfig

config = DdspEnvConfig(
    step_duration=2.0,
    reward_mode="calm",  # or "focus"
    action_dim=6,
)
env = DdspEEGEnv(config=config)
```

### 4. Audio Playback

**RAVE (Old)**:
```python
from eeg_music.audio.NodePlayer import NodePlayer

player = NodePlayer(
    rave_model_path="data/models/rave_model.ts",
)
player.play_rave_note(
    latent_z=np.array([0.1, 0.2, ..., 0.8]),  # 8D
    duration=2.0,
)
```

**DDSP (New)**:
```python
from eeg_music.audio import create_ddsp_player
# or
from eeg_music.audio.NodePlayer import NodePlayer

# Option 1: Direct DDSP player
player = create_ddsp_player()
player.play_ddsp_note(
    freq=440,  # A4
    action=np.array([0.25, 0.25, 0.25, 0.25, 0.5, 0.2]),  # 6D
    duration=1.0,
)

# Option 2: Through NodePlayer
node_player = NodePlayer()
node_player.play_ddsp_note(
    freq=440,
    action=np.array([0.25, 0.25, 0.25, 0.25, 0.5, 0.2]),
    duration=1.0,
)
```

### 5. Training Script

**RAVE (Old)**:
```bash
python -m eeg_music.rl.train.train_ppo_rave \
    --reward-metric meditation \
    --action-scale 0.1 \
    --epoch 20
```

**DDSP (New)**:
```bash
# Train Calm model
python -m eeg_music.rl.train.train_ppo_ddsp \
    --reward-mode calm \
    --action-dim 6 \
    --smooth-lambda 0.1 \
    --epoch 100 \
    --save-path data/models/policy_calm.pth

# Train Focus model
python -m eeg_music.rl.train.train_ppo_ddsp \
    --reward-mode focus \
    --action-dim 6 \
    --smooth-lambda 0.1 \
    --epoch 100 \
    --save-path data/models/policy_focus.pth
```

## New Features

### 1. Multi-Model Timbre Morphing

DDSP supports blending 4 different instrument models:
- Violin (木质感)
- Saxophone (金属感)
- Flute (空灵感)
- Trumpet (明亮感)

Example:
```python
action = [
    0.5,  # a0: 50% Violin
    0.3,  # a1: 30% Saxophone
    0.1,  # a2: 10% Flute
    0.1,  # a3: 10% Trumpet
    0.7,  # a4: Bowed articulation
    0.3,  # a5: Medium vibrato
]
```

### 2. Articulation Control

Control playing style with `a4`:
- `a4 = 0.0`: Plucked (快速 Attack + 指数衰减)
- `a4 = 0.5`: Mixed
- `a4 = 1.0`: Bowed (缓慢 Attack + Sustain)

### 3. Vibrato Control

Control vibrato depth with `a5`:
- `a5 = 0.0`: No vibrato (straight tone)
- `a5 = 0.5`: Medium vibrato
- `a5 = 1.0`: Heavy vibrato

### 4. Dual Reward Modes

Train separate models for different goals:
- **Calm mode**: Maximize `alpha/beta` ratio
- **Focus mode**: Maximize `beta/(alpha+theta)` ratio

## Migration Checklist

- [ ] Download DDSP models (Violin, Saxophone, Flute, Trumpet)
- [ ] Update environment imports from `RaveEEGEnv` to `DdspEEGEnv`
- [ ] Update action space from 8D to 6D
- [ ] Update state space dimension from 25 to 21
- [ ] Replace `play_rave_note()` calls with `play_ddsp_note()`
- [ ] Update training scripts to use `train_ppo_ddsp.py`
- [ ] Retrain RL models with new action space
- [ ] Update any hardcoded action/latent dimensions

## Backward Compatibility

The `state.py` module maintains backward compatibility:
- `StateSpec` accepts both `action_dim` (DDSP) and `latent_dim` (RAVE)
- `StateInput` accepts both `current_action` (DDSP) and `current_latent` (RAVE)

However, `play_rave_note()` in `NodePlayer` now raises a `DeprecationWarning`.

## Download DDSP Models

Use the provided script to download pretrained DDSP models:

```bash
python scripts/download_ddsp_model.py
```

This will download models to:
- `data/models/violin/`
- `data/models/saxophone/`
- `data/models/flute/`
- `data/models/trumpet/`

## Questions?

Refer to `CLAUDE.md` for the complete architecture documentation.
