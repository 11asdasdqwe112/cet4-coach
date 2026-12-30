"""练习记录读写：按日期分文件的 JSONL，供 Web 接口与历史列表使用。

文件：records/practice_YYYYMMDD.jsonl，每行一个 JSON 对象（UTF-8，不转义中文）。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import config

logger = logging.getLogger("coach.storage")


def _record_path(date: str | None = None) -> Path:
    """当天（或指定日期）的记录文件路径，顺带保证目录存在。"""
    day = date.replace("-", "") if date else f"{datetime.now():%Y%m%d}"
    config.RECORD_DIR.mkdir(parents=True, exist_ok=True)
    return config.RECORD_DIR / f"practice_{day}.jsonl"


def save_record(mode: str, source: str, answer: str, engine: str, result: dict) -> dict:
    """追加一条练习记录，返回写入的 dict（时间和日期取当前时刻）。"""
    now = datetime.now()
    record = {
        "time": f"{now:%H:%M:%S}",
        "mode": mode,
        "source": source,
        "answer": answer,
        "engine": engine,
        "result": result,
    }
    path = _record_path(f"{now:%Y%m%d}")
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    logger.info("练习记录已保存：%s", path)
    return record


def load_records(date: str | None = None) -> list[dict]:
    """读取某天（默认今天）的记录，按写入顺序返回；文件不存在返回空列表。"""
    path = _record_path(date)
    if not path.exists():
        return []

    records: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            logger.warning("跳过一行损坏的记录：%s", line[:80])
    return records
