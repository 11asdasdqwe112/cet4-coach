# 技术设计文档

| 项 | 内容 |
| --- | --- |
| 项目 | cet4-coach |
| 版本 | v1.0 |
| 对应提交 | `1b3ade5` |
| 目标平台 | Windows 10/11，Python 3.10+ |

---

## 1. 设计目标

1. **闭环最短**：取题到出分不超过 5 次交互，免键盘模式 0 次键盘操作。
2. **弱依赖**：OCR、大模型、TTS、麦克风任一不可用都不应中断练习。
3. **可替换**：语音、OCR、批改三者互不感知，便于替换供应商。
4. **密钥零泄漏**：配置只从环境变量/`.env` 读取，仓库中不存在真实密钥。

---

## 2. 总体架构

```mermaid
flowchart LR
    subgraph UI["表现层"]
        GUI["gui.py<br/>PySide6 窗口"]
        CLI["main.py<br/>命令行"]
    end

    subgraph APP["应用层"]
        FLOW["练习流程编排<br/>取题 → 识别 → 录音 → 批改 → 展示 → 存档"]
    end

    subgraph SVC["能力层"]
        CAP["capture.py<br/>摄像头/截图/图片"]
        OCR["ocr_engine.py<br/>百度 OCR"]
        ASR["speech.py / SpeechRecognizer<br/>Vosk 离线识别"]
        GRD["grader.py<br/>大模型评分 + 本地降级"]
        TTS["speech.py / AsyncSpeaker<br/>语音播报"]
    end

    subgraph INFRA["基础设施"]
        CFG["config.py<br/>配置与 .env 加载"]
        FS["本地文件<br/>captures / records / logs / models"]
    end

    GUI --> FLOW
    CLI --> FLOW
    FLOW --> CAP
    FLOW --> OCR
    FLOW --> ASR
    FLOW --> GRD
    FLOW --> TTS
    SVC --> CFG
    FLOW --> FS
```

**分层原则**：表现层只做交互与状态渲染；能力层模块无 UI 依赖，可被命令行独立调用；所有路径与开关统一由 `config.py` 提供。

### 2.1 模块清单

| 模块 | 职责 | 对外主要接口 |
| --- | --- | --- |
| `config.py` | 路径、密钥、模型、音频参数、模式枚举；加载 `.env` | 模块级常量 |
| `capture.py` | 三种取图来源，图片编解码与落盘 | `capture_from_camera()`、`capture_screen()`、`load_image()`、`save_capture()`、`encode_jpeg()` |
| `ocr_engine.py` | 百度 OCR：token 获取/缓存/失效重试、按行识别 | `BaiduOCR.recognize(bytes) -> list[str]` |
| `speech.py` | Vosk 录音识别（中/英），静音断句；TTS 播报 | `SpeechRecognizer.listen()`、`Speaker.speak()`、`AsyncSpeaker.speak()` |
| `grader.py` | 构造提示词，调用 OpenAI 兼容接口，解析 JSON；本地降级 | `grade(mode, source, answer) -> (dict, engine)` |
| `gui.py` | 图形界面、线程调度、记录展示 | `main()`，内部 `OcrWorker`/`AsrWorker`/`GradeWorker`/`CoachWindow` |
| `main.py` | 命令行流程、参数解析、记录落盘、日志 | `main()`、`save_record()`、`parse_args()` |
| `download_models.py` | 下载并解压 Vosk 模型到 `models/` | 命令行 `--lang cn|en|all` |

---

## 3. 模块设计

### 3.1 配置模块 `config.py`

**路径策略（源码态 vs 打包态）**

```python
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).parent          # 可写数据：exe 同目录
    RESOURCE_DIR = Path(sys._MEIPASS)               # 只读资源：解包目录
else:
    BASE_DIR = RESOURCE_DIR = Path(__file__).parent
```

