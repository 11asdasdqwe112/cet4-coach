"""Web 接口测试：全部不联网。

百度 OCR、百度语音识别、大模型批改都被 monkeypatch 替换，
练习记录写到 pytest 临时目录，不会污染真实的 records/。
"""

import base64
import io
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asr
import config
import grader
import ocr_engine
import webapp

GRADE_RESULT = {
    "score": 88,
    "corrected": "图书馆是学习的好地方",
    "errors": [],
    "better": "",
    "comment": "不错，继续保持。",
}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """每个用例独立的记录目录 + Flask 测试客户端。"""
    monkeypatch.setattr(config, "RECORD_DIR", tmp_path / "records")
    app = webapp.create_app()
    app.config.update(TESTING=True)
    with app.test_client() as test_client:
        yield test_client


def wav_b64(samples: int = 1600) -> str:
    """构造一段 16kHz / 单声道 / 16bit 的 WAV 并转为 base64。"""
    data = b"\x00\x00" * samples
    header = (
        b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
        + b"data" + struct.pack("<I", len(data))
    )
    return base64.b64encode(header + data).decode("ascii")


# ---------------------------------------------------------------- 页面
def test_index_page(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "英语四级" in html
    assert "/static/app.js" in html
    assert "/static/style.css" in html


# ---------------------------------------------------------------- 批改
def test_grade_ok_and_record_saved(client, monkeypatch):
    monkeypatch.setattr(grader, "grade", lambda mode, source, answer: (GRADE_RESULT, "llm"))

    resp = client.post("/api/grade", json={
        "mode": "translate",
        "source": "The library is a good place to study.",
        "answer": "图书馆是学习的好地方",
    })
    body = resp.get_json()

    assert body["ok"] is True
    assert body["result"]["score"] == 88
    assert body["engine"] == "llm"

    files = list(config.RECORD_DIR.glob("practice_*.jsonl"))
    assert len(files) == 1
    lines = files[0].read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1


def test_grade_requires_answer(client):
    resp = client.post("/api/grade", json={
        "mode": "translate",
        "source": "The library is a good place to study.",
        "answer": "   ",
    })
    body = resp.get_json()
    assert resp.status_code == 200
    assert body["ok"] is False
    assert "回答" in body["error"]


def test_grade_rejects_unknown_mode(client):
    body = client.post("/api/grade", json={
        "mode": "listening",
        "source": "abandon",
        "answer": "I abandoned it.",
    }).get_json()
    assert body["ok"] is False
    assert body["error"]


# ---------------------------------------------------------------- 语音
def test_asr_ok(client, monkeypatch):
    monkeypatch.setattr(asr.BaiduASR, "transcribe", lambda self, wav, lang="cn": "图书馆是学习的好地方")

    body = client.post("/api/asr", json={"wav": wav_b64(), "lang": "cn"}).get_json()
    assert body["ok"] is True
    assert body["text"] == "图书馆是学习的好地方"


def test_asr_error_is_reported(client, monkeypatch):
    def boom(self, wav, lang="cn"):
        raise asr.ASRError("x")

    monkeypatch.setattr(asr.BaiduASR, "transcribe", boom)

    body = client.post("/api/asr", json={"wav": wav_b64(), "lang": "cn"}).get_json()
    assert body["ok"] is False
    assert "x" in body["error"]


def test_asr_rejects_missing_payload(client):
    body = client.post("/api/asr", json={}).get_json()
    assert body["ok"] is False
    assert "录音" in body["error"]


# ---------------------------------------------------------------- OCR
def test_ocr_empty_file(client):
    resp = client.post(
        "/api/ocr",
        data={"image": (io.BytesIO(b""), "photo.jpg")},
        content_type="multipart/form-data",
    )
    body = resp.get_json()
    assert resp.status_code == 200
    assert body["ok"] is False
    assert "图片" in body["error"]


def test_ocr_ok_with_patched_recognizer(client, monkeypatch):
    monkeypatch.setattr(config, "BAIDU_API_KEY", "fake-key")
    monkeypatch.setattr(config, "BAIDU_SECRET_KEY", "fake-secret")
    monkeypatch.setattr(ocr_engine.BaiduOCR, "recognize", lambda self, image: ["abandon the plan"])

    fake_jpeg = b"\xff\xd8\xff" + b"\x00" * 32
    body = client.post(
        "/api/ocr",
        data={"image": (io.BytesIO(fake_jpeg), "photo.jpg")},
        content_type="multipart/form-data",
    ).get_json()
    assert body["ok"] is True
    assert body["lines"] == ["abandon the plan"]


# ---------------------------------------------------------------- 记录 / 状态
def test_history_contains_new_record(client, monkeypatch):
    monkeypatch.setattr(grader, "grade", lambda mode, source, answer: (GRADE_RESULT, "local"))
    client.post("/api/grade", json={"mode": "sentence", "source": "abandon", "answer": "I abandoned it."})

    body = client.get("/api/history").get_json()
    assert body["ok"] is True
    assert len(body["items"]) == 1
    assert body["items"][0]["source"] == "abandon"


def test_history_empty_when_no_records(client):
    body = client.get("/api/history").get_json()
    assert body["ok"] is True
    assert body["items"] == []


def test_status_reports_bool_flags(client, monkeypatch):
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    monkeypatch.setattr(config, "BAIDU_API_KEY", "k")
    monkeypatch.setattr(config, "BAIDU_SECRET_KEY", "s")

    body = client.get("/api/status").get_json()
    assert body["ok"] is True
    assert body["llm"] is False
    assert body["ocr"] is True
