"""
Agent 工具系统 (agent/tools.py)。
包含：
1. @tool 装饰器：自动提取函数名、类型签名与 docstring，生成供 LLM 理解的工具说明书。
2. ToolRegistry 注册表类：提供 register() 与 execute(action, params) 统一调度入口。
3. 六大核心业务与记忆工具（底层全部对接 MySQL 数据库）：
   - create_todo(title, time)
   - get_pending_todos()
   - save_journal(title, content)
   - search_journals_by_rag(query)
   - search_todos_by_keyword(query)
   - recall_long_term_memory(query)
"""

from __future__ import annotations

import inspect
import json
import uuid
from functools import wraps
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select

from ..database import JournalTable, TodoTable, session_scope, utc_now_naive
from ..time_utils import parse_date_value, parse_datetime_value, parse_time_range
from .memory import MemoryManager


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

        if isinstance(all_day, bool):
            is_all_day = all_day
        else:
            is_all_day = str(all_day).strip().lower() in ("1", "true", "yes", "是")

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

        message = f"已成功创建待办「{clean_title}」({clean_time})"
        result: Dict[str, Any] = {
            "success": True,
            "message": message,
            "todo": {
                "id": todo_id,
                "user_id": uid,
                "title": clean_title,
                "status": "pending",
                "completed": False,
                "time_range": clean_time,
                "date_label": None,
                "todo_date": parsed_todo_date.isoformat() if parsed_todo_date else None,
                "start_at": parsed_start.isoformat() if parsed_start else None,
                "end_at": parsed_end.isoformat() if parsed_end else None,
                "all_day": is_all_day,
                "category": clean_category,
                "priority": clean_priority,
                "notes": None,
                "location": clean_location,
                "custom_category_id": None,
                "custom_category_label": None,
                "custom_category_color_hex": None,
                "is_featured": False,
                "show_on_home": False,
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
            },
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
        从 MySQL 数据库查询当前用户所有未完成的待办事项列表。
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
                            "category": row.category,
                        }
                    )

        return {
            "count": len(pending_list),
            "pending_todos": pending_list,
        }

    @tool()
    def save_journal(
        title: str,
        content: str,
        user_id: str = default_user_id,
        mood: str = "😊",
    ) -> Dict[str, Any]:
        """
        向 MySQL 数据库保存一篇新的日记随笔，并同步建立 RAG 语义索引。
        参数:
            title (str): 日记标题（必填，例如 "秋日午后的银杏与咖啡"）。
            content (str): 日记正文内容（必填）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            mood (str): 心情表情或简短标签（可选，默认为 "😊"）。
        """
        uid = (user_id or default_user_id).strip()
        journal_id = f"journal-{uuid.uuid4().hex[:12]}"
        now = utc_now_naive()
        clean_title = title.strip()
        clean_content = content.strip()
        default_tags = ["随笔", "AI助手"]

        with session_scope() as db:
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

        # 数据库提交成功后同步写入向量库，便于后续立即通过 RAG 检索到新日记
        memory.long_term.upsert(
            doc_id=journal_id,
            text=f"标题：{clean_title}\n内容：{clean_content}",
            namespace="journal",
            metadata={"user_id": uid, "title": clean_title, "created_at": now.isoformat()},
        )
        return {
            "success": True,
            "message": f"日记《{clean_title}》已保存到 MySQL 数据库",
            "journal": {
                "id": journal_id,
                "user_id": uid,
                "title": clean_title,
                "content": clean_content,
                "image_url": None,
                "mood": mood,
                "mood_tag": "心情 · AI 共创记录",
                "tags": default_tags,
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
            },
        }

    @tool()
    def search_journals_by_rag(
        query: str,
        user_id: str = default_user_id,
        top_k: int = 3,
    ) -> Dict[str, Any]:
        """
        使用 RAG（向量语义检索）从 MySQL 日记表中检索与查询问题最相关的历史日记。
        参数:
            query (str): 语义查询内容（例如 "上次去咖啡店写了什么" 或 "感到焦虑的那天"）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            top_k (int): 返回最相关的日记条数，默认 3 条。
        """
        uid = (user_id or default_user_id).strip()

        with session_scope() as db:
            stmt = select(JournalTable).where(JournalTable.user_id == uid)
            rows = db.scalars(stmt).all()
            journal_snapshots = [
                {
                    "id": row.id,
                    "title": row.title,
                    "content": row.content,
                    "created_at": row.created_at.isoformat() if row.created_at else "",
                }
                for row in rows
            ]

        for item in journal_snapshots:
            memory.long_term.upsert(
                doc_id=item["id"],
                text=f"标题：{item['title']}\n内容：{item['content']}",
                namespace="journal",
                metadata={
                    "user_id": uid,
                    "title": item["title"],
                    "created_at": item["created_at"],
                },
            )

        hits = memory.long_term.search(query=query, namespace="journal", top_k=top_k, min_score=0.0)
        # 仅保留属于当前用户的日记结果
        user_hits = [h for h in hits if h.get("metadata", {}).get("user_id") == uid][:top_k]
        return {
            "query": query,
            "matched_count": len(user_hits),
            "journals": user_hits,
        }

    @tool()
    def search_todos_by_keyword(query: str, user_id: str = default_user_id) -> Dict[str, Any]:
        """
        对 MySQL 中当前用户的待办事项进行快速关键词匹配检索（待办文本较短，适合直接关键词过滤）。
        参数:
            query (str): 检索关键词（例如 "高数"、"咖啡"、"评审"）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
        """
        uid = (user_id or default_user_id).strip()
        keywords = [kw.strip().lower() for kw in query.replace("，", " ").split() if kw.strip()]
        matched: List[Dict[str, Any]] = []

        with session_scope() as db:
            stmt = (
                select(TodoTable)
                .where(TodoTable.user_id == uid)
                .order_by(TodoTable.created_at.desc())
            )
            rows = db.scalars(stmt).all()
            for row in rows:
                haystack = f"{row.title or ''} {row.category or ''} {row.notes or ''}".lower()
                if not keywords or any(kw in haystack for kw in keywords):
                    matched.append(
                        {
                            "id": row.id,
                            "title": row.title,
                            "status": row.status,
                            "time_range": row.time_range,
                            "category": row.category,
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
        top_k: int = 3,
    ) -> Dict[str, Any]:
        """
        从混合记忆系统的长期向量库中检索用户的个人偏好、作息习惯与历史对话记忆。
        参数:
            query (str): 要回忆的线索或主题（例如 "喜欢喝什么咖啡"、"学习习惯"）。
            user_id (str): 所属用户 ID（默认自动填入当前用户）。
            top_k (int): 返回最相关的记忆条数，默认 3 条。
        """
        hits = memory.long_term.search(query=query, namespace="memory", top_k=top_k, min_score=0.05)
        return {
            "query": query,
            "user_id": user_id or default_user_id,
            "memories": hits,
        }

    for fn in (
        create_todo,
        get_pending_todos,
        save_journal,
        search_journals_by_rag,
        search_todos_by_keyword,
        recall_long_term_memory,
    ):
        registry.register(fn)

    return registry