- `MODEL_DIR = RESOURCE_DIR / "models"`（只读，随包分发）
- `CAPTURE_DIR / RECORD_DIR / LOG_DIR = BASE_DIR / ...`（可写，随程序目录拷贝）

**密钥优先级**：进程环境变量 > `.env` 文件 > 代码默认（空串）。`.env` 解析使用 `os.environ.setdefault`，因此系统变量不会被文件覆盖。

**关键参数**

| 参数 | 值 | 说明 |
| --- | --- | --- |
| `AUDIO_SAMPLE_RATE` | 16000 | Vosk 小模型要求 |
| `AUDIO_BLOCK_SIZE` | 4000 | 0.25 秒/块，兼顾响应与开销 |
| `SILENCE_STOP_SECONDS` | 1.8 | 自动收尾阈值 |
| `MIN_ANSWER_SECONDS` | 1.0 | 防误判：太短的静音不收尾 |
| `MAX_ANSWER_SECONDS` | 30 | 强制上限 |
| `FRAME_WIDTH/HEIGHT` | 1280×720 | 提高 OCR 输入清晰度 |
| `LLM_TEMPERATURE` | 0.3 | 评分任务降低随机性 |
| `OCR_LANGUAGE_TYPE` | CHN_ENG | 中英混合；纯英文可改 ENG |

### 3.2 取图模块 `capture.py`

- 摄像头走 OpenCV `VideoCapture`，逐帧预览，拍照后 `save_capture()` 落盘并同时返回 `numpy.ndarray`；
- 截图使用 `PIL.ImageGrab` 全屏抓取，前置倒计时让用户切窗口；
- 统一出口为 `encode_jpeg(image) -> bytes`，因此 OCR 层不关心图片来源；
- 中文路径问题：落盘使用 `cv2.imencode + tofile`，避免 `imwrite` 在非 ASCII 路径下失败。

### 3.3 OCR 模块 `ocr_engine.py`

**鉴权**

```
POST https://aip.baidubce.com/oauth/2.0/token
  ?grant_type=client_credentials&client_id=<API Key>&client_secret=<Secret Key>
→ access_token, expires_in(默认 2592000s)
本地缓存：logs/baidu_token.json  {"token": "...", "expire_at": <unix ts>}
缓存过期时间 = now + expires_in - 86400   # 提前一天，规避边界
```

**识别**

```
POST <OCR_API_URL>?access_token=<token>
  image=<base64>&language_type=CHN_ENG
→ words_result[].words  → 按行返回，过滤空行
```

**错误处理**

| 情况 | 处理 |
| --- | --- |
| 缓存命中且未过期 | 直接使用，不发请求 |
| 返回 `error_code ∈ {110, 111}`（token 失效） | 清空 token，`recognize()` 递归重试一次 |
| 其他 `error_code` | 抛 `OCRError(错误码 + 消息)` |
| 网络异常 / 非 JSON | 抛 `OCRError(面向用户的提示)` |
| 未配置密钥 | 抛 `OCRError`，提示配置方式或改用文本模式 |

> 说明：标准版 `general_basic` 不支持 `detect_direction`/`auto_detect` 之类参数，请求体只保留 `image` 与 `language_type`。

### 3.4 语音模块 `speech.py`

**识别（一问一答式）**

```python
with sd.RawInputStream(samplerate=16000, blocksize=4000, dtype="int16", channels=1):
    while True:
        块 → KaldiRecognizer.AcceptWaveform()
        有结果 → finals.append(text)；on_partial(合并文本)
        无结果 → on_partial(部分结果)；on_level(音量)
        退出条件：
          1) 外部 should_stop()               # GUI「停止」按钮
          2) now - started >= 30s             # 超时
          3) heard_anything and now-started>=1s and now-last_activity>=1.8s  # 静音收尾
```

