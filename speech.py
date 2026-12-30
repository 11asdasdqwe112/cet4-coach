"""语音模块：录一段回答并识别成文字（中文/英文两种模型），以及 TTS 播报。

和上一个项目不同，这里是“一问一答”式录音：
  按回车开始说 -> 实时显示识别内容 -> 说完停顿约 2 秒自动结束（或超时强制结束）。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import config

logger = logging.getLogger("coach.speech")


class SpeechError(RuntimeError):
    pass


def find_model(lang: str) -> Path:
    """按语言找模型目录，找不到就提示先运行 download_models.py。"""
    name = config.CN_MODEL_NAME if lang == "cn" else config.EN_MODEL_NAME
    for directory in [config.MODEL_DIR, *config.EXTRA_MODEL_DIRS]:
        candidate = directory / name
        if candidate.exists():
            return candidate
    raise SpeechError(f"未找到 {lang} 语音模型 {name}，请先运行 python download_models.py --lang {lang}")


class SpeechRecognizer:
    """一个实例对应一种语言；模型只加载一次，可反复录音。"""

    _models: dict = {}          # lang -> vosk.Model，全局缓存，避免每次录音都重载

    def __init__(self, lang: str = "en") -> None:
        if lang not in ("cn", "en"):
            raise ValueError("lang 只能是 cn 或 en")
        self.lang = lang
        try:
            from vosk import Model, SetLogLevel
        except ImportError as exc:
            raise SpeechError(f"未安装 vosk：{exc}，请先 pip install vosk sounddevice") from exc

        SetLogLevel(-1)
        if lang not in self._models:
            model_path = find_model(lang)
            logger.info("加载 %s 语音模型：%s", lang, model_path)
            self._models[lang] = Model(str(model_path))
        self.model = self._models[lang]

    # ------------------------------------------------------------ 录音识别
    def listen(self, on_partial=None, on_level=None, should_stop=None) -> str:
        """录一段回答，返回识别文本；没有听到内容时返回空字符串。

        on_partial(文本)：识别进度回调（GUI 用来实时显示）
        on_level(0~100)：音量回调（GUI 音量条）
        should_stop() -> bool：外部停止信号（GUI 的“停止”按钮）
        """
        import numpy as np
        import sounddevice as sd
        from vosk import KaldiRecognizer

        recognizer = KaldiRecognizer(self.model, config.AUDIO_SAMPLE_RATE)
        finals: list[str] = []
        last_partial = ""
        heard_anything = False
        started = time.time()
        last_activity = started

        print("请开始回答（说完停顿约 2 秒自动结束，最长 %d 秒）……" % config.MAX_ANSWER_SECONDS)
        try:
            with sd.RawInputStream(
                samplerate=config.AUDIO_SAMPLE_RATE,
                blocksize=config.AUDIO_BLOCK_SIZE,
                dtype="int16",
                channels=1,
                device=config.AUDIO_DEVICE,
            ) as stream:
                while True:
                    data, _ = stream.read(config.AUDIO_BLOCK_SIZE)
                    chunk = bytes(data)
                    now = time.time()

                    if on_level is not None:
                        samples = np.frombuffer(chunk, dtype=np.int16).astype(np.int32)
                        on_level(int(min(100, np.abs(samples).mean() / 30)))

                    if recognizer.AcceptWaveform(chunk):
                        text = json.loads(recognizer.Result()).get("text", "").strip()
                        if text:
                            finals.append(text)
                            heard_anything = True
                            last_activity = now
                            if on_partial is not None:
                                on_partial(self._join(finals))
                            else:
                                print(f"\r  已识别：{self._join(finals)}      ")
                    else:
                        partial = json.loads(recognizer.PartialResult()).get("partial", "").strip()
                        if partial and partial != last_partial:
                            last_partial = partial
                            heard_anything = True
                            last_activity = now
                            if on_partial is not None:
                                on_partial(partial)
                            else:
                                print(f"\r  识别中：{partial[-60:]}", end="", flush=True)

                    if should_stop is not None and should_stop():
                        break

                    if now - started >= config.MAX_ANSWER_SECONDS:
                        print("\n  已到最长录音时间，自动结束。")
                        break
                    if (heard_anything and now - started >= config.MIN_ANSWER_SECONDS
                            and now - last_activity >= config.SILENCE_STOP_SECONDS):
                        break
        except SpeechError:
            raise
        except Exception as exc:
            raise SpeechError(f"麦克风录音失败：{exc}。请检查麦克风是否被占用。") from exc

        print()     # 换行，盖住“识别中”那行
        text = self._join(finals) or last_partial
        return text.strip()

    def _join(self, parts: list[str]) -> str:
        text = " ".join(p.strip() for p in parts if p.strip())
        # 中文模型会在字之间加空格，去掉才是通顺的中文
        if self.lang == "cn":
            text = text.replace(" ", "")
        return text


class Speaker:
    """pyttsx3 同步播报；中文评论用中文发音人，英文句子用英文发音人。"""

    def __init__(self, enabled: bool = config.TTS_ENABLED) -> None:
        self.enabled = enabled
        self._engine = None

    def _ensure_engine(self):
        if self._engine is not None:
            return self._engine
        import pyttsx3

        engine = pyttsx3.init()
        engine.setProperty("rate", config.TTS_RATE)
        self._engine = engine
        return engine

    def speak(self, text: str, lang: str | None = None) -> None:
        if not self.enabled or not text:
            return
        try:
            engine = self._ensure_engine()
            lang = lang or ("cn" if _has_cjk(text) else "en")
            voice = self._pick_voice(engine, lang)
            if voice:
                engine.setProperty("voice", voice)
            engine.say(text)
            engine.runAndWait()
        except Exception as exc:
            logger.info("TTS 播报失败（已跳过）：%s", exc)

    @staticmethod
    def _pick_voice(engine, lang: str) -> str | None:
        try:
            for voice in engine.getProperty("voices"):
                tag = f"{voice.id} {voice.name}".lower()
                is_zh = "chinese" in tag or "zh" in tag or "huihui" in tag
                if (lang == "cn" and is_zh) or (lang == "en" and not is_zh and "en" in tag):
                    return voice.id
        except Exception:
            pass
        return None


def _has_cjk(text: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in text)


class AsyncSpeaker:
    """专用播报线程 + 队列：speak() 立即返回，不会阻塞调用方。

    pyttsx3 底层是 SAPI/COM，引擎必须始终在同一个线程里创建和使用，
    否则多次播报后容易在退出时崩溃，所以 GUI 里统一走这个类。
    """

    def __init__(self) -> None:
        import queue
        import threading

        self._queue: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="tts", daemon=True)
        self._thread.start()

    def speak(self, text: str, lang: str | None = None) -> None:
        if text:
            self._queue.put((text, lang))

    def stop(self) -> None:
        self._queue.put(None)

    def _run(self) -> None:
        speaker = Speaker()
        while True:
            item = self._queue.get()
            if item is None:
                break
            text, lang = item
            speaker.speak(text, lang)
