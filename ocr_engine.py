"""OCR 模块：调用百度文字识别 API，把图片里的英文/中文提取成文本。

流程：API Key + Secret Key 换 access_token（有效期 30 天，本地缓存）-> 调识别接口。
文档：https://cloud.baidu.com/doc/OCR/s/Ck3h7y2ia
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import requests

import config

logger = logging.getLogger("coach.ocr")

TOKEN_CACHE = config.LOG_DIR / "baidu_token.json"


class OCRError(RuntimeError):
    """OCR 调用失败，错误信息直接面向用户。"""


class BaiduOCR:
    def __init__(self, api_key: str = config.BAIDU_API_KEY, secret_key: str = config.BAIDU_SECRET_KEY) -> None:
        self.api_key = api_key
        self.secret_key = secret_key
        self._token: str | None = None
        self._token_expire_at = 0.0

    # ------------------------------------------------------------ token
    def _load_cached_token(self) -> bool:
        try:
            data = json.loads(TOKEN_CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if data.get("expire_at", 0) > time.time() and data.get("token"):
            self._token = data["token"]
            self._token_expire_at = data["expire_at"]
            return True
        return False

    def _save_token(self) -> None:
        try:
            TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
            TOKEN_CACHE.write_text(
                json.dumps({"token": self._token, "expire_at": self._token_expire_at}),
                encoding="utf-8",
            )
        except OSError:
            pass            # 缓存写不进去不影响识别

    def get_token(self) -> str:
        if self._token and time.time() < self._token_expire_at:
            return self._token
        if self._load_cached_token():
            return self._token
        if not self.api_key or not self.secret_key:
            raise OCRError("未配置百度 OCR 密钥：请设置环境变量 BAIDU_OCR_API_KEY / BAIDU_OCR_SECRET_KEY，"
                           "或填入 config.py；也可以用 --source text 先跳过 OCR 体验流程。")

        try:
            resp = requests.post(
                config.OCR_TOKEN_URL,
                params={"grant_type": "client_credentials",
                        "client_id": self.api_key,
                        "client_secret": self.secret_key},
                timeout=config.OCR_TIMEOUT,
            )
            data = resp.json()
        except requests.RequestException as exc:
            raise OCRError(f"获取百度 access_token 失败（网络问题）：{exc}") from exc
        except ValueError as exc:
            raise OCRError("百度 token 接口返回了非 JSON 内容，请检查网络/代理。") from exc

        if "access_token" not in data:
            raise OCRError(f"百度鉴权失败：{data.get('error_description') or data}")

        self._token = data["access_token"]
        # 官方有效期一般 30 天，提前一天过期，避免边界问题
        self._token_expire_at = time.time() + int(data.get("expires_in", 2592000)) - 86400
        self._save_token()
        logger.info("百度 access_token 已获取并缓存。")
        return self._token

    # ------------------------------------------------------------ 识别
    def recognize(self, image_bytes: bytes) -> list[str]:
        """输入 JPG/PNG 字节流，返回按行排列的文字列表。"""
        token = self.get_token()
        try:
            resp = requests.post(
                config.OCR_API_URL,
                params={"access_token": token},
                data={"image": _b64(image_bytes), "language_type": config.OCR_LANGUAGE_TYPE},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=config.OCR_TIMEOUT,
            )
            data = resp.json()
        except requests.RequestException as exc:
            raise OCRError(f"OCR 请求失败（网络问题）：{exc}") from exc
        except ValueError as exc:
            raise OCRError("OCR 接口返回了非 JSON 内容。") from exc

        if "error_code" in data:
            # token 失效时自动重试一次
            if data["error_code"] in (110, 111):
                self._token = None
                self._token_expire_at = 0
                return self.recognize(image_bytes)
            raise OCRError(f"百度 OCR 返回错误 {data['error_code']}：{data.get('error_msg')}")

        lines = [item.get("words", "").strip() for item in data.get("words_result", [])]
        return [line for line in lines if line]


def _b64(raw: bytes) -> str:
    import base64

    return base64.b64encode(raw).decode("ascii")


if __name__ == "__main__":
    # python ocr_engine.py 图片路径
    import sys

    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s")
    if len(sys.argv) < 2:
        print("用法：python ocr_engine.py <图片路径>")
        raise SystemExit(1)
    ocr = BaiduOCR()
    try:
        for line in ocr.recognize(Path(sys.argv[1]).read_bytes()):
            print(line)
    except OCRError as exc:
        print(f"OCR 失败：{exc}")
        raise SystemExit(1)