- 模型全局缓存 `SpeechRecognizer._models: dict[lang, Model]`，同一语言只加载一次（首次加载约 1–2 秒）；
- 中文模型输出会在字间插空格，`_join()` 对 `cn` 去掉空格；
- 识别结果 = 已确认片段拼接；无确认片段时回退到最后一个部分结果；均为空则返回空串。

**播报**

| 类 | 用途 | 线程模型 |
| --- | --- | --- |
| `Speaker` | 同步播报，供命令行使用 | 调用方线程 |
| `AsyncSpeaker` | GUI 使用，队列 + 专用守护线程 | 引擎只在该线程创建与销毁 |

> pyttsx3 底层为 SAPI/COM，跨线程复用引擎会在退出时崩溃，因此 GUI 统一使用 `AsyncSpeaker`；语言由文本是否含 CJK 自动判定，并从系统发音人中挑选中文/英文 voice。

### 3.5 批改模块 `grader.py`

**调用约定（OpenAI 兼容）**

```
POST {LLM_BASE_URL}/chat/completions
Authorization: Bearer <LLM_API_KEY>
{model, temperature: 0.3, messages:[system, user]}
```

系统提示词固定角色为 CET-4 辅导老师，**只输出 JSON**；字段契约：

```json
{
  "score": 0,
  "corrected": "参考答案",
  "errors": ["错误点1", "错误点2"],
  "better": "更地道的表达",
  "comment": "一句中文点评"
}
```

**解析鲁棒性**（`parse_result`）

1. 去除 ``` 代码块围栏；
2. 取首个 `{` 到末个 `}` 的子串；
3. `json.loads` 失败即抛 `GradeError`；
4. `score` 强制转为整数并裁剪到 `[0, 100]`；
5. `errors` 为字符串时包装为单元素列表，所有元素转字符串。

**降级链**

```
grade()
 ├─ grade_with_llm()  成功 → (result, "llm")
 └─ 任何 GradeError → grade_locally() → (result, "local")
```

本地规则（`grade_locally`）：基线 60 分；造句模式检查目标词是否出现、词数是否 ≥ 5、首字母大写、句末标点，逐项加减分；英译汉模式检查回答长度是否过短。`comment` 明确标注「本地粗略检查」。

### 3.6 界面模块 `gui.py`

**线程模型**（Qt 主线程只做渲染）

| Worker | 触发 | 完成信号 |
| --- | --- | --- |
| `OcrWorker(QThread)` | 取图完成 | `done(list[str])` / `failed(str)` |
| `AsrWorker(QThread)` | 点「开始回答」 | `partial(str)` / `level(int)` / `done(str)` / `failed(str)` |
| `GradeWorker(QThread)` | 识别到文本 | `done(dict, str)` / `failed(str)` |
| `AsyncSpeaker` | 批改完成 | 无（内部队列） |

**界面结构**

```
┌───────────────────────────────┬──────────────────────────────┐
│ 图像预览 / 缩略图              │ OCR 文本（可编辑）            │
│ [摄像头][拍照][截图][选图片]   │ 模式：[说英文·造句][说中文·英译汉] │
├───────────────────────────────┴──────────────────────────────┤
│ [● 开始回答（说英文）]  状态提示  音量条                      │
│ 你的回答：____________________________________________       │
├──────────────────────────────────────────────────────────────┤
│ 分数（大字） / 参考答案 / 错误点 / 更地道表达 / 老师点评       │
├──────────────────────────────────────────────────────────────┤
│ 今日记录列表                                                 │
└──────────────────────────────────────────────────────────────┘
```

模式与语言强绑定：`sentence → en`、`translate → cn`，切换模式即切换 `SpeechRecognizer` 语言，避免「说英文被中文模型识别」的错配。

### 3.7 命令行模块 `main.py`

| 参数 | 取值 | 作用 |
| --- | --- | --- |
| `--source` | `menu`(默认) / `camera` / `screen` / `file` / `text` | 取题方式 |
| `--mode` | `translate` / `sentence` | 练习模式，缺省进入菜单选择 |
| `--file` | 路径 | `--source file` 使用 |
| `--text` | 字符串 | `--source text` 使用（跳过 OCR） |
| `--no-tts` | 开关 | 关闭播报 |
| `--auto` | 开关 | 免键盘：取图后直接录音，批改一次后退出 |

命令行与 GUI 共用同一套能力层，因此两端的批改、降级、记录逻辑完全一致。

---

## 4. 关键流程

### 4.1 主流程时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant UI as gui.py
    participant CAP as capture.py
    participant OCR as ocr_engine.py
    participant ASR as speech.py
    participant GRD as grader.py
    participant TTS as AsyncSpeaker

    U->>UI: 拍照 / 截图 / 选图
    UI->>CAP: 取图并落盘
    CAP-->>UI: 图像字节
    UI->>OCR: OcrWorker.recognize(bytes)
    OCR-->>UI: 文本行（可编辑）
    U->>UI: 点“开始回答”
    UI->>ASR: AsrWorker.listen(lang)
    ASR-->>UI: 实时部分结果 + 音量
    ASR-->>UI: 静音 1.8s 后返回完整文本
    UI->>GRD: GradeWorker.grade(mode, source, answer)
    GRD-->>UI: {score, corrected, errors, better, comment}, engine
    UI->>TTS: speak(点评)
    UI-->>U: 渲染结果 + 追加今日记录
```

