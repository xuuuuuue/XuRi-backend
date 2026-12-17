"""
待办日期 / 时间段解析工具。
供 routers/todos.py 与 agent/tools.py 共用，将前端或 LLM 传入的
todo_date / time_range / start_at / end_at 字符串统一解析为 Python 日期时间对象。
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Any, Optional, Tuple

# 匹配 "15:00 - 16:30"、"9：00~10：30"、"15:00至16:00" 等常见写法（与前端 TodoSchedule.kt 一致）
_TIME_RANGE_RE = re.compile(
    r"(\d{1,2})\s*[:：]\s*(\d{2})\s*(?:-|–|—|~|～|至|到)\s*(\d{1,2})\s*[:：]\s*(\d{2})"
)
# 单时间 "16:00" / "16:00 开始" → start_at=该时间，end_at=+1小时
_SINGLE_TIME_RE = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")

_RELATIVE_DAYS = {
    "今天": 0,
    "今日": 0,
    "明天": 1,
    "明日": 1,
    "后天": 2,
    "大后天": 3,
    "昨天": -1,
}


def parse_date_value(value: Any) -> Optional[date]:
    """将各种日期表示解析为 date 对象，无法解析时返回 None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None

    text = value.strip()
    if not text:
        return None

    if text in _RELATIVE_DAYS:
        return date.today() + timedelta(days=_RELATIVE_DAYS[text])

    normalized = text.replace("/", "-").replace(".", "-")
    # 去掉可能附带的时间部分与中文日期前后缀
    normalized = re.split(r"[T\s]", normalized)[0]
    normalized = normalized.replace("年", "-").replace("月", "-").replace("日", "")
    try:
        return date.fromisoformat(normalized)
    except ValueError:
        return None


def parse_datetime_value(value: Any) -> Optional[datetime]:
    """将各种日期时间表示解析为不带 tzinfo 的 datetime 对象，无法解析时返回 None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    if not isinstance(value, str):
        return None

    text = value.strip()
    if not text:
        return None

    normalized = text.replace("/", "-")
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue

    parsed_date = parse_date_value(text)
    if parsed_date is not None:
        return datetime.combine(parsed_date, time.min)
    return None


def parse_time_range(
    todo_date: Optional[date],
    time_range: Optional[str],
) -> Tuple[Optional[datetime], Optional[datetime], bool]:
    """
    根据 todo_date + time_range 解析开始/结束时间与是否全天（与前端 TodoSchedule.kt 规则一致）：
    - "15:00 - 16:30" → (start_at, end_at, False)
    - "16:00"（单时间）→ (start_at, start_at + 1 小时, False)
    - "全天规划" / "全天" / 空字符串 → (None, None, True)
    - 解析失败 → (None, None, False)，由调用方保留 time_range 不报错
    """
    text = (time_range or "").strip()
    if not text or "全天" in text:
        return None, None, True

    base_date = todo_date or date.today()

    range_match = _TIME_RANGE_RE.search(text)
    if range_match:
        start_h, start_m, end_h, end_m = (int(g) for g in range_match.groups())
        if not (0 <= start_h <= 23 and 0 <= end_h <= 23 and 0 <= start_m <= 59 and 0 <= end_m <= 59):
            return None, None, False
        start_at = datetime.combine(base_date, time(hour=start_h, minute=start_m))
        end_at = datetime.combine(base_date, time(hour=end_h, minute=end_m))
        if end_at <= start_at:
            end_at += timedelta(days=1)
        return start_at, end_at, False

    single_match = _SINGLE_TIME_RE.search(text)
    if single_match:
        start_h, start_m = (int(g) for g in single_match.groups())
        if not (0 <= start_h <= 23 and 0 <= start_m <= 59):
            return None, None, False
        start_at = datetime.combine(base_date, time(hour=start_h, minute=start_m))
        return start_at, start_at + timedelta(hours=1), False

    return None, None, False
