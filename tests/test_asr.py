"""语音识别请求体测试：不联网，只校验发给百度的 JSON 结构。"""

import base64

import asr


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

    wav = b"RIFF" + b"\x00" * 96
    assert instance.transcribe(wav, "cn") == "你好"
    # len 缺失时百度会返回 3300 json speech not found
    assert captured["len"] == len(wav)
    assert base64.b64decode(captured["speech"]) == wav
    assert captured["dev_pid"] == 1537
    assert captured["format"] == "wav" and captured["rate"] == 16000 and captured["channel"] == 1


def test_english_uses_dev_pid_1737(monkeypatch):
    captured = {}
    instance = _patch(monkeypatch, captured, {"err_no": 0, "result": ["hello world"]})

    assert instance.transcribe(b"RIFF" + b"\x00" * 96, "en") == "hello world"
    assert captured["dev_pid"] == 1737
