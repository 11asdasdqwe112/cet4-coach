"""MCP Server（stdio 传输）：把本项目的取词、转写、批改与记录能力封装成 MCP 工具。

协议：JSON-RPC 2.0，一行一条消息（MCP 的 stdio 传输）。
约束：stdout 只写协议消息，日志一律走 stderr，避免污染通道。
实现：只用标准库 + 项目已有模块，不新增依赖。

启动：python mcp_server.py
客户端配置示例（Claude Desktop / Trae 等）：
    {
      "mcpServers": {
        "cet4-coach": {
          "command": "C:\\\\path\\\\to\\\\cet4-coach\\\\.venv\\\\Scripts\\\\python.exe",
          "args": ["C:\\\\path\\\\to\\\\cet4-coach\\\\mcp_server.py"]
        }
      }
    }
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Callable

import asr
import config
import grader
import ocr_engine
import storage

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "cet4-coach", "version": "1.0.0"}
MODE_SHORT = {"translate": "英译汉", "sentence": "造句"}

log = logging.getLogger("coach.mcp")


class ToolError(RuntimeError):
    """工具参数或执行错误，信息直接回给客户端。"""


# ---------------------------------------------------------------- 工具定义
TOOLS: list[dict] = [
    {
        "name": "ocr_image",
        "description": "识别图片（书本拍照 / 截图）里的中英文，返回按行排列的文本，用于取题。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "图片路径，绝对路径或相对项目目录的路径"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "transcribe_audio",
        "description": "把 16kHz/单声道/16bit 的 WAV 录音转成文字（百度在线语音识别）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "WAV 文件路径"},
                "lang": {
                    "type": "string",
                    "enum": ["cn", "en"],
                    "description": "cn=说中文（英译汉），en=说英文（造句），默认 cn",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "grade_answer",
        "description": "按四级老师角色批改一次回答，返回分数、参考答案、错误点、更地道表达与点评。"
                       "大模型不可用时自动降级为本地粗略检查。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": list(config.MODES),
                    "description": "translate=英译汉，sentence=用指定词造句",
                },
                "source": {"type": "string", "description": "英文原文，或造句模式的目标词/短语"},
                "answer": {"type": "string", "description": "学生说的内容（转写后的文本）"},
            },
            "required": ["mode", "source", "answer"],
        },
    },
    {
        "name": "list_records",
        "description": "读取某一天的练习记录（默认今天），返回时间 / 模式 / 分数 / 题干摘要。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "日期，格式 YYYYMMDD 或 YYYY-MM-DD，默认今天"},
                "limit": {"type": "integer", "description": "最多返回最近多少条，默认 20"},
            },
        },
    },
]


# ---------------------------------------------------------------- 工具实现
def _load_bytes(raw_path: Any, what: str) -> bytes:
    """读取本地文件；相对路径按项目目录解析。"""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ToolError(f"缺少{what}路径参数 path。")
    path = Path(raw_path.strip()).expanduser()
    if not path.is_absolute():
        path = config.BASE_DIR / path
    path = path.resolve()
    if not path.is_file():
        raise ToolError(f"找不到{what}文件：{path}")
    return path.read_bytes()


def _tool_ocr_image(args: dict) -> str:
    lines = ocr_engine.BaiduOCR().recognize(_load_bytes(args.get("path"), "图片"))
    if not lines:
        return "没有识别到文字：图片可能太模糊，或不包含中英文内容。"
    return "\n".join(lines)


def _tool_transcribe_audio(args: dict) -> str:
    lang = str(args.get("lang") or "cn")
    if lang not in config.ASR_DEV_PID:
        raise ToolError("lang 只能是 cn（普通话）或 en（英语）。")
    text = asr.BaiduASR().transcribe(_load_bytes(args.get("path"), "录音"), lang)
    return text or "识别结果为空：录音里可能没有可辨识的语音。"


def _tool_grade_answer(args: dict) -> str:
    mode = str(args.get("mode") or "")
    if mode not in config.MODES:
        raise ToolError(f"mode 只能是 {' / '.join(config.MODES)}。")
    result, engine = grader.grade(mode, str(args.get("source") or ""), str(args.get("answer") or ""))
    return json.dumps({"engine": engine, **result}, ensure_ascii=False, indent=2)


def _tool_list_records(args: dict) -> str:
    try:
        limit = max(1, int(args.get("limit") or 20))
    except (TypeError, ValueError) as exc:
        raise ToolError("limit 必须是整数。") from exc

    records = storage.load_records(args.get("date"))
    if not records:
        return "这一天没有练习记录。"

    rows = []
    for item in records[-limit:]:
        result = item.get("result") or {}
        mode = MODE_SHORT.get(item.get("mode"), item.get("mode") or "未知")
        rows.append(
            f"{item.get('time', '--:--:--')}｜{mode}｜{result.get('score', '--')} 分｜"
            f"{str(item.get('source', ''))[:40]}"
        )
    return "\n".join(rows)


HANDLERS: dict[str, Callable[[dict], str]] = {
    "ocr_image": _tool_ocr_image,
    "transcribe_audio": _tool_transcribe_audio,
    "grade_answer": _tool_grade_answer,
    "list_records": _tool_list_records,
}


# ---------------------------------------------------------------- 协议层
def _ok(msg_id: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _tool_result(text: str, is_error: bool) -> dict:
    payload = {"content": [{"type": "text", "text": text}]}
    if is_error:
        payload["isError"] = True
    return payload


def handle_message(msg: Any) -> dict | None:
    """处理一条 JSON-RPC 消息；通知（没有 id）返回 None，表示不需要回包。"""
    if not isinstance(msg, dict):
        return _error(None, -32600, "请求必须是 JSON 对象。")

    method = msg.get("method")
    msg_id = msg.get("id")
    if not isinstance(method, str):
        return _error(msg_id, -32600, "缺少 method 字段。")
    if msg_id is None:
        return None                     # 客户端通知（如 notifications/initialized）

    params = msg.get("params")
    if not isinstance(params, dict):
        params = {}

    if method == "initialize":
        return _ok(msg_id, {
            "protocolVersion": str(params.get("protocolVersion") or PROTOCOL_VERSION),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        })
    if method == "ping":
        return _ok(msg_id, {})
    if method == "tools/list":
        return _ok(msg_id, {"tools": TOOLS})
    if method == "tools/call":
        name = str(params.get("name") or "")
        handler = HANDLERS.get(name)
        if handler is None:
            return _ok(msg_id, _tool_result(f"未知工具：{name}", True))
        try:
            text = handler(params.get("arguments") or {})
        except (ToolError, ocr_engine.OCRError, asr.ASRError, grader.GradeError) as exc:
            log.warning("工具 %s 调用失败：%s", name, exc)
            return _ok(msg_id, _tool_result(str(exc), True))
        except Exception as exc:  # noqa: BLE001 - 单个请求出错不应打断服务
            log.exception("工具 %s 执行异常", name)
            return _ok(msg_id, _tool_result(f"工具执行异常：{exc}", True))
        return _ok(msg_id, _tool_result(text, False))

    return _error(msg_id, -32601, f"不支持的方法：{method}")


def _send(payload: dict) -> None:
    """UTF-8 写一行到 stdout，进程结束时必须清除任何缓冲残留。"""
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def main() -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                        format="[%(asctime)s] %(levelname)s %(message)s")
    log.warning("cet4-coach MCP Server 已启动（stdio），共 %d 个工具。", len(TOOLS))

    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            _send(_error(None, -32700, "无法解析的 JSON 消息。"))
            continue
        response = handle_message(msg)
        if response is not None:
            _send(response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
