"""英语四级「语音 + 视觉」陪练（本地网页版）—— 全局配置。

运行形态：浏览器端采集 + 本地 Flask 服务。
摄像头、录音、播报全部在浏览器里完成（getUserMedia / WebAudio / speechSynthesis），
本地服务只负责 OCR、语音转写、批改与记录读写，因此依赖只有 flask + requests。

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

# 源码运行：资源与数据都在项目目录；被冻结（frozen）时只读资源在 _MEIPASS，可写数据在程序目录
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

# ---------------------------------------------------------------- 本地 Web 服务
WEB_HOST = "127.0.0.1"          # 只监听本机，不对外暴露
WEB_PORT = 8765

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

# ---------------------------------------------------------------- 百度语音识别
# 与 OCR 使用同一个百度智能云账号；需在控制台开通「语音识别」服务
ASR_TOKEN_URL = "https://openapi.baidu.com/oauth/2.0/token"
ASR_API_URL = os.getenv("ASR_API_URL", "https://vop.baidu.com/server_api")
ASR_DEV_PID = {"cn": 1537, "en": 1737}   # 1537 = 普通话；1737 = 英语
ASR_TIMEOUT = 30

# ---------------------------------------------------------------- 大模型批改
# 默认 DeepSeek；任何 OpenAI 兼容接口都可以（通义、Kimi 等只改 BASE_URL 和 MODEL）
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_TIMEOUT = 60
LLM_TEMPERATURE = 0.3          # 评分任务不需要太多随机性

# ---------------------------------------------------------------- 数据目录
CAPTURE_DIR = BASE_DIR / "captures"
RECORD_DIR = BASE_DIR / "records"
LOG_DIR = BASE_DIR / "logs"

# ---------------------------------------------------------------- 练习模式
MODES = {
    "translate": "英译汉：看到英文，说出中文意思",
    "sentence": "造句：用指定的单词/短语说一句英文",
}
