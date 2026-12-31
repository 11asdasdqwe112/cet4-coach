"""MCP Server 协议测试：不联网，只校验 JSON-RPC 消息处理与工具分发。"""

import json

import grader
import mcp_server


def test_initialize_returns_server_info():
    resp = mcp_server.handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2024-11-05"},
    })
    assert resp["jsonrpc"] == "2.0" and resp["id"] == 1
    assert resp["result"]["serverInfo"]["name"] == "cet4-coach"
    assert "tools" in resp["result"]["capabilities"]


def test_notification_gets_no_reply():
    assert mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_tools_list_contains_four_tools():
    resp = mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {tool["name"] for tool in resp["result"]["tools"]}
    assert names == {"ocr_image", "transcribe_audio", "grade_answer", "list_records"}
    for tool in resp["result"]["tools"]:
        assert tool["inputSchema"]["type"] == "object"


def test_unknown_method_returns_error():
    resp = mcp_server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
    assert resp["error"]["code"] == -32601


def test_unknown_tool_is_reported_as_error_content():
    resp = mcp_server.handle_message({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "no_such_tool", "arguments": {}},
    })
    assert resp["result"]["isError"] is True
    assert "未知工具" in resp["result"]["content"][0]["text"]


def test_missing_image_path_returns_error_content():
    resp = mcp_server.handle_message({
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "ocr_image", "arguments": {}},
    })
    assert resp["result"]["isError"] is True
    assert "path" in resp["result"]["content"][0]["text"]


def test_grade_answer_falls_back_to_local(monkeypatch):
    def boom(mode, source, answer):
        raise grader.GradeError("未配置大模型 Key")

    monkeypatch.setattr(grader, "grade_with_llm", boom)
    resp = mcp_server.handle_message({
        "jsonrpc": "2.0", "id": 6, "method": "tools/call",
        "params": {"name": "grade_answer", "arguments": {
            "mode": "sentence", "source": "abandon", "answer": "I never abandon my friends.",
        }},
    })
    data = json.loads(resp["result"]["content"][0]["text"])
    assert resp["result"].get("isError") is None
    assert data["engine"] == "local"
    assert 0 <= data["score"] <= 100


def test_invalid_mode_is_rejected():
    resp = mcp_server.handle_message({
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "grade_answer", "arguments": {"mode": "writing", "source": "x", "answer": "y"}},
    })
    assert resp["result"]["isError"] is True
    assert "mode" in resp["result"]["content"][0]["text"]