### 4.2 降级与恢复路径

| 失败点 | 观测 | 恢复动作 |
| --- | --- | --- |
| 未配 OCR 密钥 | `OCRError` | 提示配置方式；可改用文本/手动输入 |
| OCR 网络失败 | `OCRError` | 提示重试；已拍图片保留，可稍后用本地图片重来 |
| token 过期 | `error_code 110/111` | 自动刷新并重试一次 |
| 未配大模型 Key | `GradeError` | 本地规则评分，标注引擎为 `local` |
| 大模型超时/报文异常 | `GradeError` | 同上降级，不影响练习闭环 |
| 麦克风被占用 | `SpeechError` | 提示检查设备，不退出程序 |
| 缺少语音模型 | `SpeechError` | 提示执行 `download_models.py --lang <lang>` |
| TTS 初始化失败 | 异常被捕获 | 静默跳过播报，日志留痕 |

---

## 5. 数据设计

### 5.1 练习记录（JSONL，追加写）

文件：`records/practice_YYYYMMDD.jsonl`，每行一个 JSON 对象。

```json
{
  "time": "2026-12-31T11:02:33",
  "mode": "sentence",
  "source": "abandon",
  "answer": "I abandon to play games because exam.",
  "engine": "llm",
  "result": {
    "score": 55,
    "corrected": "I abandoned playing games because of the exam.",
    "errors": ["时态错误……", "搭配错误……", "介词缺失……"],
    "better": "I gave up playing games because of the exam.",
    "comment": "……"
  }
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `time` | string | ISO 8601，秒级 |
| `mode` | `translate` \| `sentence` | 练习模式 |
| `source` | string | 题干（英文原文或目标词） |
| `answer` | string | 语音识别后的用户回答 |
| `engine` | `llm` \| `local` | 评分来源，可用于统计降级率 |
| `result` | object | 与 `grader` 输出一致 |

选择 JSONL 的原因：追加写无并发冲突、单行损坏只影响一行、便于后续批量统计。

### 5.2 Token 缓存

`logs/baidu_token.json`：`{"token": "...", "expire_at": 1790000000}`。写失败不影响主流程（捕获 `OSError`）。

### 5.3 目录布局（运行期）

```
cet4-coach/
├─ models/                  # 只读，下载得到，不入库
│  ├─ vosk-model-small-cn-0.22/
│  └─ vosk-model-small-en-us-0.15/
├─ captures/                # 拍的图 / 截图 / 选入的图
├─ records/practice_*.jsonl # 练习记录
└─ logs/                    # 运行日志 + baidu_token.json
```

打包后路径变为 `<exe目录>/models|captures|records|logs`，其中 `models` 来自 `_MEIPASS`。

---

## 6. 并发与资源

| 资源 | 策略 |
| --- | --- |
| Qt UI 线程 | 只负责渲染与信号槽，绝不阻塞等待网络/音频 |
| 网络调用 | 全部在 `QThread` 中执行，完成后通过信号回主线程 |
| 语音模型 | 类级字典缓存，每语言仅一份；首次加载 1–2 秒 |
| 麦克风 | `listen()` 内以 `with RawInputStream` 独占，结束即释放 |
| 摄像头 | 预览与拍照共用同一 `VideoCapture`，用完 `release()` |
| TTS 引擎 | 固定在 `AsyncSpeaker` 线程内创建，避免 COM 跨线程 |
| 退出 | 关闭窗口时停止录音线程与播报线程，释放设备 |

---

## 7. 安全与隐私

| 面 | 措施 |
| --- | --- |
| 密钥存储 | 仅环境变量 / `.env`；`.env` 已被 `.gitignore` 忽略 |
| 仓库卫生 | 忽略 `models/`、`captures/`、`records/`、`logs/`、`__pycache__`、`dist/` |
| 数据传输 | 图片仅发往百度 OCR；题干与回答文本仅发往所选大模型 |
| 本地留存 | 图片、语音不落原始录音，仅保留识别文本；记录为纯文本 |
| 日志 | 不打印密钥；异常信息截断后输出 |
| 第三方 | 提示用户自行申请、额度与计费由服务方决定 |

---

## 8. 打包与部署

```powershell
pyinstaller --noconfirm --windowed --name CET4Coach `
  --add-data "models;models" `
  --collect-all vosk --collect-all sounddevice gui.py
