"""取图模块：摄像头拍照 / 全屏截图 / 读取本地图片，统一输出 JPEG 字节流。

OCR 接口接收的是图片字节，所以这里所有来源最后都走 encode_jpeg()。
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

import config

logger = logging.getLogger("coach.capture")


def encode_jpeg(image: np.ndarray) -> bytes:
    """BGR 图像 -> JPEG 字节流（OCR 请求体用）。"""
    ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    if not ok:
        raise RuntimeError("图片编码失败")
    return buf.tobytes()


def save_capture(image: np.ndarray, tag: str = "capture") -> Path:
    """留存练习时的原始图片，方便事后核对 OCR 是否看错了。"""
    config.CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    path = config.CAPTURE_DIR / f"{tag}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
    path.write_bytes(encode_jpeg(image))
    logger.info("图片已保存：%s", path)
    return path


def capture_from_camera(camera_index: int = config.CAMERA_INDEX) -> np.ndarray | None:
    """打开摄像头预览，空格拍照，q 取消；返回 BGR 图像。"""
    cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        logger.error("无法打开摄像头 %s，请检查设备或改用 --source screen / file。", camera_index)
        return None

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, config.FRAME_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, config.FRAME_HEIGHT)
    logger.info("摄像头已打开：对准书本/屏幕，按【空格】拍照，按【q】取消。")

    captured = None
    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                logger.error("摄像头读取失败。")
                return None
            frame = cv2.flip(frame, 1)      # 镜像预览，符合自拍习惯
            preview = frame.copy()
            cv2.putText(preview, "SPACE: capture   Q: cancel", (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
            cv2.imshow("Capture - SPACE to shoot", preview)

            key = cv2.waitKey(1) & 0xFF
            if key == ord(" "):
                captured = frame
                break
            if key == ord("q"):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()
    return captured


def capture_screen() -> np.ndarray | None:
    """全屏截图。用法：先把单词/长难句显示在屏幕上，再执行本函数。"""
    try:
        from PIL import ImageGrab
    except ImportError:
        logger.error("缺少 Pillow，无法截图：pip install Pillow")
        return None
    try:
        # 倒数几秒，给用户时间切回要截的窗口
        import time

        for i in range(3, 0, -1):
            print(f"  {i} 秒后截取当前全屏，请确保要练习的内容已显示在屏幕上……")
            time.sleep(1)
        image = ImageGrab.grab(all_screens=True).convert("RGB")
        return cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
    except Exception as exc:
        logger.error("截图失败：%s", exc)
        return None


def load_image(path: str | Path) -> np.ndarray | None:
    """读取本地图片，用 imdecode 兼容中文路径。"""
    path = Path(path)
    if not path.exists():
        logger.error("图片不存在：%s", path)
        return None
    data = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        logger.error("图片解码失败：%s", path)
    return image
