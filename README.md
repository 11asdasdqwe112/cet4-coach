# 英语四级「语音 + 视觉」随身陪练

[![CI](https://github.com/11asdasdqwe112/cet4-coach/actions/workflows/ci.yml/badge.svg)](https://github.com/11asdasdqwe112/cet4-coach/actions/workflows/ci.yml)

遇到不认识的单词或长难句，**拍照 / 截图 → OCR 提取英文 → 开口说出翻译或造句 → 大模型纠错评分**。
专治备考中的「哑巴英语」，适合碎片化时间练习。

## 功能

- **取题**：摄像头拍照、延时全屏截图、本地图片，三种来源
- **识题**：百度 OCR 提取英文文本，识别结果可手动修改
- **开口**：离线语音识别（Vosk），说完停顿约 2 秒自动结束，无需按键
  - 「说英文 · 造句」：用指定单词/短语说一句英文
  - 「说中文 · 英译汉」：看着英文说出中文意思
- **批改**：大模型按 CET-4 老师角色给分（0–100），输出参考答案、错误点、更地道的表达、点评
- **播报**：语音朗读得分与点评
- **记录**：练习历史写入 `records/practice_日期.jsonl`，界面内可查看当天记录
- **两种入口**：`gui.py` 图形界面（推荐）、`main.py` 命令行

## 技术栈

| 环节 | 方案 |
| --- | --- |
| 界面 | PySide6 |
| OCR | 百度智能云文字识别（`general_basic`，可换 `accurate_basic`） |
| 语音识别 | Vosk 离线小模型（中文 `cn-0.22` / 英文 `en-us-0.15`） |
| 批改打分 | 任意 OpenAI 兼容大模型（默认 DeepSeek `deepseek-chat`） |
| 语音播报 | pyttsx3（Windows SAPI） |
| 图像采集 | OpenCV + Pillow |

语音识别完全离线；OCR 与批改需要联网。

## 目录结构

```
cet4-coach/
├─ gui.py              # 图形界面入口（推荐）
├─ main.py             # 命令行入口
├─ config.py           # 全部配置项（密钥从 .env / 环境变量读取）
├─ ocr_engine.py       # 百度 OCR：token 缓存与失效重试
├─ capture.py          # 摄像头 / 截图 / 本地图片
├─ speech.py           # 录音识别（中/英模型）与异步播报
├─ grader.py           # 大模型评分，无 Key 时降级本地检查
├─ download_models.py  # 下载 Vosk 语音模型
├─ requirements.txt
└─ .env.example        # 密钥模板
```

运行后自动生成：`models/`（语音模型）、`captures/`（拍的图）、`records/`（练习记录）、`logs/`（日志），均已在 `.gitignore` 中排除。

## 文档

- [规格说明书](docs/01-spec.md)：背景、目标、功能需求与验收标准
- [技术设计文档](docs/02-design.md)：架构、模块接口、数据设计、异常降级
- [任务清单](docs/03-tasks.md)：里程碑、任务状态、风险与交付核对

## 快速开始

```bash
# 1. 安装依赖（建议 Python 3.10+）
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt

# 2. 下载语音模型（中英各约 40MB）
python download_models.py

# 3. 配置密钥
copy .env.example .env      # 然后填入 Key
# 或使用环境变量：BAIDU_OCR_API_KEY / BAIDU_OCR_SECRET_KEY / LLM_API_KEY

# 4. 启动图形界面
python gui.py
```

### 密钥申请

- **百度 OCR**：登录 [百度智能云](https://cloud.baidu.com) → 文字识别 OCR → 领取免费额度 → 控制台「创建应用」→ 复制 **API Key** 与 **Secret Key**
- **DeepSeek**：[platform.deepseek.com](https://platform.deepseek.com) → API Keys → 创建

没有配置大模型 Key 时，批改会自动降级为本地粗略检查，练习流程仍可跑通。

## 命令行用法

```bash
python main.py                        # 交互菜单
python main.py --source camera        # 直接拍照
python main.py --source screen        # 3 秒后截全屏
python main.py --source file --file a.jpg
python main.py --source text --text "The library is a good place to study." --mode translate
python main.py --auto --source camera --mode sentence   # 免键盘：拍照后直接录音，批改一次后退出
python main.py --no-tts               # 关闭语音播报
```

## 开发与测试

```bash
pip install pytest ruff
ruff check .        # 静态检查（E9/F 规则）
pytest -q           # 单元测试，仅覆盖纯逻辑，不需要网络与密钥
```

CI 在每次 push / PR 自动执行上述两步，配置见 [.github/workflows/ci.yml](.github/workflows/ci.yml)。测试只导入 `grader`/`config`，不安装 Qt、Vosk 等重型依赖。

## 打包成 exe（可选）

```bash
pip install pyinstaller
pyinstaller --noconfirm --windowed --name CET4Coach ^
  --add-data "models;models" --collect-all vosk --collect-all sounddevice gui.py
```

产物在 `dist/CET4Coach/`，需整个文件夹一起分发。是只读资源（模型）打进包内，练习记录写在 exe 同目录。

> Windows Smart App Control 可能拦截未签名 exe，此时可直接用 `python gui.py` 启动。

## 已知限制

- OCR 与批改依赖网络，离线时只能练习但不评分
- 语音识别对安静环境更友好，嘈杂环境可调大 `config.SILENCE_STOP_SECONDS`

## License

MIT
