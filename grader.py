"""批改模块：把「原文 + 学生语音回答」交给大模型，返回结构化评分。

大模型要求输出严格 JSON，方便程序解析和展示；
没有配置 Key 或调用失败时，自动降级为本地粗略评分，保证练习不中断。
"""

from __future__ import annotations

import json
import logging
import re

import requests

import config

logger = logging.getLogger("coach.grade")

SYSTEM_PROMPT = (
    "你是一位大学英语四级（CET-4）辅导老师，正在给学生做一对一练习。"
    "请根据学生输入进行批改，并且【只输出一个 JSON 对象】，不要输出任何额外文字、解释或 Markdown 代码块。"
    "JSON 字段如下：\n"
    '{\n'
    '  "score": 0到100的整数,\n'
    '  "corrected": "修改后的标准答案（英译汉模式给参考中文译文，造句模式给纠正后的英文句子）",\n'
    '  "errors": ["错误点1", "错误点2"],\n'
    '  "better": "一个更地道/更高分的表达",\n'
    '  "comment": "一句简短的中文鼓励或建议"\n'
    '}\n'
    "要求：errors 没有问题时给空数组；评价要具体，指出语法、用词或漏译问题；"
    "学生回答可能是语音识别结果，允许存在个别同音词识别错误，请结合上下文理解其本意。"
)

USER_TEMPLATE = {
    "translate": (
        "【练习类型】英译汉\n"
        "【英文原文】{source}\n"
        "【学生的中文翻译】{answer}\n"
        "请评估翻译的准确度和完整度并打分。"
    ),
    "sentence": (
        "【练习类型】用指定词汇造句\n"
        "【目标词汇/原文】{source}\n"
        "【学生说的英文句子】{answer}\n"
        "请检查句子语法、目标词用法是否恰当并打分。"
    ),
}


class GradeError(RuntimeError):
    pass


# ---------------------------------------------------------------- 大模型
def grade_with_llm(mode: str, source: str, answer: str) -> dict:
    if not config.LLM_API_KEY:
        raise GradeError("未配置大模型 Key（环境变量 LLM_API_KEY 或 config.LLM_API_KEY）")

    payload = {
        "model": config.LLM_MODEL,
        "temperature": config.LLM_TEMPERATURE,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TEMPLATE[mode].format(source=source, answer=answer)},
        ],
    }
    try:
        resp = requests.post(
            f"{config.LLM_BASE_URL.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {config.LLM_API_KEY}",
                     "Content-Type": "application/json"},
            json=payload,
            timeout=config.LLM_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise GradeError(f"大模型请求失败（网络问题）：{exc}") from exc

    if resp.status_code != 200:
        raise GradeError(f"大模型返回 HTTP {resp.status_code}：{resp.text[:200]}")

    try:
        content = resp.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError) as exc:
        raise GradeError(f"大模型返回结构异常：{resp.text[:200]}") from exc

    return parse_result(content)


def parse_result(content: str) -> dict:
    """从模型输出里稳健地提取 JSON，容忍 ```json 包裹和前后多余文字。"""
    text = content.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise GradeError(f"模型没有返回 JSON：{content[:200]}")
    try:
        data = json.loads(text[start:end + 1])
    except ValueError as exc:
        raise GradeError(f"模型返回的 JSON 无法解析：{exc}") from exc

    score = data.get("score", 0)
    try:
        score = max(0, min(100, int(round(float(score)))))
    except (TypeError, ValueError):
        score = 0

    errors = data.get("errors") or []
    if isinstance(errors, str):
        errors = [errors]

    return {
        "score": score,
        "corrected": str(data.get("corrected", "")).strip(),
        "errors": [str(e) for e in errors],
        "better": str(data.get("better", "")).strip(),
        "comment": str(data.get("comment", "")).strip(),
    }


# ---------------------------------------------------------------- 本地兜底
def grade_locally(mode: str, source: str, answer: str) -> dict:
    """没有大模型时的粗略检查：只判断“说没说、用没用目标词、句子是否完整”。"""
    if not answer.strip():
        return {"score": 0, "corrected": "", "errors": ["没有听到你的回答，请重试一次。"],
                "better": "", "comment": "加油，大声说出来才算数。"}

    errors: list[str] = []
    words = answer.split()
    score = 60

    if mode == "sentence":
        target = source.strip().lower()
        # 目标词可能是整段原文，此时只取第一个单词做宽松检查
        key = target.split()[0] if target else ""
        if key and key not in answer.lower():
            errors.append(f"句子里好像没有用到目标词「{key}」。")
            score -= 15
        if len(words) < 5:
            errors.append("句子偏短，试着补充主语、谓语和宾语，说一个完整句。")
            score -= 10
        else:
            score += 10
        if answer[:1].isupper():
            score += 5
        else:
            errors.append("句首单词首字母记得大写。")
        if answer[-1:] in ".!?":
            score += 5
        else:
            errors.append("句末记得加标点。")
    else:
        if len(answer) < 4:
            errors.append("翻译内容太少，可能漏掉了关键信息。")
            score -= 10
        else:
            score += 15

    return {
        "score": max(0, min(100, score)),
        "corrected": "",
        "errors": errors,
        "better": "",
        "comment": "当前未使用大模型，以上是本地粗略检查；配置 LLM_API_KEY 后可获得逐句语法纠错。",
    }


def grade(mode: str, source: str, answer: str) -> tuple[dict, str]:
    """统一入口，返回 (评分结果, 评分引擎)。大模型不可用时自动降级。"""
    try:
        return grade_with_llm(mode, source, answer), "llm"
    except GradeError as exc:
        logger.warning("大模型批改不可用，改用本地评分：%s", exc)
        return grade_locally(mode, source, answer), "local"
