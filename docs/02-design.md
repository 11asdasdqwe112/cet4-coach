# 技术设计文档

| 项 | 内容 |
| --- | --- |
| 项目 | cet4-coach |
| 版本 | v1.0 |
| 对应提交 | `1b3ade5` |
| 目标平台 | Windows 10/11 + Chrome/Edge，Python 3.10+ |

---

## 1. 设计目标

1. **闭环最短**：取题到出分不超过 5 次点击，全程无需键盘输入。
2. **弱依赖**：OCR、大模型、TTS、麦克风任一不可用都不应中断练习。
3. **可替换**：语音、OCR、批改三者互不感知，便于替换供应商。
4. **密钥零泄漏**：配置只从环境变量/`.env` 读取，仓库中不存在真实密钥。

---

## 2. 总体架构

```mermaid
flowchart LR
    subgraph UI["表现层（浏览器）"]
        PAGE["templates/index.html + static/app.js<br/>原生 JS，无构建"]
    end

    subgraph APP["应用层"]
        WEB["webapp.py<br/>Flask 路由 / 统一 JSON 响应"]
        FLOW["练习流程编排<br/>取题 → 识别 → 录音 → 批改 → 展示 → 存档"]
    end

    subgraph SVC["能力层（服务端）"]
        OCR["ocr_engine.py<br/>百度 OCR"]
        ASR["asr.py<br/>百度短语音识别"]
        GRD["grader.py<br/>大模型评分 + 本地降级"]
        STO["storage.py<br/>练习记录 JSONL"]
    end

    subgraph CLIENT["采集/输出（浏览器原生能力）"]
        CAM["getUserMedia / getDisplayMedia"]
        REC["WebAudio 采集 + 重采样 + WAV 封装"]
        TTS["speechSynthesis 播报"]
    end

    subgraph INFRA["基础设施"]
        CFG["config.py<br/>配置与 .env 加载"]
        FS["本地文件<br/>captures / records / logs"]
    end

    PAGE --> CAM
    PAGE --> REC
    PAGE --> TTS
    PAGE -->|fetch JSON| WEB
    WEB --> FLOW
    FLOW --> OCR
    FLOW --> ASR
    FLOW --> GRD
    FLOW --> STO
    SVC --> CFG
    STO --> FS
```

**分层原则**：前端只做采集与渲染，不持有任何密钥；服务端模块无 UI 依赖，可被测试与脚本独立调用；所有路径与开关统一由 `config.py` 提供。

### 2.1 模块清单

| 模块 | 职责 | 对外主要接口 |
| --- | --- | --- |
| `config.py` | 路径、密钥、Web 端口、OCR/ASR/大模型参数、模式枚举；加载 `.env` | 模块级常量 |
| `webapp.py` | Flask 应用、页面渲染、五个 JSON 接口、异常统一转中文提示 | `create_app()`、`app` |
| `storage.py` | 练习记录追加写与按日期读取 | `save_record()`、`load_records()` |
| `ocr_engine.py` | 百度 OCR：token 获取/缓存/失效重试、按行识别 | `BaiduOCR.recognize(bytes) -> list[str]` |
| `asr.py` | 百度短语音识别：token 缓存、WAV 转写、鉴权失败重试 | `BaiduASR.transcribe(wav_bytes, lang)` |
| `grader.py` | 构造提示词，调用 OpenAI 兼容接口，解析 JSON；本地降级 | `grade(mode, source, answer) -> (dict, engine)` |
| `templates/index.html` | 页面结构：题目 / 开口练习 / 批改结果 / 今日记录 | — |
| `static/app.js` | 摄像头、截屏、录音重采样、接口调用、渲染与播报 | — |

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

- `CAPTURE_DIR / RECORD_DIR / LOG_DIR = BASE_DIR / ...`（可写，随项目目录拷贝）
- 服务只监听 `WEB_HOST = 127.0.0.1`、`WEB_PORT = 8765`，不对外暴露

**密钥优先级**：进程环境变量 > `.env` 文件 > 代码默认（空串）。`.env` 解析使用 `os.environ.setdefault`，因此系统变量不会被文件覆盖。

**关键参数**

