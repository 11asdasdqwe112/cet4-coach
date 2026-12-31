# 英语四级「语音 + 视觉」随身陪练

[![CI](https://github.com/11asdasdqwe112/cet4-coach/actions/workflows/ci.yml/badge.svg)](https://github.com/11asdasdqwe112/cet4-coach/actions/workflows/ci.yml)

遇到不认识的单词或长难句，**拍照 / 截屏 → OCR 提取英文 → 开口说出翻译或造句 → 大模型纠错评分**。
专治备考中的「哑巴英语」，适合碎片化时间练习。

**本地网页版**：双击 `一键启动.bat`（或 `python webapp.py`）→ 浏览器自动打开 <http://127.0.0.1:8765>，
摄像头、录音、播报全部由浏览器完成，服务端只管 OCR、语音转写、批改与记录，依赖只有 `flask` + `requests`。

## 功能

- **取题**：浏览器内摄像头拍照、屏幕共享截屏、本地图片上传，三种来源
- **识题**：百度 OCR 提取英文文本，识别结果可直接在页面里修改
- **开口**：百度在线语音识别，说完静音约 1.2 秒自动结束，无需点停止
  - 「说英文 · 造句」：用指定单词/短语说一句英文
  - 「说中文 · 英译汉」：看着英文说出中文意思
- **批改**：大模型按 CET-4 老师角色给分（0–100），输出参考答案、错误点、更地道的表达、点评
- **播报**：浏览器 `speechSynthesis` 朗读得分与点评，优先中文发音人
- **记录**：练习历史写入 `records/practice_日期.jsonl`，页面底部可查看当天记录
- **单一入口**：`python webapp.py` 启动本地服务 + 网页前端

## 技术栈

| 环节 | 方案 |
| --- | --- |
| 界面 | 原生 HTML/CSS/JS（无构建、无 CDN，全部本地资源），Flask 提供页面与接口 |
| 取图 | 浏览器 `getUserMedia`（摄像头）、`getDisplayMedia`（截屏）、`<input type=file>` |
| 录音 | 浏览器 `getUserMedia` + WebAudio `ScriptProcessor`，线性插值重采样到 16kHz，前端拼 WAV 头 |
| 语音播报 | 浏览器 `speechSynthesis` |
| OCR | 百度智能云文字识别（`general_basic`，可换 `accurate_basic`） |
| 语音识别 | 百度智能云语音识别（短语音，`dev_pid` 1537 中文 / 1737 英文） |
| 批改打分 | 任意 OpenAI 兼容大模型（默认 DeepSeek `deepseek-chat`） |

OCR、语音识别与批改都需要联网；摄像头/麦克风权限由浏览器授予。

## 目录结构

```
cet4-coach/
├─ webapp.py            # Flask 应用与入口（python webapp.py）
├─ asr.py               # 百度在线语音识别：token 缓存 + WAV 转写
├─ storage.py           # 练习记录读写（records/practice_日期.jsonl）
├─ config.py            # 全部配置项（密钥从 .env / 环境变量读取）
├─ ocr_engine.py        # 百度 OCR：token 缓存与失效重试
├─ grader.py            # 大模型评分，无 Key 时降级本地检查
├─ mcp_server.py        # MCP Server（stdio）：把 OCR/转写/批改/记录暴露成 MCP 工具
├─ templates/index.html # 页面结构
├─ static/style.css     # 样式
├─ static/app.js        # 摄像头 / 录音 / 识别 / 批改 / 播报 / 记录
├─ 一键启动.bat          # Windows 双击启动
├─ requirements.txt
└─ .env.example         # 密钥模板
```

运行后自动生成：`captures/`、`records/`（练习记录）、`logs/`（token 缓存与日志），均已在 `.gitignore` 中排除。

## 文档

- [规格说明书](docs/01-spec.md)：背景、目标、功能需求与验收标准
- [技术设计文档](docs/02-design.md)：架构、模块接口、数据设计、异常降级
- [任务清单](docs/03-tasks.md)：里程碑、任务状态、风险与交付核对
- [部署运行说明](docs/04-deploy.md)：环境要求、一键启动、密钥配置、常见问题、局域网访问

## 快速开始

```bash
# 1. 安装依赖（Python 3.10+，只需要 flask 与 requests）
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt

# 2. 配置密钥
copy .env.example .env      # 然后填入 Key
# 或使用环境变量：BAIDU_OCR_API_KEY / BAIDU_OCR_SECRET_KEY / LLM_API_KEY

# 3. 启动（浏览器会自动打开 http://127.0.0.1:8765）
python webapp.py
```

Windows 用户也可以直接**双击 `一键启动.bat`**，效果同上。

### 密钥申请

- **百度 OCR**：登录 [百度智能云](https://cloud.baidu.com) → 文字识别 OCR → 领取免费额度 → 控制台「创建应用」→ 复制 **API Key** 与 **Secret Key**
- **百度语音识别**：同一个百度智能云账号 → 语音技术 → 短语音识别 → 开通服务；接口复用上面那对 Key
- **DeepSeek**：[platform.deepseek.com](https://platform.deepseek.com) → API Keys → 创建

没有配置大模型 Key 时，批改会自动降级为本地粗略检查，练习流程仍可跑通。

## 使用说明

1. 左栏「题目」：打开摄像头拍照，或「上传图片」「截屏识别」；识别出的文字可直接编辑；
   造句模式把目标词填进「目标词」（点 OCR 文本里的词即可快速填入）。
2. 中栏「开口练习」：点「● 开始回答」，说完停顿约 1.2 秒自动结束并识别（最长 20 秒）。
3. 右栏「批改结果」：分数、参考答案、错误点、更地道表达、老师点评，可「朗读点评」或「再练一次」。
4. 页面底部「今日记录」：每次批改完成后自动刷新。

> 首次使用需在浏览器弹窗里允许麦克风 / 摄像头 / 屏幕共享权限；录音只在本地转成 WAV 后上传转写，不留原始音频。

## 作为 MCP Server 使用（stdio）

`mcp_server.py` 把同一套能力封装成 4 个 MCP 工具，走标准 **stdio** 传输（JSON-RPC 2.0，一行一条消息），
只用标准库实现，不新增依赖；任何支持 stdio 的 MCP 客户端（Claude Desktop、Trae 等）都能直接挂载。

```json
{
  "mcpServers": {
    "cet4-coach": {
      "command": "C:\\path\\to\\cet4-coach\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\cet4-coach\\mcp_server.py"]
    }
  }
}
```

| 工具 | 作用 | 参数 |
| --- | --- | --- |
| `ocr_image` | 识别图片里的中英文，返回按行文本 | `path` 图片路径 |
| `transcribe_audio` | 16k 单声道 WAV → 文本 | `path`、`lang`（`cn` / `en`） |
| `grade_answer` | 四级老师角色批改并打分 | `mode`、`source`、`answer` |
| `list_records` | 读取某天练习记录（时间/模式/分数/题干） | `date`、`limit` |

相对路径按项目目录解析；调用失败（未配置密钥、文件不存在、百度接口报错）时返回 `isError: true` 和中文原因，
不会中断服务。手动自测：

```bash
echo {"jsonrpc":"2.0","id":1,"method":"tools/list"} | python mcp_server.py
```

## 开发与测试

```bash
pip install pytest ruff
ruff check .        # 静态检查（E9/F 规则）
pytest -q           # 单元测试，仅覆盖纯逻辑与接口，不需要网络与密钥
```

CI 在每次 push / PR 自动执行上述两步，配置见 [.github/workflows/ci.yml](.github/workflows/ci.yml)。
测试只导入 `grader` / `config` / `storage` / `asr` / `webapp`，OCR、语音识别与批改全部被 mock，不联网。

## 已知限制

- OCR、语音识别与批改都依赖网络，离线时只能练习不能出分
- 语音识别对安静环境更友好；嘈杂环境可再用一次「开始回答」重录
- 只在本机 `127.0.0.1:8765` 提供服务，不做多用户与公网部署

## License

MIT
