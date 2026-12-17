"""
Agent 工具系统 (agent/tools.py)。
包含：
1. @tool 装饰器：自动提取函数名、类型签名与 docstring，生成供 LLM 理解的工具说明书。
2. ToolRegistry 注册表类：提供 register() 与 execute(action, params) 统一调度入口。
3. 核心业务与跨会话记忆工具（底层全部对接 MySQL 数据库与向量库同步）：
   - create_todo / get_pending_todos / search_todos_by_keyword / update_todo / delete_todo
   - save_journal / search_journals_by_rag / update_journal / delete_journal
   - recall_long_term_memory / save_long_term_memory
"""

from __future__ import annotations

import inspect
import json
import uuid
from datetime import date, timedelta
from functools import wraps
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select

from ..database import JournalTable, TodoTable, parse_tags_field, session_scope, utc_now_naive
from ..time_utils import parse_date_value, parse_datetime_value, parse_time_range
from .memory import MemoryManager


def _normalize_todo_status(raw_status: str) -> str:
    """将中英文待办状态规范化为标准枚举: pending|in_progress|completed|cancelled。"""
    cleaned = raw_status.strip().lower()
    if cleaned in ("completed", "done", "已完成", "完成"):
        return "completed"
    if cleaned in ("in_progress", "doing", "进行中"):
        return "in_progress"
    if cleaned in ("cancelled", "canceled", "已取消", "取消"):
        return "cancelled"
    if cleaned in ("pending", "todo", "未完成", "待办"):
        return "pending"
    return cleaned or "pending"


def _parse_bool_arg(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "是")


def _serialize_todo(row: TodoTable) -> Dict[str, Any]:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "title": row.title,
        "status": row.status,
        "completed": bool(row.completed),
        "time_range": row.time_range,
        "date_label": row.date_label,
        "todo_date": row.todo_date.isoformat() if row.todo_date else None,
        "start_at": row.start_at.isoformat() if row.start_at else None,
        "end_at": row.end_at.isoformat() if row.end_at else None,
        "all_day": bool(row.all_day),
        "category": row.category,
        "priority": row.priority,
        "notes": row.notes,
        "location": row.location,
        "custom_category_id": row.custom_category_id,
        "custom_category_label": row.custom_category_label,
        "custom_category_color_hex": row.custom_category_color_hex,
        "is_featured": bool(row.is_featured),
        "show_on_home": bool(row.show_on_home),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _serialize_journal(row: JournalTable) -> Dict[str, Any]:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "title": row.title,
        "content": row.content,
        "image_url": row.image_url,
        "mood": row.mood,
        "mood_tag": row.mood_tag,
        "weather_tag": row.weather_tag,
        "tags": parse_tags_field(row.tags),
        "location": row.location,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _today_cn_date() -> date:
    """按东八区（UTC+8）返回今日日期，与客户端今日日记判断保持一致。"""
    return (utc_now_naive() + timedelta(hours=8)).date()


def _is_same_cn_date(dt: Any, target: date) -> bool:
    if dt is None:
        return False
    return (dt + timedelta(hours=8)).date() == target


def _find_today_journals(db: Any, uid: str) -> List[JournalTable]:
    """查询指定用户在今日（UTC+8）已创建的全部日记，按创建时间倒序。"""
    today_cn = _today_cn_date()
    stmt = (
        select(JournalTable)
        .where(JournalTable.user_id == uid)
        .order_by(JournalTable.created_at.desc())
    )
    rows = db.scalars(stmt).all()
    return [row for row in rows if _is_same_cn_date(row.created_at, today_cn)]