| 参数 | 值 | 说明 |
| --- | --- | --- |
| `WEB_HOST / WEB_PORT` | 127.0.0.1 : 8765 | 本地服务地址，浏览器自动打开 |
| `ASR_DEV_PID` | cn=1537 / en=1737 | 中文普通话 / 英语模型 |
| `ASR_TIMEOUT` | 30 | 语音识别请求超时（秒） |
| `LLM_TEMPERATURE` | 0.3 | 评分任务降低随机性 |
| `OCR_LANGUAGE_TYPE` | CHN_ENG | 中英混合；纯英文可改 ENG |

> 录音采样率、静音阈值等前端常量放在 `static/app.js` 顶部（`SAMPLE_RATE=16000`、`SILENCE_MS=1200`、
> `MAX_RECORD_MS=20000`、`MIN_SPEECH_MS=500`、`VOICE_THRESHOLD=0.02`）。

### 3.2 采集（浏览器端）

- 摄像头：`getUserMedia({video})` 绑定到 `<video>` 预览，拍照时 `canvas.drawImage` 取帧，`toBlob('image/jpeg', 0.92)`；
- 截屏：`getDisplayMedia({video})`，取首帧后立即 `track.stop()`，部分浏览器不支持时提示改用上传图片；
- 图片上传：`<input type="file" accept="image/*">`；
- 三种来源都产出一个 JPEG `Blob`，以 `FormData` 字段 `image` 提交到 `/api/ocr`，因此 OCR 层不关心图片来源。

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

### 3.4 语音模块 `asr.py` + 前端录音

**录音（浏览器端，`static/app.js`）**

```text
getUserMedia({audio: {channelCount:1, echoCancellation:true, noiseSuppression:true}})
  → AudioContext.createScriptProcessor(4096, 1, 1) 逐块取 Float32
  → 线性插值重采样到 16000Hz，累积到 frames
  → VAD：峰值 > 0.02 视为有语音；有语音后静音 ≥ 1.2s 收尾；总时长 ≥ 20s 强制收尾
  → 拼接 Float32 → Int16 PCM → 加 44 字节 WAV 头（RIFF/WAVE/fmt/data，16k/单声道/16bit）
  → base64 → POST /api/asr {"wav": "...", "lang": "cn|en"}
```

- 收尾时长不足 0.5 秒时提示「说话时间太短」，不发请求；
- 录音期间只显示音量条，识别文本在停止后一次性写入「你的回答」。

**转写（服务端 `asr.py`）**

```
POST https://openapi.baidu.com/oauth/2.0/token
  ?grant_type=client_credentials&client_id=<API Key>&client_secret=<Secret Key>
→ access_token，本地缓存 logs/baidu_asr_token.json {"token": "...", "expire_at": <unix ts>}
缓存过期时间 = now + expires_in - 86400   # 提前一天

POST https://vop.baidu.com/server_api   (Content-Type: application/json)
{format:"wav", rate:16000, channel:1, cuid:"cet4-coach", token, dev_pid: 1537|1737, speech:<base64>}
→ err_no == 0 ? "".join(result) : 抛 ASRError(中文说明 + 开通提示)
```

| 情况 | 处理 |
| --- | --- |
| `err_no == 0` | 拼接 `result` 返回 |
| `err_no ∈ {3301, 3302}` | 清 token 缓存后重试一次，仍失败则抛 `ASRError` |
| 其它 `err_no` | 抛 `ASRError`，提示去控制台开通语音识别并确认与 OCR 同账号 |
| 网络异常 / 非 JSON / 未配密钥 | 抛 `ASRError`，由 `webapp.py` 转成 `{"ok": false, "error": ...}` |

**播报**：改用浏览器 `speechSynthesis`，`lang="zh-CN"` 并优先挑选中文发音人，不需要服务端 TTS。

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

### 3.6 界面模块 `webapp.py` + 前端

**请求模型**（Flask `threaded=True`，每个接口同步执行后返回 JSON）

| 接口 | 触发 | 失败表现 |
| --- | --- | --- |
| `POST /api/ocr` | 拍照 / 截屏 / 上传图片 | `{"ok": false, "error": 中文说明}`，状态栏红字 |
| `POST /api/asr` | 点「停止回答」或 VAD 自动收尾 | 同上 |
| `POST /api/grade` | 语音转写成功后自动提交 | 同上 |
| `GET /api/history` | 页面加载、批改成功后 | 同上 |
| `GET /api/status` | 页面加载 | 仅用于顶部「已配置/未配置」提示 |

