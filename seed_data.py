"""
MySQL 初始化建表 + 导入原有初始数据脚本 (backend/seed_data.py)。
功能：
1. 自动加载 backend/.env 中的 MySQL 配置；
2. 调用 init_db() 自动创建 xuri_db 数据库与 journals / todos 两张表；
3. 将安卓端 InitialData.kt 中已有的 5 篇日记与 19 条待办幂等写入 MySQL（存在则更新，不存在则新增）。

运行方式（在项目根目录，即 backend/ 的上一级目录执行，或在 PyCharm 中直接运行）：
    python -m backend.seed_data
    python -m backend.seed_data --user-id echo.lin829
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv

# 加载 backend/.env
_ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=_ENV_PATH if _ENV_PATH.exists() else None)

from .database import JournalTable, TodoTable, init_db, session_scope  # noqa: E402


INITIAL_JOURNALS: List[Dict[str, Any]] = [
    {
        "id": "aug4",
        "title": "《日记1》",
        "content": (
            "今天是立秋前最平静的一天。午后雷阵雨停歇后，整个院子都是青草与泥土的清冽香气。\n\n"
            "在工作台前泡了一壶高山乌龙，重温了川端康成的散文。阳光逐渐从桌面偏西，窗框投下长长的影子。"
            "忽然觉得，生活里的很多焦虑往往来自于对未来的预设，而真正能握在手中的，不过是此时此刻的热茶与微风。\n\n"
            "傍晚去街角买了刚出炉的桂花糕，甜味恰到好处。给明天写下三个心愿：早起散步、读完第二章节、按时吃晚餐。日日是好日。"
        ),
        "image_url": "https://images.unsplash.com/photo-1743385779202-0ab769250aab?auto=format&fit=crop&w=800&q=80",
        "mood": "😊",
        "mood_tag": "心情 · 欣喜愉悦",
        "weather_tag": "☀️ 晴朗 28℃",
        "tags": ["日常", "手冲茶", "静心"],
        "location": "书房 · 静心斋",
        "created_at": datetime(2026, 8, 4, 17, 42, 0),
    },
    {
        "id": "aug2",
        "title": "雷阵雨后的旧书肆",
        "content": (
            "突如其来的急雨将我带进了弄堂深处的旧书店。翻开略微泛黄的书页，潮湿的纸墨香气让人格外安心。\n\n"
            "雨滴顺着黑瓦屋檐滴滴答答地落进青石盆里，周围的喧嚣瞬间静止下来。买了一本散文选辑，雨停时，天边浮现淡淡的金红色晚霞。"
        ),
        "image_url": None,
        "mood": "🌧️",
        "mood_tag": "心情 · 静思慢行",
        "weather_tag": "🌧️ 小雨 24℃",
        "tags": ["阅读", "雨天", "旧书店"],
        "location": "思南路 · 旧书肆",
        "created_at": datetime(2026, 8, 2, 20, 10, 0),
    },
    {
        "id": "nov4",
        "title": "秋日午后的银杏树与手冲咖啡",
        "content": "今天在街角的小店写完了企划案，阳光透过金黄的银杏叶洒在原木长桌上，烘焙耶加雪菲的柑橘香气让整个人松弛下来。文字落在线稿本上，秋日的温度刚刚好。",
        "image_url": "https://images.unsplash.com/photo-1643148636637-58b3eb95cdad?auto=format&fit=crop&w=800&q=80",
        "mood": "🍂",
        "mood_tag": "日常 · 灵感",
        "weather_tag": "🍂 微风 19℃",
        "tags": ["日常 · 灵感", "手冲咖啡"],
        "location": "梧桐路 · 浅野咖啡",
        "created_at": datetime(2026, 11, 4, 15, 30, 0),
    },
    {
        "id": "nov3",
        "title": "阅读笔记与随想：《日日是好日》",
        "content": "雨天听雨，雪天观雪。不必强求所有事情都按既定轨道前行，放下焦虑的瞬间，才真正体会到茶道中“一期一会”的静谧分量。",
        "image_url": None,
        "mood": "😊",
        "mood_tag": "读书 · 随想",
        "weather_tag": "☀️ 晴朗 21℃",
        "tags": ["读书 · 随想"],
        "location": "书房 · 静心斋",
        "created_at": datetime(2026, 11, 3, 21, 40, 0),
    },
    {
        "id": "nov2",
        "title": "新的开始，晨跑与计划清单",
        "content": "十一月的第一天，沿着河滨慢跑5公里，微凉的晨风让人格外清醒。本周核心目标：保持规律作息，完成两份季度调研报告。",
        "image_url": None,
        "mood": "☀️",
        "mood_tag": "晨间复盘",
        "weather_tag": "☀️ 晴朗 17℃",
        "tags": ["晨间复盘"],
        "location": "滨江步道",
        "created_at": datetime(2026, 11, 2, 8, 15, 0),
    },
]

INITIAL_TODOS: List[Dict[str, Any]] = [
    {"id": "todo-home-1", "title": "研读认知设计系统规范", "time_range": "10:50 - 11:30", "category": "学习", "priority": "high", "completed": False, "created_at": datetime(2026, 11, 4, 8, 0, 0)},
    {"id": "todo-home-2", "title": "上课：人机交互设计理论", "time_range": "14:00 - 15:40", "category": "学习", "priority": "mid", "completed": False, "created_at": datetime(2026, 11, 4, 8, 5, 0)},
    {"id": "todo-home-3", "title": "午间轻食与手冲浅烘瑰夏", "time_range": "12:00 - 13:00", "category": "生活", "priority": "mid", "completed": False, "created_at": datetime(2026, 11, 4, 8, 10, 0)},
    {"id": "todo-1", "title": "产品体验与设计评审", "time_range": "15:00 - 16:30", "category": "工作", "priority": "high", "completed": False, "created_at": datetime(2026, 11, 4, 8, 15, 0)},
    {"id": "todo-2", "title": "默写古诗词与文言文", "time_range": "10:50 - 11:20", "category": "学习", "priority": "high", "completed": False, "created_at": datetime(2026, 11, 4, 8, 20, 0)},
    {"id": "todo-3", "title": "完成高等数学微积分作业", "time_range": "14:00 - 15:30", "category": "学习", "priority": "mid", "completed": False, "created_at": datetime(2026, 11, 4, 8, 25, 0)},
    {"id": "todo-4", "title": "午餐与手冲咖啡休息", "time_range": "12:00 - 13:00", "category": "生活", "priority": "mid", "completed": False, "created_at": datetime(2026, 11, 4, 8, 30, 0)},
    {"id": "todo-5", "title": "记 50 个核心雅思单词", "time_range": "09:00 - 09:40", "category": "学习", "priority": "low", "completed": True, "created_at": datetime(2026, 11, 4, 8, 35, 0)},
    {"id": "todo-6", "title": "人机交互体验调研报告撰写", "time_range": "09:30 - 11:30", "category": "工作", "priority": "high", "completed": False, "created_at": datetime(2026, 11, 4, 8, 40, 0)},
    {"id": "todo-7", "title": "户外慢跑与体能拉伸", "time_range": "18:30 - 19:15", "category": "生活", "priority": "mid", "completed": False, "created_at": datetime(2026, 11, 4, 8, 45, 0)},
    {"id": "todo-8", "title": "手帐系统功能架构复盘", "time_range": "全天规划", "date_label": "4月20日", "category": "工作", "priority": "mid", "completed": False, "created_at": datetime(2026, 11, 4, 8, 50, 0)},
    {"id": "todo-9", "title": "书房书架与文具整理归类", "time_range": "全天规划", "date_label": "4月21日", "category": "生活", "priority": "low", "completed": False, "created_at": datetime(2026, 11, 4, 8, 55, 0)},
    {"id": "todo-done-2", "title": "晨间呼吸冥想 15 分钟", "time_range": "07:30 - 07:45", "category": "生活", "priority": "low", "completed": True, "created_at": datetime(2026, 11, 4, 7, 30, 0)},
    {"id": "todo-done-3", "title": "听力练习与精听复盘", "time_range": "08:00 - 08:40", "category": "学习", "priority": "mid", "completed": True, "created_at": datetime(2026, 11, 4, 7, 40, 0)},
    {"id": "todo-done-4", "title": "整理书桌与手帐贴纸", "time_range": "08:45 - 09:00", "category": "生活", "priority": "low", "completed": True, "created_at": datetime(2026, 11, 4, 7, 45, 0)},
    {"id": "todo-done-5", "title": "同步周报与设计规范文档", "time_range": "09:45 - 10:15", "category": "工作", "priority": "mid", "completed": True, "created_at": datetime(2026, 11, 4, 7, 50, 0)},
    {"id": "todo-done-6", "title": "准备手冲咖啡豆与温杯", "time_range": "10:15 - 10:30", "category": "生活", "priority": "low", "completed": True, "created_at": datetime(2026, 11, 4, 7, 55, 0)},
    {"id": "todo-done-7", "title": "阅读《认知心理学》第三章", "time_range": "昨天 20:00", "category": "学习", "priority": "mid", "completed": True, "created_at": datetime(2026, 11, 3, 20, 0, 0)},
    {"id": "todo-done-8", "title": "归档 10 月项目设计稿", "time_range": "昨天 18:00", "category": "工作", "priority": "low", "completed": True, "created_at": datetime(2026, 11, 3, 18, 0, 0)},
]


def seed_initial_data(user_id: str = "default_user") -> None:
    """初始化表结构并将原有日记与待办幂等写入 MySQL。"""
    init_db()
    with session_scope() as db:
        for item in INITIAL_JOURNALS:
            record = JournalTable(
                id=item["id"],
                user_id=user_id,
                title=item["title"],
                content=item["content"],
                image_url=item["image_url"],
                mood=item["mood"],
                mood_tag=item["mood_tag"],
                weather_tag=item["weather_tag"],
                tags=item["tags"],
                location=item["location"],
                created_at=item["created_at"],
                updated_at=item["created_at"],
            )
            db.merge(record)

        for item in INITIAL_TODOS:
            completed = bool(item["completed"])
            record = TodoTable(
                id=item["id"],
                user_id=user_id,
                title=item["title"],
                status="completed" if completed else "pending",
                completed=completed,
                time_range=item["time_range"],
                date_label=item.get("date_label"),
                category=item["category"],
                priority=item["priority"],
                notes=None,
                created_at=item["created_at"],
                updated_at=item["created_at"],
            )
            db.merge(record)

    print(f"[MySQL Seed] 初始化成功：已导入 {len(INITIAL_JOURNALS)} 篇日记、{len(INITIAL_TODOS)} 条待办 (user_id={user_id})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="初始化序日 MySQL 表并导入原有数据")
    parser.add_argument("--user-id", default="default_user", help="写入数据的目标 user_id（默认 default_user）")
    args = parser.parse_args()
    seed_initial_data(user_id=args.user_id)
