"""英语四级「语音 + 视觉」随身陪练 —— 主程序。

练习闭环：
  拍照/截图/图片 -> OCR 提取英文 -> 开口说翻译或造句 -> 大模型批改打分 -> 语音播报反馈

用法：
  python main.py                              # 交互式菜单
  python main.py --source camera              # 直接拍照
  python main.py --source screen              # 3 秒后全屏截图
  python main.py --source file --file a.jpg   # 识别本地图片
  python main.py --source text --text "..."   # 跳过 OCR，直接练习（调试用）
  python main.py --mode sentence              # 造句模式（说英语）
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime

import config
from capture import capture_from_camera, capture_screen, encode_jpeg, load_image, save_capture
from grader import grade
from ocr_engine import BaiduOCR, OCRError
from speech import Speaker, SpeechError, SpeechRecognizer

logger = logging.getLogger("coach")


def setup_logging() -> None:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("[%(asctime)s] %(message)s", datefmt="%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)
    file_handler = logging.FileHandler(config.LOG_DIR / "coach.log", encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)


# ---------------------------------------------------------------- 交互选择
def choose_mode() -> str:
    print("\n选择练习模式：")
    print("  1. 英译汉（看到英文，说出中文意思）")
    print("  2. 造句（用指定单词/短语说一句英文）")
    choice = input("请输入 1 或 2（回车默认 1）：").strip()
    return "sentence" if choice == "2" else "translate"


def choose_source() -> str:
    print("\n选择题目来源：")
    print("  1. 摄像头拍照")
    print("  2. 屏幕截图（3 秒后截全屏）")
    print("  3. 本地图片")
    print("  4. 手动输入文本（跳过 OCR）")
    print("  q. 退出")
    choice = input("请输入：").strip().lower()
    return {"1": "camera", "2": "screen", "3": "file", "4": "text"}.get(choice, "quit")


def pick_target(lines: list[str], mode: str) -> str:
    """从 OCR 结果里选定本次练习的内容。"""
    print("\n识别到的内容：")
    for i, line in enumerate(lines, 1):
        print(f"  {i}. {line}")

    if mode == "sentence":
        target = input("\n要练习的单词/短语（回车使用第 1 行）：").strip()
        return target or lines[0]

    choice = input("\n练习哪一行？（回车 = 全部内容）：").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(lines):
        return lines[int(choice) - 1]
    return "\n".join(lines)


# ---------------------------------------------------------------- 取图 + OCR
def obtain_text(source: str, args, ocr: BaiduOCR) -> list[str] | None:
    """根据来源拿到待练习文本，返回按行的列表；失败返回 None。"""
    if source == "text":
        text = args.text or input("请输入要练习的英文文本：").strip()
        return [text] if text else None

    if source == "camera":
        image = capture_from_camera()
    elif source == "screen":
        image = capture_screen()
    else:
        path = args.file or input("请输入图片路径：").strip().strip('"')
        image = load_image(path)

    if image is None:
        return None
    save_capture(image, tag=source)

    try:
        lines = ocr.recognize(encode_jpeg(image))
    except OCRError as exc:
        logger.error("OCR 失败：%s", exc)
        return None

    if not lines:
        logger.warning("没有识别到文字，换一张更清晰的图片试试。")
        return None
    return lines


# ---------------------------------------------------------------- 一轮练习
def practice_once(target: str, mode: str, recognizer: SpeechRecognizer,
                  speaker: Speaker, auto: bool = False) -> dict | None:
    print("\n" + "-" * 56)
    print(f"本次练习（{config.MODES[mode]}）：\n  {target}")
    if auto:
        print("即将开始录音，请直接开口回答……")
    else:
        input("准备好后按【回车】开始说话……")

    try:
        answer = recognizer.listen()
    except SpeechError as exc:
        logger.error("%s", exc)
        return None

    print(f"\n你的回答：{answer or '（没有听到内容）'}")
    if not answer.strip():
        print("没有听到回答，再试一次吧。")
        return None

    print("正在批改……")
    result, engine = grade(mode, target, answer)
    show_result(result, engine)
    save_record(mode, target, answer, result, engine)

    # 语音播报：先中文点评，再读参考答案（英文句子用英文发音）
    speaker.speak(f"得分 {result['score']} 分。{result['comment']}", lang="cn")
    if result["corrected"]:
        speaker.speak(result["corrected"])
    return result


def show_result(result: dict, engine: str) -> None:
    print("\n" + "=" * 56)
    print(f"得分：{result['score']} 分   （{'大模型批改' if engine == 'llm' else '本地粗略评分'}）")
    if result["corrected"]:
        print(f"参考答案：{result['corrected']}")
    if result["errors"]:
        print("需要改进：")
        for item in result["errors"]:
            print(f"  - {item}")
    if result["better"]:
        print(f"更地道的表达：{result['better']}")
    if result["comment"]:
        print(f"老师点评：{result['comment']}")
    print("=" * 56)


def save_record(mode: str, target: str, answer: str, result: dict, engine: str) -> None:
    """每次练习追加一条 JSON 记录，方便事后复习错句。"""
    try:
        config.RECORD_DIR.mkdir(parents=True, exist_ok=True)
        path = config.RECORD_DIR / f"practice_{datetime.now():%Y%m%d}.jsonl"
        record = {"time": datetime.now().isoformat(timespec="seconds"), "mode": mode,
                  "source": target, "answer": answer, "engine": engine, "result": result}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        logger.info("练习记录已保存：%s", path)
    except OSError as exc:
        logger.info("记录保存失败（不影响练习）：%s", exc)


# ---------------------------------------------------------------- 主流程
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="英语四级语音+视觉随身陪练")
    parser.add_argument("--source", choices=["menu", "camera", "screen", "file", "text"], default="menu")
    parser.add_argument("--mode", choices=["translate", "sentence"], default=None)
    parser.add_argument("--file", help="--source file 时的图片路径")
    parser.add_argument("--text", help="--source text 时的文本内容")
    parser.add_argument("--no-tts", action="store_true", help="关闭语音播报")
    parser.add_argument("--auto", action="store_true",
                        help="免键盘模式：跳过菜单和回车确认，取图后直接录音，批改一次后退出")
    return parser.parse_args()


def main() -> int:
    setup_logging()
    args = parse_args()
    speaker = Speaker(enabled=not args.no_tts)
    ocr = BaiduOCR()
    recognizers: dict[str, SpeechRecognizer] = {}

    print("英语四级「语音 + 视觉」随身陪练")
    print("拍照/截图 -> OCR -> 开口说 -> 大模型批改打分")
    if not config.BAIDU_API_KEY:
        print("提示：未配置百度 OCR 密钥，拍照/截图会提示失败；可先用「手动输入文本」体验。")
    if not config.LLM_API_KEY:
        print("提示：未配置大模型 Key，将使用本地粗略评分。")

    mode = args.mode or ("translate" if args.auto else choose_mode())
    lang = "cn" if mode == "translate" else "en"

    # 免键盘模式：不需要控制台输入，适合直接双击/远程启动做演示
    if args.auto:
        mode = args.mode or "translate"
        lang = "cn" if mode == "translate" else "en"
        source = "camera" if args.source == "menu" else args.source
        lines = obtain_text(source, args, ocr)
        if not lines:
            return 1
        print("识别到的内容：")
        for i, line in enumerate(lines, 1):
            print(f"  {i}. {line}")
        target = "\n".join(lines) if mode == "translate" else lines[0]
        try:
            recognizer = SpeechRecognizer(lang)
            practice_once(target, mode, recognizer, speaker, auto=True)
        except SpeechError as exc:
            logger.error("%s", exc)
            return 1
        return 0

    while True:
        source = choose_source() if args.source == "menu" else args.source
        if source == "quit":
            break

        lines = obtain_text(source, args, ocr)
        if not lines:
            if args.source != "menu":
                break
            continue
        target = pick_target(lines, mode)

        # 模型按语言懒加载，避免两种模型都占内存
        if lang not in recognizers:
            try:
                recognizers[lang] = SpeechRecognizer(lang)
            except SpeechError as exc:
                logger.error("%s", exc)
                return 1

        try:
            practice_once(target, mode, recognizers[lang], speaker)
        except KeyboardInterrupt:
            print("\n已中断当前练习。")
            break

        again = input("\n回车继续练习，输入 q 退出：").strip().lower()
        if again == "q":
            break

    print("练习结束，错句记录保存在 records/ 目录，记得复习。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已退出。")
    except EOFError:
        # 控制台输入被关闭（例如管道输入结束）时安静退出，不打印堆栈
        print("\n输入已结束，退出练习。")