```

- 产物为**文件夹形态**（含 Qt 运行时与模型），整体拷贝分发；
- 只读资源经 `_MEIPASS` 读取，可写数据落在 exe 同级目录；
- 未签名 exe 可能被 Windows Smart App Control 拦截，替代方案：`python gui.py` 或提供 `.bat` 启动脚本。

**运行环境依赖**：`PySide6`、`opencv-python`、`numpy`、`Pillow`、`requests`、`vosk`、`sounddevice`、`pyttsx3`。

---

## 9. 可扩展点

| 方向 | 改动面 | 说明 |
| --- | --- | --- |
| 换 OCR 供应商 | 仅 `ocr_engine.py` | 保持 `recognize(bytes) -> list[str]` 契约即可 |
| 换大模型 | `config.py` 的 `LLM_BASE_URL`/`LLM_MODEL` | 任意 OpenAI 兼容服务，无需改代码 |
| 增加练习模式 | `config.MODES` + `grader.USER_TEMPLATE` + UI 单选 | 如「听写」「复述」 |
| 导出错题 | 读 `records/*.jsonl` 另写脚本 | 可生成 Anki/CSV |
| 发音评分 | 新增音频特征模块 | 需额外模型，本期未做 |

---

## 10. 已知限制与技术债

1. **录音无回放**：只保留识别文本，无法复听原声核对识别错误。
2. **静音阈值固定**：嘈杂环境下 1.8 秒静音收尾可能偏早，需手动调大或点停止。
3. **测试覆盖有限**：仅 `grader` 的纯函数有单测（`tests/test_grader.py`，10 例）并由 CI 执行；OCR token 缓存与静音断句尚未覆盖，需先做可测性改造（抽出纯函数、mock 音频流）。
4. **单用户**：记录按日期平铺，无账号与多设备同步。
5. **平台绑定**：TTS 依赖 Windows SAPI；跨平台需替换播报实现。
6. **exe 未签名**：分发时可能触发系统安全拦截。
