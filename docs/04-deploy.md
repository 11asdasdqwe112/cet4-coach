# 部署运行说明

本文档说明如何在 Windows / macOS / Linux 上运行「英语四级语音 + 视觉陪练」网页版。

## 1. 环境要求

| 项 | 要求 |
|---|---|
| Python | 3.10 及以上（推荐 3.12） |
| 依赖 | 仅 `flask`、`requests`（见 `requirements.txt`） |
| 浏览器 | Chrome / Edge（需支持 `getUserMedia`、`speechSynthesis`） |
| 网络 | 需联网：OCR 与语音识别调用百度接口，批改调用大模型接口 |
| 硬件 | 摄像头、麦克风（可用「上传图片」代替摄像头，无麦克风则无法语音答题） |

首次安装依赖约需下载 15–25 MB，之后无需再下载（不再有离线语音模型）。

## 2. 方式一：一键启动（Windows）

1. 确认已安装 Python 并勾选了 *Add Python to PATH*（命令行执行 `python --version` 能看到版本号）。
2. 双击 `一键启动.bat`。
3. 首次运行会自动：创建 `.venv` → 安装依赖 → 检查 `.env` → 启动服务 → 打开浏览器。

关闭黑色命令行窗口即停止服务。

## 3. 方式二：手动启动（跨平台通用）

```bash
# 1. 建虚拟环境
python -m venv .venv

# 2. 激活（Windows）
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

# 3. 安装依赖
pip install -r requirements.txt

# 4. 配置密钥（见第 4 节）

# 5. 启动
python webapp.py
```

启动后终端会打印 `英语四级陪练已启动：http://127.0.0.1:8765`，并自动打开浏览器；未自动打开时手动访问该地址。

## 4. 配置密钥

把 `.env.example` 复制为 `.env`（与 `webapp.py` 同目录），填入：

```ini
BAIDU_OCR_API_KEY=你的百度 API Key
BAIDU_OCR_SECRET_KEY=你的百度 Secret Key
LLM_API_KEY=你的大模型 Key
```

- **百度密钥**：百度智能云 → 文字识别创建应用获取。OCR 与语音识别共用同一组密钥；账号需在「语音技术」中开通**短语音识别**，否则录音会报 `3302 权限错误`。
- **大模型密钥**：默认 OpenRouter/DeepSeek 兼容接口，可在 `.env` 里用 `LLM_BASE_URL`、`LLM_MODEL` 换成任意 OpenAI 兼容服务。
- 未配置时程序仍能启动：页面会提示「未配置」，批改自动降级为本地规则评分，但 OCR 与语音转写会失败。
- `.env` 含密钥，不要提交到仓库、不要打包外发。

## 5. 访问与端口

- 默认地址：`http://127.0.0.1:8765`，仅本机可访问。
- 改端口：在 `.env` 或 `config.py` 中设置 `WEB_PORT`（默认 8765）。
- 同一时间只能运行一份实例，重复启动会因端口占用失败（页面表现为连不上或提示未配置）。

### 局域网 / 手机访问（可选）

1. 把 `config.py` 中 `WEB_HOST` 改为 `"0.0.0.0"`；
2. 放行系统防火墙对应端口；
3. 手机用 `http://电脑IP:8765` 访问。

注意：浏览器只在 `localhost` 或 `https` 下允许麦克风与摄像头；手机通过局域网 IP 访问时，Chrome 会拒绝录音，需要额外配置 HTTPS（自签证书或用内网穿透）。仅本机练习无需此步骤。

## 6. 浏览器权限

首次使用需在弹窗中允许：

- **摄像头**：点「打开摄像头」时询问；
- **麦克风**：点「开始回答」时询问；
- **屏幕共享**：点「截屏识别」时询问（可只共享某个窗口）。

若误点了拒绝，点地址栏左侧的图标重新允许，再刷新页面。

## 7. 数据与日志

| 路径 | 内容 |
|---|---|
| `records/practice_YYYYMMDD.jsonl` | 每日练习记录（题干、回答、分数、引擎） |
| `logs/baidu_token.json` | OCR access_token 缓存（约 30 天有效） |
| `logs/baidu_asr_token.json` | 语音识别 access_token 缓存 |
| `logs/coach.log` | 运行日志 |

以上目录可随时删除，仅丢失历史与缓存；删缓存后下次调用会自动重新鉴权。

## 8. 常见问题

| 现象 | 原因与处理 |
|---|---|
| 页面提示「未配置百度密钥」 | `.env` 不在 `webapp.py` 同目录，或字段名拼错；改完需重启服务 |
| 录音报 `3300 json speech not found` | 请求缺少 `len` 字段（本版本已修复）；若自行改过 `asr.py`，确认 `len` 存在 |
| 录音报 `3302 权限错误` | 百度账号未开通短语音识别，去「语音技术」控制台开通后重试 |
| OCR 报 `error_code: 110/111` | access_token 失效，程序会自动刷新重试；仍失败时删除 `logs/baidu_token.json` 再试 |
| 摄像头打不开 | 被其他程序占用，或浏览器未授权；关掉占用程序后刷新页面 |
| 麦克风没反应 | 系统输入设备选错；在 Windows 声音设置里切换默认麦克风后刷新 |
| 端口 8765 被占用 | 已有实例在运行，先关闭旧窗口；或改 `WEB_PORT` |
| CI 中 `ruff` 报错 | 本地先跑 `python -m ruff check .` 按提示修正 |

## 9. 生产/长期运行（可选）

Flask 自带服务器仅适合本机单人使用。若需常驻或多人访问：

```bash
pip install waitress                      # Windows
waitress-serve --listen=127.0.0.1:8765 webapp:app
```

```bash
pip install gunicorn                      # Linux/macOS
gunicorn -w 2 -b 127.0.0.1:8765 webapp:app
```

注意：练习记录是本地 JSONL 文件，多进程并发写需要加锁或改为数据库，单用户场景建议保持单进程。

## 10. 升级与迁移

- 换电脑：复制整个项目目录（含 `.env`、`records/`），在新机器重新执行方式二即可，缓存与记录会保留。
- 升级代码：覆盖 `.py` 与 `templates/`、`static/`，保留 `.env` 与 `records/`，重启服务。
