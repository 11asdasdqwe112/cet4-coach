"""英语四级「语音 + 视觉」陪练 —— 本地网页版入口。

浏览器端负责摄像头、录音、播报，服务端只做四件事：
  OCR 文字提取 / 语音转写 / 大模型批改 / 练习记录读写

启动：python webapp.py（或双击 一键启动.bat），浏览器会自动打开 http://127.0.0.1:8765
所有接口统一返回 JSON；任何异常都转成 {"ok": false, "error": "中文说明"}，不向前端抛堆栈。
"""

from __future__ import annotations

import base64
import binascii
import logging
import threading
import webbrowser

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

import config
import grader
import ocr_engine
import storage
from asr import ASRError, BaiduASR

logger = logging.getLogger("coach.web")

# 实例只创建一次：token 可在多次请求间复用（测试里 monkeypatch 类方法即可绕过网络）
_ocr = ocr_engine.BaiduOCR()
_asr = BaiduASR()

ALLOWED_MODES = ("translate", "sentence")
_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _fail(message: str):
    return jsonify({"ok": False, "error": message})


def _looks_like_image(data: bytes) -> bool:
    return data.startswith(_JPEG_MAGIC) or data.startswith(_PNG_MAGIC)


def _decode_audio(raw: str) -> bytes:
    """base64（可带 data URL 前缀）-> WAV 字节流。"""
    text = raw.split(",", 1)[1] if raw.startswith("data:") else raw
    try:
        return base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("录音数据不是合法的 base64。") from exc


def create_app() -> Flask:
    app = Flask(__name__)

    # ------------------------------------------------------------ 页面
    @app.get("/")
    def index():
        return render_template("index.html")

    # ------------------------------------------------------------ 状态
    @app.get("/api/status")
    def api_status():
        return jsonify({
            "ok": True,
            "llm": bool(config.LLM_API_KEY),
            "ocr": bool(config.BAIDU_API_KEY and config.BAIDU_SECRET_KEY),
        })

    # ------------------------------------------------------------ OCR
    @app.post("/api/ocr")
    def api_ocr():
        upload = request.files.get("image")
        if upload is None:
            return _fail("没有收到图片，请重新拍照或选择文件。")
        data = upload.read()
        if not data:
            return _fail("图片内容为空，请重新拍照或选择文件。")
        if not _looks_like_image(data):
            return _fail("这不是有效的 JPG/PNG 图片，请重新拍照或换一张图片。")
        if not (config.BAIDU_API_KEY and config.BAIDU_SECRET_KEY):
            return _fail("未配置百度 OCR 密钥：请在 .env 中填写 BAIDU_OCR_API_KEY / "
                         "BAIDU_OCR_SECRET_KEY，然后重启服务。")
        try:
            lines = _ocr.recognize(data)
        except ocr_engine.OCRError as exc:
            return _fail(str(exc))
        except Exception as exc:                      # 兜底：不让异常冒成 500
            logger.exception("OCR 未预期异常")
            return _fail(f"识别失败：{exc}")
        if not lines:
            return _fail("没有识别到文字，换个角度或换一张更清晰的图片试试。")
        return jsonify({"ok": True, "lines": lines})

    # ------------------------------------------------------------ 语音转写
    @app.post("/api/asr")
    def api_asr():
        payload = request.get_json(silent=True) or {}
        raw = payload.get("wav")
        if not isinstance(raw, str) or not raw.strip():
            return _fail("没有收到录音数据，请重新录制。")
        lang = payload.get("lang") if payload.get("lang") in config.ASR_DEV_PID else "cn"
        try:
            wav = _decode_audio(raw)
        except ValueError as exc:
            return _fail(f"录音数据格式不正确：{exc}")
        if len(wav) <= 44:
            return _fail("这段录音几乎是空的，请重新说一次。")
        try:
            text = _asr.transcribe(wav, lang)
        except ASRError as exc:
            return _fail(str(exc))
        except Exception as exc:                      # 兜底：不让异常冒成 500
            logger.exception("语音识别未预期异常")
            return _fail(f"语音识别失败：{exc}")
        if not text:
            return _fail("没有听清你说的话，请靠近麦克风、放慢语速再说一次。")
        return jsonify({"ok": True, "text": text})

    # ------------------------------------------------------------ 批改
    @app.post("/api/grade")
    def api_grade():
        payload = request.get_json(silent=True) or {}
        mode = str(payload.get("mode") or "").strip()
        source = str(payload.get("source") or "").strip()
        answer = str(payload.get("answer") or "").strip()
        if mode not in ALLOWED_MODES:
            return _fail("练习模式无效，请选择「说英文 · 造句」或「说中文 · 英译汉」。")
        if not source:
            return _fail("题干为空：请先拍照识别或手动输入要练习的英文。")
        if not answer:
            return _fail("回答为空：请先点「开始回答」，说完再批改。")
        try:
            result, engine = grader.grade(mode, source, answer)
        except Exception as exc:                      # 兜底：批改异常返回中文提示
            logger.exception("批改未预期异常")
            return _fail(f"批改失败：{exc}")
        try:
            storage.save_record(mode, source, answer, engine, result)
        except OSError as exc:
            logger.warning("练习记录保存失败（不影响结果展示）：%s", exc)
        return jsonify({"ok": True, "result": result, "engine": engine})

    # ------------------------------------------------------------ 记录
    @app.get("/api/history")
    def api_history():
        try:
            items = storage.load_records()
        except OSError as exc:
            return _fail(f"读取今日记录失败：{exc}")
        items.reverse()                               # 今天的记录按时间倒序（最新在前）
        return jsonify({"ok": True, "items": items})

    # ------------------------------------------------------------ 统一兜底
    @app.errorhandler(Exception)
    def handle_error(exc: Exception):
        if isinstance(exc, HTTPException):            # 404/405 等交回 Flask 默认行为
            return exc
        logger.exception("未处理的异常")
        return _fail(f"服务内部错误：{exc}")

    return app


app = create_app()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s", datefmt="%H:%M:%S")
    url = f"http://{config.WEB_HOST}:{config.WEB_PORT}"
    print(f"英语四级陪练已启动：{url}    （关闭本窗口即退出）")
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=config.WEB_HOST, port=config.WEB_PORT, threaded=True, debug=False)