def tool(name: Optional[str] = None, description: Optional[str] = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """
    工具装饰器：标记可被 Agent 调用的 Python 函数，并挂载元数据（名称、参数说明、docstring）。
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        tool_name = name or func.__name__
        doc = inspect.getdoc(func) or description or "无描述"
        sig = inspect.signature(func)
        params_schema: Dict[str, str] = {}
        for param_name, param in sig.parameters.items():
            ann = param.annotation.__name__ if hasattr(param.annotation, "__name__") else str(param.annotation)
            if param.annotation is inspect.Parameter.empty:
                ann = "Any"
            default_part = "" if param.default is inspect.Parameter.empty else f" (默认值={param.default!r})"
            params_schema[param_name] = f"{ann}{default_part}"

        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return func(*args, **kwargs)

        wrapper._is_agent_tool = True  # type: ignore[attr-defined]
        wrapper._tool_meta = {  # type: ignore[attr-defined]
            "name": tool_name,
            "description": doc,
            "parameters": params_schema,
        }
        return wrapper

    return decorator


class ToolRegistry:
    """工具注册表：管理所有已注册工具，并负责根据 LLM 返回的 action 与 params 安全执行。"""

    def __init__(self) -> None:
        self._tools: Dict[str, Callable[..., Any]] = {}

    def register(self, func: Callable[..., Any]) -> Callable[..., Any]:
        """注册一个被 @tool 装饰的函数。"""
        meta = getattr(func, "_tool_meta", None)
        if not meta:
            raise ValueError(f"函数 {func.__name__} 未使用 @tool 装饰器标记。")
        self._tools[meta["name"]] = func
        return func

    def get_tools_prompt(self) -> str:
        """将所有工具的名称、参数签名和 docstring 格式化为提示词文本。"""
        blocks: List[str] = []
        for name, func in self._tools.items():
            meta = func._tool_meta  # type: ignore[attr-defined]
            params_str = ", ".join(f"{k}: {v}" for k, v in meta["parameters"].items())
            blocks.append(f"- 工具名: `{name}({params_str})`\n  说明: {meta['description']}")
        return "\n".join(blocks)

    def execute(self, action: str, params: Optional[Dict[str, Any]] = None) -> str:
        """
        根据工具名与参数字典调度执行具体工具，统一返回字符串化结果供 Agent 写入观察记忆。
        """
        if action not in self._tools:
            available = ", ".join(self._tools.keys())
            return f"执行失败：未找到名为 `{action}` 的工具。可用工具有：{available}"

        func = self._tools[action]
        safe_params = params if isinstance(params, dict) else {}

        # 过滤掉函数签名之外的多余参数，防止 LLM 多传字段导致 TypeError
        sig = inspect.signature(func)
        accepted = {
            k: v for k, v in safe_params.items() if k in sig.parameters
        }

        try:
            result = func(**accepted)
            if isinstance(result, str):
                return result
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as exc:
            return f"工具 `{action}` 执行出错：{exc}"


def build_default_tool_registry(memory: MemoryManager, default_user_id: str = "default_user") -> ToolRegistry:
    """
    为指定会话构建并注册全部业务 CRUD 与 RAG 检索工具。
    通过闭包绑定当前用户的 MemoryManager 与默认 user_id。
    """
    registry = ToolRegistry()

    @tool()
    def create_todo(
        title: str,
        time: str = "全天规划",
        user_id: str = default_user_id,
        category: str = "其他",
        todo_date: Optional[str] = None,
        start_at: Optional[str] = None,
        end_at: Optional[str] = None,
        all_day: bool = False,
        priority: str = "mid",
        location: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        向 MySQL 数据库写入一条新的待办事项。
        参数:
            title (str): 待办事项标题（必填，例如 "复习高数微积分"）。
            time (str): 待办执行时间或时段展示文本（例如 "15:00 - 16:00"，全天用 "全天规划"）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            category (str): 待办分类，可选 "学习"、"生活"、"工作"、"其他"。
            todo_date (str): 待办日期，格式 YYYY-MM-DD（例如 "2026-12-17"）。
            start_at (str): 开始时间，格式 YYYY-MM-DDTHH:MM:SS（可选）。
            end_at (str): 结束时间，格式 YYYY-MM-DDTHH:MM:SS（可选）。
            all_day (bool): 是否全天待办，全天时 start_at/end_at 为空。
            priority (str): 优先级，可选 "high"、"mid"、"low"。
            location (str): 地点（可选）。
        """
        uid = (user_id or default_user_id).strip()
        todo_id = f"todo-{uuid.uuid4().hex[:12]}"
        now = utc_now_naive()
        clean_title = str(title).strip()
        clean_time = str(time or "").strip() or "全天规划"
        clean_category = str(category or "").strip() or "其他"
        clean_priority = str(priority or "").strip().lower() or "mid"
        if clean_priority not in ("high", "mid", "low"):
            clean_priority = "mid"
        clean_location = str(location).strip() if location else None
        if clean_location == "":
            clean_location = None

        is_all_day = _parse_bool_arg(all_day)

        parsed_todo_date = parse_date_value(todo_date)
        parsed_start = parse_datetime_value(start_at)
        parsed_end = parse_datetime_value(end_at)

        if parsed_start is None and parsed_end is None:
            range_start, range_end, range_all_day = parse_time_range(parsed_todo_date, clean_time)
            if range_all_day:
                is_all_day = True
            elif range_start is not None:
                parsed_start, parsed_end = range_start, range_end
                is_all_day = False
        elif is_all_day:
            parsed_start, parsed_end = None, None

        if is_all_day:
            parsed_start, parsed_end = None, None
        if parsed_todo_date is None and parsed_start is not None:
            parsed_todo_date = parsed_start.date()

        conflict_titles: List[str] = []
        with session_scope() as db:
            # 同用户、同日期、未完成、非全天且时间重叠的已有待办（仅提示冲突，不阻止创建）
            if parsed_todo_date is not None and parsed_start is not None and parsed_end is not None:
                conflict_stmt = (
                    select(TodoTable)
                    .where(
                        TodoTable.user_id == uid,
                        TodoTable.todo_date == parsed_todo_date,
                        TodoTable.completed.is_(False),
                        TodoTable.all_day.is_(False),
                        TodoTable.start_at.is_not(None),
                        TodoTable.end_at.is_not(None),
                        TodoTable.start_at < parsed_end,
                        TodoTable.end_at > parsed_start,
                    )
                    .order_by(TodoTable.start_at.asc())
                )
                for row in db.scalars(conflict_stmt).all():
                    if row.title:
                        conflict_titles.append(row.title)

            record = TodoTable(
                id=todo_id,
                user_id=uid,
                title=clean_title,
                status="pending",
                completed=False,
                time_range=clean_time,
                date_label=None,
                todo_date=parsed_todo_date,
                start_at=parsed_start,
                end_at=parsed_end,
                all_day=is_all_day,
                category=clean_category,
                priority=clean_priority,
                notes=None,
                location=clean_location,
                custom_category_id=None,
                custom_category_label=None,
                custom_category_color_hex=None,
                is_featured=False,
                show_on_home=False,
                created_at=now,
                updated_at=now,
            )
            db.add(record)
            todo_dict = _serialize_todo(record)

        message = f"已成功创建待办「{clean_title}」({clean_time})"
        result: Dict[str, Any] = {
            "success": True,
            "message": message,
            "todo": todo_dict,
        }
        if conflict_titles:
            result["conflict"] = conflict_titles
            result["message"] = (
                f"{message}。提示：该时间段与已有待办重叠："
                + "、".join(conflict_titles)
                + "（已照常创建）"
            )
        return result

    @tool()
    def get_pending_todos(user_id: str = default_user_id) -> Dict[str, Any]:
        """
        从 MySQL 数据库查询当前用户所有未完成的待办事项列表（返回含 id 字段，可用于后续修改或删除）。
        参数:
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
        """
        uid = (user_id or default_user_id).strip()
        pending_list: List[Dict[str, Any]] = []

        with session_scope() as db:
            stmt = (
                select(TodoTable)
                .where(TodoTable.user_id == uid, TodoTable.completed.is_(False))
                .order_by(TodoTable.created_at.desc())
            )
            rows = db.scalars(stmt).all()
            for row in rows:
                status_val = str(row.status or "pending").lower()
                if status_val in ("pending", "in_progress", "未完成", "进行中"):
                    pending_list.append(
                        {
                            "id": row.id,
                            "title": row.title,
                            "status": row.status,
                            "time_range": row.time_range,
                            "todo_date": row.todo_date.isoformat() if row.todo_date else None,
                            "category": row.category,
                            "priority": row.priority,
                            "location": row.location,
                        }
                    )

        return {
            "count": len(pending_list),
            "pending_todos": pending_list,
        }

    @tool()
    def update_todo(
        todo_id: str,
        user_id: str = default_user_id,
        title: Optional[str] = None,
        status: Optional[str] = None,
        completed: Optional[bool] = None,
        time: Optional[str] = None,
        todo_date: Optional[str] = None,
        start_at: Optional[str] = None,
        end_at: Optional[str] = None,
        all_day: Optional[bool] = None,
        category: Optional[str] = None,
        priority: Optional[str] = None,
        notes: Optional[str] = None,
        location: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        修改 MySQL 数据库中指定 todo_id 的待办事项（标题、完成状态、时间、日期、分类、优先级、备注或地点）。
        调用前请先用 get_pending_todos 或 search_todos_by_keyword 查出真实 todo_id。
        参数:
            todo_id (str): 待办主键 ID（必填，必须来自查询结果）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            title (str): 新标题（可选）。
            status (str): 新状态，可选 "pending"、"in_progress"、"completed"、"cancelled"（也支持中文如 "已完成"）。
            completed (bool): 是否已完成（可选，会与 status 自动同步）。
            time (str): 新的时间段展示文本，例如 "16:00 - 17:00" 或 "全天规划"（可选）。
            todo_date (str): 新日期，格式 YYYY-MM-DD（可选）。
            start_at (str): 开始时间，格式 YYYY-MM-DDTHH:MM:SS（可选）。
            end_at (str): 结束时间，格式 YYYY-MM-DDTHH:MM:SS（可选）。
            all_day (bool): 是否全天（可选）。
            category (str): 分类，如 "学习"、"生活"、"工作"、"其他"（可选）。
            priority (str): 优先级，可选 "high"、"mid"、"low"（可选）。
            notes (str): 备注内容（可选）。
            location (str): 地点（可选）。
        """
        uid = (user_id or default_user_id).strip()
        target_id = str(todo_id or "").strip()
        if not target_id:
            return {"success": False, "message": "更新待办失败：缺少 todo_id。"}

        with session_scope() as db:
            record = db.get(TodoTable, target_id)
            if record is None or record.user_id != uid:
                return {"success": False, "message": f"未找到属于当前用户的待办（id={target_id}）。"}

            if title is not None and str(title).strip():
                record.title = str(title).strip()
            if category is not None and str(category).strip():
                record.category = str(category).strip()
            if priority is not None:
                clean_priority = str(priority).strip().lower()
                if clean_priority in ("high", "mid", "low"):
                    record.priority = clean_priority
            if notes is not None:
                clean_notes = str(notes).strip()
                record.notes = clean_notes if clean_notes else None
            if location is not None:
                clean_location = str(location).strip()
                record.location = clean_location if clean_location else None

            date_or_range_changed = False
            if todo_date is not None:
                parsed_date = parse_date_value(todo_date)
                if parsed_date is not None or str(todo_date).strip() == "":
                    record.todo_date = parsed_date
                    date_or_range_changed = True
            if time is not None and str(time).strip():
                record.time_range = str(time).strip()
                date_or_range_changed = True

            parsed_start = parse_datetime_value(start_at) if start_at is not None else None
            parsed_end = parse_datetime_value(end_at) if end_at is not None else None
            explicit_bounds = (start_at is not None) or (end_at is not None)

            if explicit_bounds:
                if start_at is not None:
                    record.start_at = parsed_start
                if end_at is not None:
                    record.end_at = parsed_end
                if all_day is not None:
                    record.all_day = _parse_bool_arg(all_day)
            elif date_or_range_changed:
                range_start, range_end, range_all_day = parse_time_range(record.todo_date, record.time_range)
                if range_all_day:
                    record.all_day = True
                    record.start_at = None
                    record.end_at = None
                elif range_start is not None:
                    record.start_at = range_start
                    record.end_at = range_end
                    record.all_day = False
            elif all_day is not None:
                record.all_day = _parse_bool_arg(all_day)

            if record.all_day and not explicit_bounds:
                record.start_at = None
                record.end_at = None
            if todo_date is None and record.start_at is not None and record.todo_date is None:
                record.todo_date = record.start_at.date()

            if status is not None and completed is None:
                norm_status = _normalize_todo_status(str(status))
                record.status = norm_status
                record.completed = norm_status == "completed"
            elif completed is not None and status is None:
                is_done = _parse_bool_arg(completed)
                record.completed = is_done
                record.status = "completed" if is_done else "pending"
            elif status is not None and completed is not None:
                norm_status = _normalize_todo_status(str(status))
                record.status = norm_status
                record.completed = _parse_bool_arg(completed)

            record.updated_at = utc_now_naive()
            todo_dict = _serialize_todo(record)

        return {
            "success": True,
            "message": f"已更新待办「{todo_dict['title']}」（状态：{todo_dict['status']}）",
            "todo": todo_dict,
        }

    @tool()
    def delete_todo(todo_id: str, user_id: str = default_user_id) -> Dict[str, Any]:
        """
        从 MySQL 数据库中删除指定 todo_id 的待办事项。
        调用前请先用 get_pending_todos 或 search_todos_by_keyword 查出真实 todo_id。
        参数:
            todo_id (str): 要删除的待办主键 ID（必填，必须来自查询结果）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
        """
        uid = (user_id or default_user_id).strip()
        target_id = str(todo_id or "").strip()
        if not target_id:
            return {"success": False, "message": "删除待办失败：缺少 todo_id。"}

        with session_scope() as db:
            record = db.get(TodoTable, target_id)
            if record is None or record.user_id != uid:
                return {"success": False, "message": f"未找到属于当前用户的待办（id={target_id}）。"}

            deleted_title = record.title
            db.delete(record)

        return {
            "success": True,
            "deleted_id": target_id,
            "message": f"已成功删除待办「{deleted_title}」",
        }

    @tool()
    def check_today_journals(user_id: str = default_user_id) -> Dict[str, Any]:
        """
        检测当前用户今天是否已经写过日记，并返回今日已有日记详情与卡片信息。
        当用户想要新建或再写一篇今日日记时，可先调用此工具确认是否已有日记。
        参数:
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
        """
        uid = (user_id or default_user_id).strip()
        today_cn = _today_cn_date()
        with session_scope() as db:
            today_rows = _find_today_journals(db, uid)
            items = [_serialize_journal(row) for row in today_rows]

        if not items:
            return {
                "has_today_journal": False,
                "count": 0,
                "today_date": today_cn.isoformat(),
                "journals": [],
                "message": "今天还没有写过日记，可以直接新建。",
            }

        return {
            "has_today_journal": True,
            "count": len(items),
            "today_date": today_cn.isoformat(),
            "existing_journal": items[0],
            "journals": items,
            "message": (
                f"检测到今天已有 {len(items)} 篇日记（最新为《{items[0]['title']}》）。"
                "请告知用户并附带已有日记卡片，询问其希望保留原日记（或额外新建）、合并到原日记，还是删除原日记。"
            ),
        }

    @tool()
    def save_journal(
        title: str,
        content: str,
        user_id: str = default_user_id,
        mood: str = "😊",
        conflict_strategy: str = "ask",
    ) -> Dict[str, Any]:
        """
        向 MySQL 数据库保存一篇新的日记随笔，并同步建立 RAG 语义索引。
        默认 (conflict_strategy="ask") 会先检测今天是否已有日记：若已有则返回已有日记详情并询问用户保留/合并/删除；若无则直接创建。
        参数:
            title (str): 日记标题（必填，例如 "秋日午后的银杏与咖啡"）。
            content (str): 日记正文内容（必填）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            mood (str): 心情表情或简短标签（可选，默认为 "😊"）。
            conflict_strategy (str): 今日已有日记时的处理策略：
                - "ask"（默认）：若今日已有日记则暂不新建，返回 existing_journal 供确认；
                - "keep_both"：用户已确认保留原日记并额外新建一篇；
                - "merge"：将新内容合并到今日已有日记；
                - "replace"：删除今日已有日记后再新建。
        """
        uid = (user_id or default_user_id).strip()
        strategy = (conflict_strategy or "ask").strip().lower()
        if strategy not in ("ask", "keep_both", "create_new", "force", "merge", "replace"):
            strategy = "ask"

        now = utc_now_naive()
        clean_title = title.strip()
        clean_content = content.strip()
        default_tags = ["随笔", "AI助手"]

        with session_scope() as db:
            today_rows = _find_today_journals(db, uid)

            # 1) 默认模式：今日已有日记时先拦截并让 Agent 展示已有卡片、询问保留/合并/删除
            if today_rows and strategy == "ask":
                existing_items = [_serialize_journal(row) for row in today_rows]
                return {
                    "success": False,
                    "today_journal_exists": True,
                    "message": (
                        f"检测到今天已经写过日记《{existing_items[0]['title']}》，暂未直接新建。"
                        "请告诉用户今天已有日记并附带已有日记卡片（suggested_journal 使用 existing_journal 的 id/title/excerpt），"
                        "询问用户要：1）保留原日记（可选择取消或额外再新建）；2）将新内容合并到原日记；3）删除原日记后再新建。"
                    ),
                    "existing_journal": existing_items[0],
                    "existing_journals": existing_items,
                    "pending_draft": {
                        "title": clean_title,
                        "content": clean_content,
                        "mood": mood,
                    },
                }

            # 2) 合并模式：将新内容合并追加到今日最新一篇日记
            if today_rows and strategy == "merge":
                target = today_rows[0]
                old_content = (target.content or "").strip()
                if clean_content and clean_content not in old_content:
                    target.content = f"{old_content}\n\n{clean_content}".strip() if old_content else clean_content
                if mood and str(mood).strip():
                    target.mood = str(mood).strip()
                target.updated_at = now
                merged_dict = _serialize_journal(target)
                merged_id = target.id
                merged_created = merged_dict.get("created_at") or now.isoformat()
                merged_title = merged_dict["title"]
                merged_content = merged_dict["content"]
            else:
                merged_dict = None
                merged_id = ""
                merged_created = ""
                merged_title = ""
                merged_content = ""

            # 3) 替换模式：先删除今日已有日记，再创建新日记
            deleted_ids: List[str] = []
            if today_rows and strategy == "replace":
                for old_row in today_rows:
                    deleted_ids.append(old_row.id)
                    db.delete(old_row)

            if merged_dict is None:
                journal_id = f"journal-{uuid.uuid4().hex[:12]}"
                record = JournalTable(
                    id=journal_id,
                    user_id=uid,
                    title=clean_title,
                    content=clean_content,
                    image_url=None,
                    mood=mood,
                    mood_tag="心情 · AI 共创记录",
                    tags=default_tags,
                    created_at=now,
                    updated_at=now,
                )
                db.add(record)
                journal_dict = _serialize_journal(record)
            else:
                journal_id = merged_id
                journal_dict = merged_dict

        if merged_dict is not None:
            memory.long_term.upsert(
                doc_id=merged_id,
                text=f"标题：{merged_title}\n内容：{merged_content}",
                namespace="journal",
                metadata={"user_id": uid, "title": merged_title, "mood": merged_dict["mood"], "created_at": merged_created},
            )
            return {
                "success": True,
                "merged": True,
                "message": f"已将新内容合并到今日已有日记《{merged_title}》",
                "journal": merged_dict,
            }

        for old_id in deleted_ids:
            memory.long_term.delete(doc_id=old_id, namespace="journal")

        # 数据库提交成功后同步写入向量库，便于后续立即通过 RAG 检索到新日记
        memory.long_term.upsert(
            doc_id=journal_id,
            text=f"标题：{clean_title}\n内容：{clean_content}",
            namespace="journal",
            metadata={"user_id": uid, "title": clean_title, "mood": mood, "created_at": now.isoformat()},
        )
        return {
            "success": True,
            "created": True,
            "replaced": bool(deleted_ids),
            "deleted_ids": deleted_ids,
            "message": (
                f"已删除原日记并保存新日记《{clean_title}》"
                if deleted_ids
                else f"日记《{clean_title}》已保存到 MySQL 数据库"
            ),
            "journal": journal_dict,
        }

    @tool()
    def update_journal(
        journal_id: str,
        user_id: str = default_user_id,
        title: Optional[str] = None,
        content: Optional[str] = None,
        mood: Optional[str] = None,
        mood_tag: Optional[str] = None,
        weather_tag: Optional[str] = None,
        location: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        修改 MySQL 数据库中指定 journal_id 的日记内容，并同步更新向量库 RAG 索引。
        调用前请先用 search_journals_by_rag 检索并确认目标日记的真实 id（doc_id）。
        参数:
            journal_id (str): 日记主键 ID（必填，必须来自检索结果）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            title (str): 新标题（可选）。
            content (str): 新正文内容（可选）。
            mood (str): 新心情表情（可选）。
            mood_tag (str): 新心情标签（可选）。
            weather_tag (str): 新天气信息（可选）。
            location (str): 新地点（可选）。
            tags (list[str]): 新标签列表（可选）。
        """
        uid = (user_id or default_user_id).strip()
        target_id = str(journal_id or "").strip()
        if not target_id:
            return {"success": False, "message": "更新日记失败：缺少 journal_id。"}

        with session_scope() as db:
            record = db.get(JournalTable, target_id)
            if record is None or record.user_id != uid:
                return {"success": False, "message": f"未找到属于当前用户的日记（id={target_id}）。"}

            if title is not None and str(title).strip():
                record.title = str(title).strip()
            if content is not None and str(content).strip():
                record.content = str(content).strip()
            if mood is not None and str(mood).strip():
                record.mood = str(mood).strip()
            if mood_tag is not None and str(mood_tag).strip():
                record.mood_tag = str(mood_tag).strip()
            if weather_tag is not None:
                clean_weather = str(weather_tag).strip()
                record.weather_tag = clean_weather if clean_weather else None
            if location is not None:
                clean_location = str(location).strip()
                record.location = clean_location if clean_location else None
            if tags is not None:
                if isinstance(tags, list):
                    record.tags = [str(t).strip() for t in tags if str(t).strip()]
                elif isinstance(tags, str):
                    record.tags = [t.strip() for t in tags.replace("，", ",").split(",") if t.strip()]

            record.updated_at = utc_now_naive()
            journal_dict = _serialize_journal(record)

        memory.long_term.upsert(
            doc_id=target_id,
            text=f"标题：{journal_dict['title']}\n内容：{journal_dict['content']}",
            namespace="journal",
            metadata={
                "user_id": uid,
                "title": journal_dict["title"],
                "created_at": journal_dict.get("created_at") or "",
            },
        )
        return {
            "success": True,
            "message": f"已更新日记《{journal_dict['title']}》",
            "journal": journal_dict,
        }

    @tool()
    def delete_journal(journal_id: str, user_id: str = default_user_id) -> Dict[str, Any]:
        """
        从 MySQL 数据库中删除指定 journal_id 的日记，并同步清理向量库中的 RAG 语义索引。
        调用前请先用 search_journals_by_rag 检索并确认目标日记的真实 id（doc_id）。
        参数:
            journal_id (str): 要删除的日记主键 ID（必填，必须来自检索结果）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
        """
        uid = (user_id or default_user_id).strip()
        target_id = str(journal_id or "").strip()
        if not target_id:
            return {"success": False, "message": "删除日记失败：缺少 journal_id。"}

        with session_scope() as db:
            record = db.get(JournalTable, target_id)
            if record is None or record.user_id != uid:
                return {"success": False, "message": f"未找到属于当前用户的日记（id={target_id}）。"}

            deleted_title = record.title
            db.delete(record)

        vector_removed = memory.long_term.delete(doc_id=target_id, namespace="journal")
        return {
            "success": True,
            "deleted_id": target_id,
            "vector_removed": vector_removed,
            "message": f"已成功删除日记《{deleted_title}》并同步清理向量索引",
        }

    @tool()
    def search_journals_by_rag(
        query: str = "",
        user_id: str = default_user_id,
        top_k: int = 3,
        target_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        检索用户的历史日记（支持按日期过滤与 RAG 向量语义检索，返回 doc_id 即日记 journal_id）。
        参数:
            query (str): 语义查询内容（例如 "上次去咖啡店写了什么"；若按日期或查看最近日记，可传空字符串 ""）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            top_k (int): 返回最相关的日记条数，默认 3 条。
            target_date (str): 可选的目标日期（格式 YYYY-MM-DD，例如用户说“昨天”“今天”时传入对应日期）。
        """
        uid = (user_id or default_user_id).strip()
        clean_query = (query or "").strip()
        parsed_target_date = parse_date_value(target_date) if target_date else None

        with session_scope() as db:
            stmt = (
                select(JournalTable)
                .where(JournalTable.user_id == uid)
                .order_by(JournalTable.created_at.desc())
            )
            rows = db.scalars(stmt).all()
            journal_snapshots = [
                {
                    "id": row.id,
                    "title": row.title,
                    "content": row.content,
                    "mood": row.mood,
                    "mood_tag": row.mood_tag,
                    "created_dt": row.created_at,
                    "created_at": row.created_at.isoformat() if row.created_at else "",
                }
                for row in rows
            ]

        # 与数据库保持一致：清理已被外部删除的旧日记向量索引
        valid_ids = {item["id"] for item in journal_snapshots}
        for rec in memory.long_term.list_records(namespace="journal", user_id=uid):
            if rec.doc_id not in valid_ids:
                memory.long_term.delete(doc_id=rec.doc_id, namespace="journal")

        def _format_snapshot_hit(item: Dict[str, Any], score: float = 1.0) -> Dict[str, Any]:
            return {
                "doc_id": item["id"],
                "journal_id": item["id"],
                "title": item["title"],
                "mood": item["mood"],
                "mood_tag": item["mood_tag"],
                "created_at": item["created_at"],
                "text": f"标题：{item['title']}\n内容：{item['content']}",
                "score": score,
                "namespace": "journal",
                "metadata": {
                    "user_id": uid,
                    "title": item["title"],
                    "mood": item["mood"],
                    "created_at": item["created_at"],
                },
            }

        # 1. 若指定了目标日期，直接按 UTC / UTC+8 日期或标题日期精确筛选（无需等待 Embedding API）
        if parsed_target_date is not None:
            title_date_token = f"{parsed_target_date.month}月{parsed_target_date.day}日"
            date_matched: List[Dict[str, Any]] = []
            for item in journal_snapshots:
                dt = item["created_dt"]
                matched_by_dt = False
                if dt is not None:
                    matched_by_dt = (
                        dt.date() == parsed_target_date
                        or (dt + timedelta(hours=8)).date() == parsed_target_date
                    )
                matched_by_title = title_date_token in (item["title"] or "")
                if matched_by_dt or matched_by_title:
                    date_matched.append(item)

            if date_matched:
                hits = [_format_snapshot_hit(item, 1.0) for item in date_matched[:top_k]]
                return {
                    "query": query,
                    "target_date": parsed_target_date.isoformat(),
                    "matched_count": len(hits),
                    "journals": hits,
                }

            # 未精确命中该日期时，返回最近几篇日记供大模型直接核对并回复或引导用户确认
            fallback_hits = [_format_snapshot_hit(item, 0.5) for item in journal_snapshots[:top_k]]
            return {
                "query": query,
                "target_date": parsed_target_date.isoformat(),
                "matched_count": len(fallback_hits),
                "note": f"未找到日期为 {parsed_target_date.isoformat()} 的日记，以下返回最近的日记供参考。",
                "journals": fallback_hits,
            }

        # 2. 空查询或纯时间/泛词查询，直接按最新顺序返回
        generic_queries = {"", "最近", "最新", "今天", "昨天", "日记", "全部日记", "我的日记"}
        if clean_query in generic_queries:
            recent_hits = [_format_snapshot_hit(item, 1.0) for item in journal_snapshots[:top_k]]
            return {
                "query": query,
                "matched_count": len(recent_hits),
                "journals": recent_hits,
            }

        # 3. 语义 RAG 检索：批量增量更新向量库（跳过未变更的日记，避免重复 Embedding 请求）
        memory.long_term.upsert_many(
            [
                (
                    item["id"],
                    f"标题：{item['title']}\n内容：{item['content']}",
                    "journal",
                    {
                        "user_id": uid,
                        "title": item["title"],
                        "mood": item["mood"],
                        "created_at": item["created_at"],
                    },
                )
                for item in journal_snapshots
            ]
        )

        hits = memory.long_term.search(
            query=clean_query,
            namespace="journal",
            top_k=top_k,
            min_score=0.0,
            user_id=uid,
        )
        for h in hits:
            h.setdefault("journal_id", h.get("doc_id"))
        return {
            "query": query,
            "matched_count": len(hits),
            "journals": hits,
        }

    @tool()
    def search_todos_by_keyword(query: str, user_id: str = default_user_id) -> Dict[str, Any]:
        """
        对 MySQL 中当前用户的待办事项进行快速关键词匹配检索（返回含 id 字段，可用于后续修改或删除）。
        参数:
            query (str): 检索关键词（例如 "高数"、"咖啡"、"评审"；传空字符串可列出近期全部待办）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
        """
        uid = (user_id or default_user_id).strip()
        keywords = [kw.strip().lower() for kw in (query or "").replace("，", " ").split() if kw.strip()]
        matched: List[Dict[str, Any]] = []

        with session_scope() as db:
            stmt = (
                select(TodoTable)
                .where(TodoTable.user_id == uid)
                .order_by(TodoTable.created_at.desc())
            )
            rows = db.scalars(stmt).all()
            for row in rows:
                haystack = f"{row.title or ''} {row.category or ''} {row.notes or ''} {row.location or ''}".lower()
                if not keywords or any(kw in haystack for kw in keywords):
                    matched.append(
                        {
                            "id": row.id,
                            "title": row.title,
                            "status": row.status,
                            "completed": bool(row.completed),
                            "time_range": row.time_range,
                            "todo_date": row.todo_date.isoformat() if row.todo_date else None,
                            "category": row.category,
                            "priority": row.priority,
                            "notes": row.notes,
                            "location": row.location,
                        }
                    )

        return {
            "query": query,
            "matched_count": len(matched),
            "todos": matched,
        }

    @tool()
    def recall_long_term_memory(
        query: str,
        user_id: str = default_user_id,
        top_k: int = 5,
    ) -> Dict[str, Any]:
        """
        从按 user_id 跨会话共享的长期记忆系统（MySQL user_memories + 向量库）中检索用户的个人事实、姓名称呼、偏好习惯与历史发言。
        参数:
            query (str): 要回忆的线索或主题（例如 "我叫什么"、"喜欢喝什么咖啡"、"学习习惯"）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            top_k (int): 返回最相关的记忆条数，默认 5 条。
        """
        uid = (user_id or default_user_id).strip()
        memory.ensure_user_loaded(uid)

        fact_records = memory.long_term.list_records(namespace="memory", user_id=uid, memory_type="fact")
        fact_records.sort(
            key=lambda r: (int(r.metadata.get("importance") or 5), str(r.metadata.get("created_at") or "")),
            reverse=True,
        )
        facts = [
            {
                "doc_id": rec.doc_id,
                "text": rec.text,
                "fact_key": rec.metadata.get("fact_key"),
                "importance": rec.metadata.get("importance"),
            }
            for rec in fact_records[:12]
        ]

        clean_query = (query or "").strip()
        hits = memory.long_term.search(
            query=clean_query,
            namespace="memory",
            top_k=top_k,
            min_score=0.05,
            user_id=uid,
        )

        # 补充简单子串兜底，避免短查询词（如“名字”“小明”）因分词或阈值漏召回
        seen_ids = {h.get("doc_id") for h in hits}
        if clean_query:
            tokens = [t for t in clean_query.replace("？", " ").replace("?", " ").split() if len(t) >= 2]
            for rec in memory.long_term.list_records(namespace="memory", user_id=uid):
                if rec.doc_id in seen_ids:
                    continue
                if clean_query in rec.text or any(tok in rec.text for tok in tokens):
                    hits.append(
                        {
                            "doc_id": rec.doc_id,
                            "text": rec.text,
                            "score": 0.5,
                            "namespace": rec.namespace,
                            "metadata": rec.metadata,
                        }
                    )
                    seen_ids.add(rec.doc_id)
                    if len(hits) >= top_k:
                        break

        return {
            "query": query,
            "user_id": uid,
            "facts": facts,
            "memories": hits[:top_k],
        }

    @tool()
    def save_long_term_memory(
        fact: str,
        user_id: str = default_user_id,
        fact_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        显式向跨会话长期记忆写入一条用户的个人事实、偏好或重要约定（持久化到 MySQL user_memories，后续任意新对话均可回忆）。
        参数:
            fact (str): 要记住的事实内容（例如 "用户的名字/称呼是：小明" 或 "用户不喜欢喝冰美式，喜欢热拿铁"）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            fact_key (str): 可选的去重事实键（如记录姓名/称呼时传 "name"）。
        """
        uid = (user_id or default_user_id).strip()
        clean_fact = str(fact or "").strip()
        if not clean_fact:
            return {"success": False, "message": "保存长期记忆失败：记忆内容不能为空。"}

        memory.ensure_user_loaded(uid)
        clean_key = str(fact_key).strip() if fact_key and str(fact_key).strip() else None
        doc_id = memory.persist_memory_entry(
            content=clean_fact,
            user_id=uid,
            memory_type="fact",
            fact_key=clean_key,
            source_role="user",
            importance=9,
        )
        return {
            "success": True,
            "memory_id": doc_id,
            "message": f"已永久记住：{clean_fact}",
        }

    for fn in (
        create_todo,
        get_pending_todos,
        search_todos_by_keyword,
        update_todo,
        delete_todo,
        check_today_journals,
        save_journal,
        search_journals_by_rag,
        update_journal,
        delete_journal,
        recall_long_term_memory,
        save_long_term_memory,
    ):
        registry.register(fn)

    return registry