**界面结构**

```
┌───────────────────────────────┬──────────────────────────────┬──────────────────────────────┐
│ 摄像头预览                    │ [● 开始回答] 语音识别：百度·英语 │ 分数（大字：绿/橙/红）        │
│ [摄像头][拍照][上传][截屏]     │ 音量条                        │ 参考答案 / 错误点             │
│ OCR 文本（可编辑）            │ 你的回答（只读）              │ 更地道表达 / 老师点评         │
│ 目标词 + 词语快捷按钮         │                              │ [朗读点评][再练一次]          │
├───────────────────────────────┴──────────────────────────────┴──────────────────────────────┤
│ 今日记录表格：时间 / 模式 / 分数 / 题干摘要                                                 │
└────────────────────────────────────────────────────────────────────────────────────────────┘
```

模式与语言强绑定：`sentence → en`、`translate → cn`，切换模式即切换 `dev_pid` 与提示文案，避免「说英文被中文识别」的错配。
所有请求走 `fetch`，处理期间按钮 `disabled` 防重复点击，错误统一显示在状态栏（不弹 alert）。

### 3.7 接口约定 `webapp.py`

| 路由 | 方法 | 入参 | 出参 |
| --- | --- | --- | --- |
| `/` | GET | — | 渲染 `templates/index.html` |
| `/api/ocr` | POST | multipart，字段 `image` | `{"ok": true, "lines": [...]}` |
| `/api/asr` | POST | JSON `{"wav": base64, "lang": "cn|en"}` | `{"ok": true, "text": "..."}` |
| `/api/grade` | POST | JSON `{"mode","source","answer","word"?}` | `{"ok": true, "result": {...}, "engine": "llm|local"}` |
| `/api/history` | GET | — | `{"ok": true, "items": [...]}`（当天，时间倒序） |
| `/api/status` | GET | — | `{"ok": true, "llm": bool, "ocr": bool}` |

任何异常都由路由内的 `try/except` 或 `errorhandler` 转成 HTTP 200 + `{"ok": false, "error": 中文说明}`，不向前端泄漏堆栈。

---

## 4. 关键流程

### 4.1 主流程时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant P as app.js（浏览器）
    participant W as webapp.py（Flask）
    participant OCR as ocr_engine.py
    participant ASR as asr.py
    participant GRD as grader.py

    U->>P: 拍照 / 截屏 / 选图
    P->>W: POST /api/ocr（FormData: image）
    W->>OCR: recognize(bytes)
    OCR-->>W: 文本行
    W-->>P: {"ok": true, "lines": [...]}（可编辑）
    U->>P: 点“开始回答”
    P->>P: WebAudio 采集 + VAD（静音 1.2s 收尾）
    P->>W: POST /api/asr {"wav": base64, "lang": ...}
    W->>ASR: transcribe(wav, lang)
    ASR-->>W: 文本
    W-->>P: {"ok": true, "text": "..."}
    P->>W: POST /api/grade {mode, source, answer}
    W->>GRD: grade(mode, source, answer)
    GRD-->>W: {score, corrected, errors, better, comment}, engine
    W->>W: storage.save_record(...)
    W-->>P: {"ok": true, "result": {...}, "engine": ...}
    P->>P: speechSynthesis 播报点评 + 刷新今日记录
