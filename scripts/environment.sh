# 创建 Conda 环境
source $HOME/anaconda3/etc/profile.d/conda.sh
conda create -n eeg_music python=3.9.21

# 激活环境
conda activate eeg_music

# 配置清华 PyPI 镜像
pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple

# 安装 pyo (需要系统依赖)
# sudo apt-get install -y libsndfile1-dev libportmidi-dev liblo-dev portaudio19-dev libjack-jackd2-dev
pip install pyo
pip install pyserial
pip install torcheeg
pip install moabb
