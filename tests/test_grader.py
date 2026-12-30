"""批改模块的纯函数测试：不依赖网络、不需要大模型 Key。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import grader


# ---------------------------------------------------------------- parse_result
def test_parse_plain_json():
    content = '{"score": 85, "corrected": "参考答案", "errors": ["时态错误"], "better": "更地道", "comment": "不错"}'
    result = grader.parse_result(content)
    assert result["score"] == 85
    assert result["corrected"] == "参考答案"
    assert result["errors"] == ["时态错误"]


def test_parse_fenced_json_with_extra_text():
    content = '好的，批改如下：\n```json\n{"score": 55, "errors": ["介词缺失"]}\n```\n希望有帮助。'
    result = grader.parse_result(content)
    assert result["score"] == 55
    assert result["errors"] == ["介词缺失"]
    assert result["corrected"] == ""
    assert result["better"] == ""


def test_parse_score_is_clamped_and_rounded():
    assert grader.parse_result('{"score": 150}')["score"] == 100
    assert grader.parse_result('{"score": -5}')["score"] == 0
    assert grader.parse_result('{"score": "88.6"}')["score"] == 89
    assert grader.parse_result('{"score": "abc"}')["score"] == 0


def test_parse_errors_string_is_wrapped():
    result = grader.parse_result('{"score": 70, "errors": "单条错误"}')
    assert result["errors"] == ["单条错误"]


def test_parse_rejects_non_json():
    with pytest.raises(grader.GradeError):
        grader.parse_result("这道题你的答案基本正确，给 80 分。")


# ---------------------------------------------------------------- grade_locally
def test_local_grade_empty_answer():
    result = grader.grade_locally("translate", "The library is a good place to study.", "   ")
    assert result["score"] == 0
    assert result["errors"]


def test_local_grade_sentence_penalizes_missing_target_word():
    result = grader.grade_locally("sentence", "abandon", "I go to school by bus every day.")
    # 基础 60 分，缺目标词 -15，其余项加回 15，故低于完整句的 80 分
    assert result["score"] < 70
    assert any("abandon" in e for e in result["errors"])


def test_local_grade_rewards_complete_sentence():
    result = grader.grade_locally("sentence", "abandon", "I abandoned my old habits yesterday.")
    assert result["score"] >= 80
    assert result["errors"] == []


def test_local_grade_translate_penalizes_too_short():
    result = grader.grade_locally("translate", "The library is a good place to study.", "好")
    assert result["score"] == 50
    assert result["errors"]


# ---------------------------------------------------------------- grade 降级链
def test_grade_falls_back_to_local_without_key(monkeypatch):
    monkeypatch.setattr(grader.config, "LLM_API_KEY", "")
    result, engine = grader.grade("translate", "Nothing is impossible.", "没有什么是不可能的")
    assert engine == "local"
    assert 0 <= result["score"] <= 100
