"""图形界面版：英语四级「语音 + 视觉」随身陪练（PySide6）。

运行：python gui.py
所有识别/批改都在工作线程里执行，界面不会卡死；
OCR、语音、评分逻辑完全复用 ocr_engine / speech / grader，不在此重复实现。
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime

import cv2
import numpy as np
from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFileDialog, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QSplitter, QTextBrowser, QVBoxLayout, QWidget,
)

import config
from capture import encode_jpeg, load_image, save_capture
from grader import grade
from ocr_engine import BaiduOCR, OCRError
from speech import AsyncSpeaker, SpeechError, SpeechRecognizer

logger = logging.getLogger("coach.gui")

STYLE = """
QWidget { font-family: 'Microsoft YaHei'; font-size: 13px; color: #2b3440; }
QMainWindow { background: #eef1f6; }
QGroupBox {
    background: #ffffff; border: 1px solid #dfe4ec; border-radius: 10px;
    margin-top: 16px; padding-top: 10px; font-weight: bold;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #55617a; }
QPushButton {
    background: #ffffff; border: 1px solid #cfd8e3; border-radius: 6px; padding: 8px 12px;
}
QPushButton:hover { background: #f0f4ff; border-color: #7aa2f7; }
QPushButton:checked {
    background: #e7f0ff; border: 2px solid #3b82f6; color: #1d4ed8; font-weight: bold;
}
QPushButton#recordBtn {
    background: #3b82f6; color: #ffffff; border: none; border-radius: 8px;
    font-size: 16px; font-weight: bold; padding: 13px;
}
QPushButton#recordBtn:hover { background: #2f6fe0; }
QPushButton#recordBtn[recording="true"] { background: #e05252; }
QPlainTextEdit, QLineEdit {
    border: 1px solid #d6dde8; border-radius: 6px; padding: 7px; background: #fbfcfe;
}
QListWidget, QTextBrowser { border: 1px solid #dfe4ec; border-radius: 8px; background: #ffffff; }
QProgressBar { border: none; background: #e3e8f0; border-radius: 4px; }
QProgressBar::chunk { background: #4ade80; border-radius: 4px; }
QLabel#langBadge {
    background: #fff7e6; color: #b45309; border: 1px solid #fde3b0;
    border-radius: 6px; padding: 6px;
}
QLabel#preview { background: #20252b; color: #9aa4af; border-radius: 8px; }
QSplitter::handle { background: #eef1f6; }
"""


# ====================================================================== 工作线程
class OcrWorker(QThread):
    done = Signal(list)
    failed = Signal(str)

    def __init__(self, image_bytes: bytes) -> None:
        super().__init__()
        self.image_bytes = image_bytes

    def run(self) -> None:
        try:
            self.done.emit(BaiduOCR().recognize(self.image_bytes))
        except OCRError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:                    # 兜底，避免线程静默死掉
            self.failed.emit(f"OCR 异常：{exc}")


class AsrWorker(QThread):
    partial = Signal(str)
    level = Signal(int)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, lang: str) -> None:
        super().__init__()
        self.lang = lang
        self._stop = False

    def request_stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            recognizer = SpeechRecognizer(self.lang)     # 模型全局缓存，第二次起不再加载
            text = recognizer.listen(
                on_partial=self.partial.emit,
                on_level=self.level.emit,
                should_stop=lambda: self._stop,
            )
            self.done.emit(text)
        except SpeechError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"语音识别异常：{exc}")


class GradeWorker(QThread):
    done = Signal(dict, str)
    failed = Signal(str)

    def __init__(self, mode: str, target: str, answer: str, tts: AsyncSpeaker) -> None:
        super().__init__()
        self.mode, self.target, self.answer = mode, target, answer
        self.tts = tts

    def run(self) -> None:
        try:
            result, engine = grade(self.mode, self.target, self.answer)
            self.done.emit(result, engine)
            # 播报走专用线程，界面和批改线程都不阻塞
            self.tts.speak(f"得分 {result['score']} 分。{result['comment']}", lang="cn")
            if result["corrected"]:
                self.tts.speak(result["corrected"])
        except Exception as exc:
            self.failed.emit(f"批改异常：{exc}")


# ====================================================================== 主窗口
class CoachWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("英语四级 · 语音+视觉随身陪练")
        self.resize(1200, 800)

        self.tts = AsyncSpeaker()
        self.cap: cv2.VideoCapture | None = None
        self.current_frame: np.ndarray | None = None
        self.image: np.ndarray | None = None
        self.answer = ""
        self.asr_worker: AsrWorker | None = None
        self._workers: list[QThread] = []           # 防止 worker 被垃圾回收

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_frame)

        self._build_ui()
        self.update_mode_ui()
        self.load_history()
        self.log("就绪：先拍照/截图/选图片，再开口回答。")

    # ------------------------------------------------------------ 界面搭建
    def _build_ui(self) -> None:
        # 左侧：图像区
        self.image_label = QLabel("还没有图片\n\n点击「打开摄像头」拍照，或「选图片」「截图」")
        self.image_label.setObjectName("preview")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(460, 340)

        self.btn_camera = QPushButton("打开摄像头")
        self.btn_camera.clicked.connect(self.toggle_camera)
        btn_shot = QPushButton("拍照")
        btn_shot.clicked.connect(self.take_photo)
        btn_screen = QPushButton("截图")
        btn_screen.clicked.connect(self.grab_screen)
        btn_file = QPushButton("选图片")
        btn_file.clicked.connect(self.choose_file)

        row = QHBoxLayout()
        for b in (self.btn_camera, btn_shot, btn_screen, btn_file):
            row.addWidget(b)

        left = QGroupBox("① 题目图片")
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(self.image_label, 1)
        left_layout.addLayout(row)

        # 右侧：练习区（模式选择做成大按钮，一眼看清自己该说哪种语言）
        self.btn_sentence = QPushButton("说英文 · 造句")
        self.btn_translate = QPushButton("说中文 · 英译汉")
        for b in (self.btn_sentence, self.btn_translate):
            b.setCheckable(True)
            b.setMinimumHeight(44)
        self.btn_sentence.setChecked(True)          # 默认练口语：说英文
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.btn_sentence)
        group.addButton(self.btn_translate)
        group.buttonClicked.connect(lambda *_: self.update_mode_ui())

        mode_row = QHBoxLayout()
        mode_row.addWidget(self.btn_sentence)
        mode_row.addWidget(self.btn_translate)

        self.lang_badge = QLabel()
        self.lang_badge.setObjectName("langBadge")
        self.lang_badge.setWordWrap(True)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("OCR 识别结果会显示在这里，也可以直接输入/修改英文……")

        self.target_edit = QLineEdit()

        self.btn_record = QPushButton()
        self.btn_record.setObjectName("recordBtn")
        self.btn_record.clicked.connect(self.toggle_record)

        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setTextVisible(False)
        self.level_bar.setFixedHeight(8)

        self.status_label = QLabel("等待图片")
        self.answer_label = QLabel("你的回答：（还没有）")
        self.answer_label.setWordWrap(True)

        right = QGroupBox("② 开口练习")
        right_layout = QVBoxLayout(right)
        right_layout.addLayout(mode_row)
        right_layout.addWidget(self.lang_badge)
        right_layout.addWidget(self.text_edit, 1)
        right_layout.addWidget(self.target_edit)
        right_layout.addWidget(self.btn_record)
        right_layout.addWidget(self.level_bar)
        right_layout.addWidget(self.status_label)
        right_layout.addWidget(self.answer_label)

        top = QSplitter(Qt.Horizontal)
        top.addWidget(left)
        top.addWidget(right)
        top.setSizes([520, 660])

        # 底部：批改结果 + 历史
        self.result_view = QTextBrowser()
        self.result_view.setOpenExternalLinks(False)
        result_box = QGroupBox("③ 批改结果")
        result_layout = QVBoxLayout(result_box)
        result_layout.addWidget(self.result_view)

        self.history_list = QListWidget()
        history_box = QGroupBox("今日练习记录")
        history_layout = QVBoxLayout(history_box)
        history_layout.addWidget(self.history_list)

        bottom = QSplitter(Qt.Horizontal)
        bottom.addWidget(result_box)
        bottom.addWidget(history_box)
        bottom.setSizes([840, 340])

        main_split = QSplitter(Qt.Vertical)
        main_split.addWidget(top)
        main_split.addWidget(bottom)
        main_split.setSizes([480, 300])
        self.setCentralWidget(main_split)
        self.statusBar().showMessage("就绪")

    # ------------------------------------------------------------ 模式与语言提示
    def current_mode(self) -> str:
        return "sentence" if self.btn_sentence.isChecked() else "translate"

    def update_mode_ui(self) -> None:
        english = self.current_mode() == "sentence"
        lang_text = "英文（en-us）" if english else "中文"
        self.lang_badge.setText(
            f"当前语音识别：{lang_text}　｜　"
            + ("用上方指定的单词/短语说一句英文，说完自动评分纠错"
               if english else "看着英文说出中文意思，说完自动评分")
        )
        self.btn_record.setText(f"● 开始回答（{'说英文' if english else '说中文'}）")
        self.target_edit.setEnabled(english)
        self.target_edit.setPlaceholderText(
            "输入要练习的单词/短语，留空则用第一行" if english else "英译汉模式：直接对上方整段英文作答")

    # ------------------------------------------------------------ 工具
    def log(self, message: str) -> None:
        self.statusBar().showMessage(message)
        logger.info(message)

    @staticmethod
    def to_pixmap(frame: np.ndarray, width: int = 640) -> QPixmap:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, _ = rgb.shape
        image = QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888).copy()
        return QPixmap.fromImage(image).scaledToWidth(width, Qt.SmoothTransformation)

    def show_image(self, frame: np.ndarray) -> None:
        self.image_label.setPixmap(self.to_pixmap(frame, self.image_label.width() or 480))

    # ------------------------------------------------------------ 摄像头
    def toggle_camera(self) -> None:
        if self.cap is not None:
            self.stop_camera()
            self.log("摄像头已关闭。")
            return
        cap = cv2.VideoCapture(config.CAMERA_INDEX, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(config.CAMERA_INDEX)
        if not cap.isOpened():
            QMessageBox.warning(self, "摄像头", "无法打开摄像头，请检查设备或改用截图/选图片。")
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, config.FRAME_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, config.FRAME_HEIGHT)
        self.cap = cap
        self.timer.start(30)
        self.btn_camera.setText("关闭摄像头")
        self.log("摄像头预览中，对准英文后点「拍照」。")

    def stop_camera(self) -> None:
        self.timer.stop()
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        self.btn_camera.setText("打开摄像头")

    def update_frame(self) -> None:
        if self.cap is None:
            return
        ok, frame = self.cap.read()
        if ok and frame is not None:
            self.current_frame = cv2.flip(frame, 1)
            self.show_image(self.current_frame)

    def take_photo(self) -> None:
        if self.current_frame is None:
            self.log("请先打开摄像头。")
            return
        frame = self.current_frame.copy()
        self.stop_camera()
        self.set_image(frame, "camera")

    # ------------------------------------------------------------ 截图 / 图片
    def grab_screen(self) -> None:
        self.log("2 秒后截取全屏，请把要练习的内容显示在屏幕上……")
        QTimer.singleShot(2000, self._do_grab)

    def _do_grab(self) -> None:
        try:
            from PIL import ImageGrab

            pil = ImageGrab.grab(all_screens=True).convert("RGB")
            frame = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
            self.set_image(frame, "screen")
        except Exception as exc:
            self.log(f"截图失败：{exc}")

    def choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择图片", "", "图片文件 (*.jpg *.jpeg *.png *.bmp)")
        if not path:
            return
        frame = load_image(path)
        if frame is not None:
            self.set_image(frame, "file")

    # ------------------------------------------------------------ OCR
    def set_image(self, frame: np.ndarray, tag: str) -> None:
        self.image = frame
        self.show_image(frame)
        save_capture(frame, tag)
        self.log("OCR 识别中……")
        worker = OcrWorker(encode_jpeg(frame))
        worker.done.connect(self.on_ocr_done)
        worker.failed.connect(lambda msg: self.log(f"OCR 失败：{msg}"))
        self._start_worker(worker)

    def on_ocr_done(self, lines: list) -> None:
        if not lines:
            self.log("没有识别到文字，换一张更清晰的图片试试。")
            return
        self.text_edit.setPlainText("\n".join(lines))
        self.log(f"OCR 完成，共 {len(lines)} 行。可以修改文本后开始回答。")

    def _start_worker(self, worker: QThread) -> None:
        self._workers.append(worker)
        worker.finished.connect(lambda: self._workers.remove(worker) if worker in self._workers else None)
        worker.start()

    # ------------------------------------------------------------ 录音 + 批改
    def current_target(self) -> tuple[str, str]:
        mode = self.current_mode()
        text = self.text_edit.toPlainText().strip()
        if mode == "sentence":
            target = self.target_edit.text().strip() or (text.splitlines()[0] if text else "")
        else:
            target = text
        return mode, target

    def toggle_record(self) -> None:
        if self.asr_worker is not None and self.asr_worker.isRunning():
            self.asr_worker.request_stop()
            self.log("正在结束录音……")
            return

        mode, target = self.current_target()
        if not target:
            self.log("先提供练习内容（拍照 OCR 或手动输入）。")
            return

        lang = "en" if mode == "sentence" else "cn"
        self.answer = ""
        self.answer_label.setText("你的回答：聆听中……")
        self.btn_record.setProperty("recording", "true")
        self.btn_record.setText("■ 停止回答")
        self.btn_record.style().unpolish(self.btn_record)
        self.btn_record.style().polish(self.btn_record)
        self.log(f"录音中（{lang} 模型），说完停顿约 2 秒自动结束……")

        worker = AsrWorker(lang)
        worker.partial.connect(lambda text: self.answer_label.setText(f"你的回答：{text}"))
        worker.level.connect(self.level_bar.setValue)
        worker.done.connect(self.on_answer)
        worker.failed.connect(self.on_asr_failed)
        worker.done.connect(lambda *_: self.reset_record_button())
        worker.failed.connect(lambda *_: self.reset_record_button())
        self.asr_worker = worker
        self._start_worker(worker)

    def reset_record_button(self) -> None:
        self.btn_record.setProperty("recording", "false")
        self.btn_record.style().unpolish(self.btn_record)
        self.btn_record.style().polish(self.btn_record)
        self.update_mode_ui()
        self.level_bar.setValue(0)

    def on_asr_failed(self, message: str) -> None:
        self.log(message)
        self.answer_label.setText("你的回答：（录音失败）")

    def on_answer(self, text: str) -> None:
        self.answer = text.strip()
        self.answer_label.setText(f"你的回答：{self.answer or '（没有听到内容）'}")
        if not self.answer:
            self.log("没有听到回答，检查麦克风后再试一次。")
            return
        mode, target = self.current_target()
        self.log("大模型批改中……")
        worker = GradeWorker(mode, target, self.answer, self.tts)
        worker.done.connect(self.on_graded)
        worker.failed.connect(lambda msg: self.log(msg))
        self._start_worker(worker)

    # ------------------------------------------------------------ 结果展示
    def on_graded(self, result: dict, engine: str) -> None:
        score = result["score"]
        color = "#2e9e5b" if score >= 80 else ("#d29a00" if score >= 60 else "#d0453e")
        errors = "".join(f"<li>{e}</li>" for e in result["errors"]) or "<li>没有明显问题</li>"
        engine_text = "DeepSeek 批改" if engine == "llm" else "本地粗略评分"
        self.result_view.setHtml(f"""
            <div style="font-size:15px;line-height:1.8">
            <p style="font-size:28px;color:{color};margin:4px 0"><b>{score} 分</b>
               <span style="font-size:12px;color:#888">（{engine_text}）</span></p>
            <p><b>你的回答：</b>{self.answer}</p>
            <p><b>参考答案：</b>{result['corrected'] or '—'}</p>
            <p><b>需要改进：</b></p><ul>{errors}</ul>
            <p><b>更地道的表达：</b>{result['better'] or '—'}</p>
            <p><b>老师点评：</b>{result['comment']}</p>
            </div>""")
        self.log(f"批改完成：{score} 分。")
        self.append_history(score, self.answer)
        self.save_record(result, engine)

    def save_record(self, result: dict, engine: str) -> None:
        mode, target = self.current_target()
        try:
            config.RECORD_DIR.mkdir(parents=True, exist_ok=True)
            path = config.RECORD_DIR / f"practice_{datetime.now():%Y%m%d}.jsonl"
            record = {"time": datetime.now().isoformat(timespec="seconds"), "mode": mode,
                      "source": target, "answer": self.answer, "engine": engine, "result": result}
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            self.log(f"记录保存失败：{exc}")

    # ------------------------------------------------------------ 历史
    def append_history(self, score: int, answer: str) -> None:
        self.history_list.insertItem(0, f"{datetime.now():%H:%M}  {score}分  {answer[:26]}")

    def load_history(self) -> None:
        path = config.RECORD_DIR / f"practice_{datetime.now():%Y%m%d}.jsonl"
        if not path.exists():
            return
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                score = record["result"]["score"]
                self.history_list.addItem(f"{record['time'][11:16]}  {score}分  {record['answer'][:26]}")
        except (OSError, ValueError, KeyError):
            pass

    # ------------------------------------------------------------ 关闭
    def closeEvent(self, event) -> None:
        self.stop_camera()
        if self.asr_worker is not None:
            self.asr_worker.request_stop()
        for worker in list(self._workers):
            worker.wait(1500)
        self.tts.stop()
        event.accept()


def main() -> int:
    # exe 没有控制台，日志写文件，方便排查问题
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if getattr(sys, "frozen", False):
        try:
            config.LOG_DIR.mkdir(parents=True, exist_ok=True)
            handlers = [logging.FileHandler(config.LOG_DIR / "gui.log", encoding="utf-8")]
        except OSError:
            pass
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s",
                        datefmt="%H:%M:%S", handlers=handlers)
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = CoachWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
