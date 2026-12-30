"""英语四级「语音 + 视觉」随身陪练 —— 全局配置。

密钥不写在代码里，按下面任一方式提供：
  1) 项目根目录新建 .env 文件（参考 .env.example，已被 .gitignore 忽略）
  2) 设置系统环境变量：
       setx BAIDU_OCR_API_KEY    "你的百度 API Key"
       setx BAIDU_OCR_SECRET_KEY "你的百度 Secret Key"
       setx LLM_API_KEY          "你的大模型 Key"
"""

import os
import sys
from pathlib import Path

# 打包成 exe 后：模型等只读资源在 _MEIPASS，练习记录等可写数据放在 exe 旁边
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent
    RESOURCE_DIR = BASE_DIR


def _load_dotenv(path: Path) -> None:
    """读取简易 .env（KEY=VALUE，支持 # 注释），已存在的环境变量优先。"""
    if not path.exists():
        return
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)
    except OSError:
        pass


_load_dotenv(BASE_DIR / ".env")

# ---------------------------------------------------------------- 百度 OCR
# 申请：百度智能云 → 文字识别 OCR → 创建应用（个人认证后有免费额度）
BAIDU_API_KEY = os.getenv("BAIDU_OCR_API_KEY", "")
BAIDU_SECRET_KEY = os.getenv("BAIDU_OCR_SECRET_KEY", "")
OCR_TOKEN_URL = "https://aip.baidubce.com/oauth/2.0/token"
# general_basic = 标准版（免费额度多，够用）；
# 若识别书本上的英文长句不够准，可换成 accurate_basic 高精度版
OCR_API_URL = os.getenv("OCR_API_URL", "https://aip.baidubce.com/rest/2.0/ocr/v1/general_basic")
OCR_TIMEOUT = 30
OCR_LANGUAGE_TYPE = "CHN_ENG"   # 中英文混合；纯英文材料也可改 ENG

# ---------------------------------------------------------------- 大模型批改
# 默认 DeepSeek；任何 OpenAI 兼容接口都可以（通义、Kimi 等只改 BASE_URL 和 MODEL）
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_TIMEOUT = 60
LLM_TEMPERATURE = 0.3          # 评分任务不需要太多随机性

# ---------------------------------------------------------------- 语音模型
# 中文模型：英译汉（说中文翻译）；英文模型：造句（说英文句子）
# 模型不入库，首次运行请执行：python download_models.py --lang cn / en
CN_MODEL_NAME = "vosk-model-small-cn-0.22"
EN_MODEL_NAME = "vosk-model-small-en-us-0.15"
MODEL_DIR = Path(os.getenv("VOSK_MODEL_DIR", RESOURCE_DIR / "models"))
EXTRA_MODEL_DIRS: list[Path] = []     # 想复用其他目录的模型时可在此追加

AUDIO_SAMPLE_RATE = 16000
AUDIO_BLOCK_SIZE = 4000        # 0.25 秒
AUDIO_DEVICE = None            # None = 默认麦克风
MAX_ANSWER_SECONDS = 30        # 单次回答最长录音时间
SILENCE_STOP_SECONDS = 1.8     # 说完后静音这么久就自动结束录音
MIN_ANSWER_SECONDS = 1.0       # 防止刚开始的静音被误判为“说完了”

# ---------------------------------------------------------------- 摄像头 / 输出
CAMERA_INDEX = int(os.getenv("CAMERA_INDEX", "0"))
FRAME_WIDTH = 1280             # 拍照分辨率调高一点，OCR 更准
FRAME_HEIGHT = 720
CAPTURE_DIR = BASE_DIR / "captures"
RECORD_DIR = BASE_DIR / "records"
LOG_DIR = BASE_DIR / "logs"

# ---------------------------------------------------------------- TTS
TTS_ENABLED = os.getenv("TTS_ENABLED", "1") not in ("0", "false", "False")
TTS_RATE = 170

# ---------------------------------------------------------------- 练习模式
MODES = {
    "translate": "英译汉：看到英文，说出中文意思",
    "sentence": "造句：用指定的单词/短语说一句英文",
}
