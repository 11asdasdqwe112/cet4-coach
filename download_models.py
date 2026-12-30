"""下载练习所需的 Vosk 语音模型（中文 + 英文，各约 40MB）。

用法：
  python download_models.py          # 下载缺失的模型
  python download_models.py --lang en
"""

from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

import config

URLS = {
    "cn": "https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip",
    "en": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
}
NAMES = {"cn": config.CN_MODEL_NAME, "en": config.EN_MODEL_NAME}


def reporthook(block_num: int, block_size: int, total_size: int) -> None:
    if total_size <= 0:
        return
    done = min(block_num * block_size, total_size)
    sys.stdout.write(f"\r  下载进度 {done / total_size * 100:5.1f}%")
    sys.stdout.flush()


def ensure_model(lang: str) -> Path | None:
    name = NAMES[lang]
    target = config.MODEL_DIR / name
    if target.exists() and any(target.iterdir()):
        print(f"[{lang}] 模型已存在：{target}")
        return target
    # 已经在别的项目里下载过就直接复用
    for extra in config.EXTRA_MODEL_DIRS:
        candidate = extra / name
        if candidate.exists():
            print(f"[{lang}] 复用已有模型：{candidate}")
            return candidate

    config.MODEL_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = config.MODEL_DIR / f"{name}.zip"
    print(f"[{lang}] 开始下载 {URLS[lang]}")
    try:
        urllib.request.urlretrieve(URLS[lang], zip_path, reporthook)
    except Exception as exc:
        print(f"\n[{lang}] 下载失败：{exc}\n可手动下载后解压到 {config.MODEL_DIR}")
        return None

    print(f"\n[{lang}] 解压中……")
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(config.MODEL_DIR)
    extracted = config.MODEL_DIR / name
    if extracted.exists() and extracted != target:
        shutil.move(str(extracted), str(target))
    zip_path.unlink(missing_ok=True)
    print(f"[{lang}] 模型就绪：{target}")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="下载 Vosk 语音模型")
    parser.add_argument("--lang", choices=["cn", "en", "all"], default="all")
    args = parser.parse_args()

    langs = ["cn", "en"] if args.lang == "all" else [args.lang]
    results = [ensure_model(lang) for lang in langs]
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
