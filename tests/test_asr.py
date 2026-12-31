"""语音识别请求体测试：不联网，只校验发给百度的 JSON 结构与本地前置校验。"""

import base64
import io
import struct
import wave

import pytest

import asr


def _wav(seconds: float = 2.0, rate: int = 16000, amplitude: int = 8000) -> bytes:
    """构造一段合法的 16k/单声道/16bit WAV，内容是非静音方波。"""
    frames = int(rate * seconds)
    data = b"".join(
        struct.pack("<h", amplitude if (i // 80) % 2 == 0 else -amplitude)
        for i in range(frames)
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as fp:
        fp.setnchannels(1)
        fp.setsampwidth(2)
        fp.setframerate(rate)
        fp.writeframes(data)
    return buf.getvalue()


class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def _patch(monkeypatch, captured, response):
    def fake_post(url, **kwargs):
        captured.update(kwargs.get("json") or {})
        return _Resp(response)

    monkeypatch.setattr(asr.requests, "post", fake_post)
    instance = asr.BaiduASR(api_key="key", secret_key="secret")
    instance._token = "fake-token"
    instance._token_expire_at = 1e18
    return instance


def test_payload_contains_len_and_speech(monkeypatch):
    captured = {}
    instance = _patch(monkeypatch, captured, {"err_no": 0, "result": ["你好"]})

    wav = _wav()
    assert instance.transcribe(wav, "cn") == "你好"
    # len 缺失时百度会返回 3300 json speech not found
    assert captured["len"] == len(wav)
    assert base64.b64decode(captured["speech"]) == wav
    assert captured["dev_pid"] == 1537
    assert captured["format"] == "wav" and captured["rate"] == 16000 and captured["channel"] == 1


def test_english_uses_dev_pid_1737(monkeypatch):
    captured = {}
    instance = _patch(monkeypatch, captured, {"err_no": 0, "result": ["hello world"]})

    assert instance.transcribe(_wav(), "en") == "hello world"
    assert captured["dev_pid"] == 1737


def test_short_audio_is_rejected_locally(monkeypatch):
    captured = {}
    instance = _patch(monkeypatch, captured, {"err_no": 0, "result": ["x"]})

    with pytest.raises(asr.ASRError) as exc:
        instance.transcribe(_wav(seconds=0.4), "cn")
    assert "太短" in str(exc.value)
    assert captured == {}      # 未发出请求


def test_silent_audio_is_rejected_locally(monkeypatch):
    captured = {}
    instance = _patch(monkeypatch, captured, {"err_no": 0, "result": ["x"]})

    with pytest.raises(asr.ASRError) as exc:
        instance.transcribe(_wav(amplitude=0), "cn")
    assert "几乎没有声音" in str(exc.value)
    assert captured == {}


def test_english_3307_falls_back_to_chinese_model(monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        payload = kwargs.get("json") or {}
        calls.append(payload["dev_pid"])
        if payload["dev_pid"] == 1737:
            return _Resp({"err_no": 3307, "err_msg": "recognition error."})
        return _Resp({"err_no": 0, "result": ["你好"]})

    monkeypatch.setattr(asr.requests, "post", fake_post)
    instance = asr.BaiduASR(api_key="key", secret_key="secret")
    instance._token = "fake-token"
    instance._token_expire_at = 1e18

    assert instance.transcribe(_wav(), "en") == "你好"
    assert calls == [1737, 1537]
