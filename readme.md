# EEG 音乐生成系统

基于脑电波(EEG)和 Arduino 传感器的实时音乐生成系统。

## 🎵 功能特色

- **多模态输入**: 支持脑电波(Mindwave)和 Arduino 传感器数据
- **实时音乐生成**: 根据传感器数据实时生成钢琴、小提琴、小号、古筝音色
- **Web 可视化**: 提供实时数据可视化和音乐回放功能
- **情绪识别**: 基于脑电数据的 KNN 情绪分类
- **AI 音乐生成**: DeepSeek API 集成的智能音乐创作

## 🎬 演示视频

![演示视频](data/img/demo_play.mp4)

_演示视频展示了系统的实时音乐生成效果_

## 🛠️ 系统架构

```
EEG音乐系统
├── 硬件层
│   ├── Mindwave脑电设备 (/dev/ttyACM0)
│   └── Arduino传感器 (/dev/ttyUSB0)
│       ├── 超声波距离传感器
│       ├── 电位器
│       └── RGB LED灯带
├── 数据处理层
│   ├── 脑电信号处理
│   ├── 传感器数据解析
│   └── 音乐参数映射
├── 音频生成层
│   ├── 音符频率计算
│   ├── 乐器音色合成
│   └── 实时音频播放
└── 可视化层
    ├── Web实时显示
    └── 数据记录分析
```

## 📋 系统要求

### 硬件要求

- **脑电设备**: Mindwave Mobile (/dev/ttyACM0)
- **Arduino 开发板**: Uno/Nano (/dev/ttyUSB0)
- **传感器模块**:
  - HC-SR04 超声波传感器
  - 滑动电位器
  - 旋转电位器
  - WS2812B RGB LED 灯带
  - 按钮开关

### 软件要求

- **操作系统**: Linux (推荐 Ubuntu 20.04+)
- **Python**: 3.9+
- **Anaconda**: 用于环境管理

## 🚀 安装

### 1. 克隆项目

```bash
git clone <repository-url>
cd eeg_music
```

### 2. 创建环境

```bash
conda create -n eeg_music python=3.9.21
conda activate eeg_music
```

### 3. 安装依赖

```bash
pip install -r requirements.txt
```

## ⚡ 快速开始

### 1. 启动音乐演奏

```bash
conda activate eeg_music
bash scripts/play.sh
```

### 2. 打开 Web 界面

```bash
浏览器访问: http://localhost:5500/visualization/indexpage.html
```

## 🎮 主要功能

### Arduino 音乐播放

```bash
python -m eeg_music.example.example_arduino_play -i piano
```

### 组合模式(脑电+Arduino)

```bash
python -m eeg_music.example.example_combine_play
```

### 脑电数据记录

```bash
python -m eeg_music.example.example_record -p /dev/ttyACM0 -n "用户名" -d 300
```

### AI 音乐生成

```bash
python -m eeg_music.reader.DeepseekReader --prompt "创作一首快乐的小曲子"
```

## 🎼 传感器映射

- **距离传感器** → 音符选择
- **滑动电位器** → 音符持续时间
- **旋转电位器** → 音阶选择
- **脑电注意力** → 音符强度
- **脑电情绪** → 乐器选择 (0=钢琴 1=小提琴 2=小号 3=古筝)

## 📊 数据格式

### Arduino 数据格式

```
时间戳,距离,音阶,音符,频率,电位器,旋转电位器,按钮状态
2024-01-01 12:00:00,25.5,C Major,3,329.63,2.5,G Major,0
```

### 脑电数据格式

```json
{
  "timestamp": "2024-01-01 12:00:00",
  "attention": 75,
  "meditation": 60,
  "delta": 12000,
  "theta": 15000,
  "lowAlpha": 8000,
  "highAlpha": 9000,
  "lowBeta": 12000,
  "highBeta": 8000,
  "lowGamma": 5000,
  "midGamma": 3000
}
```

## 📄 许可证

本项目采用 MIT 许可证 - 查看 [LICENSE](LICENSE) 文件了解详情。

## 📞 联系方式

如有问题或建议，请通过以下方式联系：

- 创建 GitHub Issue
- 发送邮件至项目维护者

---

_让音乐与科技完美融合，用脑电波奏响未来之声！_ 🎵🧠✨
