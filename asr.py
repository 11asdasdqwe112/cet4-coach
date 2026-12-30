"""语音转写模块：调用百度在线语音识别（短语音版），把浏览器录好的 WAV 转成文字。

浏览器负责录音与重采样（16kHz / 单声道 / 16bit），这里只做 base64 上传与结果解析。
文档：https://cloud.baidu.com/doc/SPEECH/s/Jk5dw2v3m
"""

from __future__ import annotations

import base64
import json
import logging
import time

import requests

import config

logger = logging.getLogger("coach.asr")

TOKEN_CACHE = config.LOG_DIR / "baidu_asr_token.json"

# 未开通服务/账号不对时最常见的提示，多个错误码共用
_ENABLE_HINT = "请在百度智能云控制台开通语音识别服务，并确认 BAIDU_OCR_API_KEY/SECRET 相同账号。"


class ASRError(RuntimeError):
    """语音识别失败，错误信息直接面向用户。"""


class BaiduASR:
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

    def _clear_token(self) -> None:
        self._token = None
        self._token_expire_at = 0.0
        try:
            TOKEN_CACHE.unlink()
        except OSError:
            pass

    def get_token(self) -> str:
        if self._token and time.time() < self._token_expire_at:
            return self._token
        if self._load_cached_token():
            return self._token  # type: ignore[return-value]
        if not self.api_key or not self.secret_key:
            raise ASRError("未配置百度语音识别密钥：请在 .env 中填写 BAIDU_OCR_API_KEY / "
                           "BAIDU_OCR_SECRET_KEY（与 OCR 同一个账号），然后重启服务。")

        try:
            resp = requests.post(
                config.ASR_TOKEN_URL,
                params={"grant_type": "client_credentials",
                        "client_id": self.api_key,
                        "client_secret": self.secret_key},
                timeout=config.ASR_TIMEOUT,
            )
            data = resp.json()
        except requests.RequestException as exc:
            raise ASRError(f"获取百度语音识别 token 失败（网络问题）：{exc}") from exc
        except ValueError as exc:
            raise ASRError("百度 token 接口返回了非 JSON 内容，请检查网络/代理。") from exc

        if "access_token" not in data:
            raise ASRError(f"百度语音识别鉴权失败：{data.get('error_description') or data}。{_ENABLE_HINT}")

        self._token = data["access_token"]
        # 官方有效期一般 30 天，提前一天过期，避免边界问题
        self._token_expire_at = time.time() + int(data.get("expires_in", 2592000)) - 86400
        self._save_token()
        logger.info("百度语音识别 token 已获取并缓存。")
        return self._token

    # ------------------------------------------------------------ 识别
    def transcribe(self, wav_bytes: bytes, lang: str = "cn") -> str:
        """16k/单声道/16bit 的 WAV 字节流 -> 识别文本（可能为空字符串）。"""
        if not wav_bytes:
            raise ASRError("没有收到录音数据，请重新录制。")
        dev_pid = config.ASR_DEV_PID.get(lang, config.ASR_DEV_PID["cn"])
        return self._request(wav_bytes, dev_pid, retry=True)

    def _request(self, wav_bytes: bytes, dev_pid: int, retry: bool) -> str:
        payload = {
            "format": "wav",
            "rate": 16000,
            "channel": 1,
            "cuid": "cet4-coach",
            "token": self.get_token(),
            "dev_pid": dev_pid,
            "len": len(wav_bytes),          # 必填：音频字节数，缺失会报 3300 json speech not found
            "speech": base64.b64encode(wav_bytes).decode("ascii"),
        }
        try:
            resp = requests.post(
                config.ASR_API_URL,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=config.ASR_TIMEOUT,
            )
            data = resp.json()
        except requests.RequestException as exc:
            raise ASRError(f"语音识别请求失败（网络问题）：{exc}") from exc
        except ValueError as exc:
            raise ASRError("语音识别接口返回了非 JSON 内容，请检查网络/代理。") from exc

        err_no = data.get("err_no", -1)
        if err_no == 0:
            return "".join(data.get("result") or []).strip()
        if err_no in (3301, 3302) and retry:
            # token 失效/鉴权失败：清缓存后重试一次
            self._clear_token()
            logger.info("语音识别鉴权失败（err_no=%s），已清缓存重试。", err_no)
            return self._request(wav_bytes, dev_pid, retry=False)

        raise ASRError(f"语音识别失败（错误码 {err_no}：{data.get('err_msg') or '未知错误'}）。{_ENABLE_HINT}")


transcribe = BaiduASR().transcribe
