import os
import requests
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

# 定义模型列表
MODELS = {
    "violin": "models/timbre_transfer_colab/2021-07-08/solo_violin_ckpt",
    "saxophone": "models/timbre_transfer_colab/2021-07-08/solo_tenor_saxophone_ckpt",
    "flute": "models/timbre_transfer_colab/2021-07-08/solo_flute_ckpt",
    "trumpet": "models/timbre_transfer_colab/2021-07-08/solo_trumpet_ckpt",
}

BASE_URL = "https://storage.googleapis.com/ddsp"


def download_file(url, save_path):
    print(f"Downloading {url}...")
    response = requests.get(url, stream=True)
    if response.status_code == 200:
        with open(save_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        print(f"Saved to {save_path}")
    else:
        print(f"Failed to download {url}")


def download_model(instrument):
    if instrument not in MODELS:
        print(f"Instrument {instrument} not found.")
        return

    prefix = MODELS[instrument]
    # 1. 获取文件列表 (XML格式)
    list_url = f"{BASE_URL}?prefix={prefix}/"
    resp = requests.get(list_url)

    if resp.status_code != 200:
        print("Failed to access bucket.")
        return

    # 2. 解析 XML 找到所有文件 Key
    # XML 命名空间通常是 http://doc.s3.amazonaws.com/2006-03-01
    root = ET.fromstring(resp.content)
    ns = {"ns": "http://doc.s3.amazonaws.com/2006-03-01"}

    keys = [x.text for x in root.findall(".//ns:Key", ns)]

    # 3. 创建本地目录
    local_dir = os.path.join("data/models", instrument)
    os.makedirs(local_dir, exist_ok=True)

    # 4. 逐个下载
    for key in keys:
        if key.endswith("/"):
            continue  # 跳过文件夹本身

        filename = os.path.basename(key)
        file_url = f"{BASE_URL}/{key}"
        save_path = os.path.join(local_dir, filename)

        if os.path.exists(save_path):
            print(f"File {filename} exists, skipping...")
            continue

        download_file(file_url, save_path)

    print(f"\n[Success] {instrument} model downloaded to {local_dir}")


if __name__ == "__main__":
    # # 下载小提琴 (代表二胡基因)
    # download_model("violin")
    # # 下载萨克斯 (代表吉他基因)
    # download_model("saxophone")
    download_model("flute")
    download_model("trumpet")