```

### 4.2 降级与恢复路径

| 失败点 | 观测 | 恢复动作 |
| --- | --- | --- |
| 未配 OCR 密钥 | `OCRError` | 提示配置方式；可手动输入题干继续练习 |
| OCR 网络失败 | `OCRError` | 提示重试；可换一张更清晰的图片再来 |
| OCR token 过期 | `error_code 110/111` | 自动刷新并重试一次 |
| 未配大模型 Key | `GradeError` | 本地规则评分，标注引擎为 `local` |
| 大模型超时/报文异常 | `GradeError` | 同上降级，不影响练习闭环 |
| 麦克风被拒绝/被占用 | 浏览器 `getUserMedia` 报错 | 状态栏提示检查权限或设备，不中断页面 |
| 未开通语音识别 | `ASRError` | 提示去百度智能云控制台开通，并确认与 OCR 同账号 |
| 静音 1.2 秒 / 20 秒上限 | 前端 VAD | 自动收尾提交；不足 0.5 秒提示「说话时间太短」 |
| 语音播报失败 | 浏览器 `speechSynthesis` 不可用 | 状态栏提示，练习流程继续 |

---

## 5. 数据设计

### 5.1 练习记录（JSONL，追加写）

文件：`records/practice_YYYYMMDD.jsonl`，每行一个 JSON 对象。

```json
{
  "time": "11:02:33",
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
| `time` | string | `%H:%M:%S`，日期体现在文件名上 |
| `mode` | `translate` \| `sentence` | 练习模式 |
| `source` | string | 题干（英文原文或目标词） |
| `answer` | string | 语音识别后的用户回答 |
| `engine` | `llm` \| `local` | 评分来源，可用于统计降级率 |
| `result` | object | 与 `grader` 输出一致 |

选择 JSONL 的原因：追加写无并发冲突、单行损坏只影响一行、便于后续批量统计。

### 5.2 Token 缓存

`logs/baidu_token.json`（OCR）与 `logs/baidu_asr_token.json`（语音识别）：`{"token": "...", "expire_at": 1790000000}`。
写失败不影响主流程（捕获 `OSError`）；语音识别鉴权失败（`3301/3302`）时会删除缓存后重试一次。

### 5.3 目录布局（运行期）

```
cet4-coach/
├─ templates/               # 页面模板
├─ static/                  # style.css / app.js
├─ captures/                # 预留：截图/拍照留存
├─ records/practice_*.jsonl # 练习记录
└─ logs/                    # baidu_token.json / baidu_asr_token.json
```

---

## 6. 并发与资源

| 资源 | 策略 |
| --- | --- |
| 页面渲染 | 原生 JS，网络请求期间只禁用按钮，不阻塞交互 |
| 网络调用 | 每个 `fetch` 独立进行，Flask 以 `threaded=True` 处理并发请求 |
| 录音 | 每次「开始回答」新建 `AudioContext` 与 `ScriptProcessor`，结束即断开并释放麦克风 |
| 摄像头 | 同一 `MediaStream` 供预览与拍照复用，关闭时 `track.stop()` |
| 语音播报 | 浏览器 `speechSynthesis`，异步播放，`cancel()` 可打断上一段 |
| 退出 | 关闭页面时 `beforeunload` 停止摄像头轨道；关闭启动服务的终端窗口即停服务 |

---

## 7. 安全与隐私

| 面 | 措施 |
| --- | --- |
| 密钥存储 | 仅环境变量 / `.env`；`.env` 已被 `.gitignore` 忽略 |
| 仓库卫生 | 忽略 `captures/`、`records/`、`logs/`、`__pycache__`、`dist/` |
| 数据传输 | 图片仅发往百度 OCR；WAV 仅发往百度语音识别；题干与回答文本仅发往所选大模型 |
| 本地留存 | 图片、语音不落原始录音，仅保留识别文本；记录为纯文本 |
| 日志 | 不打印密钥；异常信息截断后输出 |
| 第三方 | 提示用户自行申请、额度与计费由服务方决定 |

---

## 8. 部署与分发

```bash
pip install -r requirements.txt      # 只需 flask + requests
python webapp.py                     # 或双击 一键启动.bat
```

- 服务固定监听 `127.0.0.1:8765`，启动后自动用默认浏览器打开页面，不做公网部署；
- 以源码目录分发即可，可写数据（`records/`、`logs/`）落在项目目录，便于整体拷贝；
- 运行环境依赖：Python 3.10+、`flask`、`requests`，以及 Chrome/Edge 浏览器。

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
2. **静音阈值固定**：嘈杂环境下 1.2 秒静音收尾可能偏早，需手动点「停止回答」。
3. **测试覆盖有限**：`grader` 纯函数（10 例）与 `webapp` 接口（12 例，OCR/ASR/批改全部 mock）由 CI 执行；前端录音链路（重采样、WAV 封装、VAD）尚无自动化测试。
4. **单用户**：记录按日期平铺，无账号与多设备同步。
5. **浏览器依赖**：麦克风/摄像头/屏幕共享受浏览器权限与安全上下文限制，仅支持 Chrome/Edge。
6. **在线依赖**：OCR、语音识别与批改都需要网络，离线时只能练习不能出分。
