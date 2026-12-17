"""
待办 (Todo) RESTful 路由模块。
统一前缀: /xuri/todos
底层全部使用 MySQL (SQLAlchemy + PyMySQL) 进行持久化读写。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..database import TodoTable, get_db, utc_now_naive
from ..models.todo import TodoCreate, TodoResponse, TodoUpdate
from ..time_utils import parse_time_range

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/xuri/todos", tags=["Todos 待办管理"])


def _is_completed_status(status_val: str) -> bool:
    return status_val.strip().lower() in ("completed", "done", "已完成")


def _row_to_todo_response(row: TodoTable) -> TodoResponse:
    """将 MySQL ORM 行对象转换为 TodoResponse 模型。"""
    status_str = str(row.status or "pending")
    completed = bool(row.completed if row.completed is not None else _is_completed_status(status_str))
    return TodoResponse(
        id=row.id,
        user_id=row.user_id,
        title=row.title,
        status=status_str,
        completed=completed,
        time_range=row.time_range or "全天规划",
        date_label=row.date_label,
        todo_date=row.todo_date,
        start_at=row.start_at,
        end_at=row.end_at,
        all_day=bool(row.all_day) if row.all_day is not None else False,
        category=row.category or "其他",
        priority=row.priority or "mid",
        notes=row.notes,
        location=row.location,
        custom_category_id=row.custom_category_id,
        custom_category_label=row.custom_category_label,
        custom_category_color_hex=row.custom_category_color_hex,
        is_featured=bool(row.is_featured) if row.is_featured is not None else False,
        show_on_home=bool(row.show_on_home) if row.show_on_home is not None else False,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.post("", response_model=TodoResponse, status_code=status.HTTP_201_CREATED, summary="创建待办")
def create_todo(payload: TodoCreate, db: Session = Depends(get_db)) -> TodoResponse:
    """在 MySQL todos 表中创建一条新待办。"""
    try:
        now = utc_now_naive()
        completed = _is_completed_status(payload.status)

        todo_date = payload.todo_date
        start_at = payload.start_at
        end_at = payload.end_at
        all_day = payload.all_day

        # 前端未显式传 start_at/end_at 时，按 todo_date + time_range 解析
        if start_at is None and end_at is None:
            parsed_start, parsed_end, parsed_all_day = parse_time_range(todo_date, payload.time_range)
            if parsed_all_day:
                all_day = True
            elif parsed_start is not None:
                start_at, end_at = parsed_start, parsed_end
                all_day = False
        elif all_day:
            start_at, end_at = None, None

        if todo_date is None and start_at is not None:
            todo_date = start_at.date()

        record = TodoTable(
            id=f"todo-{uuid.uuid4().hex[:12]}",
            user_id=payload.user_id.strip(),
            title=payload.title.strip(),
            status=payload.status,
            completed=completed,
            time_range=payload.time_range,
            date_label=payload.date_label,
            todo_date=todo_date,
            start_at=start_at,
            end_at=end_at,
            all_day=all_day,
            category=payload.category,
            priority=payload.priority,
            notes=payload.notes,
            location=payload.location,
            custom_category_id=payload.custom_category_id,
            custom_category_label=payload.custom_category_label,
            custom_category_color_hex=payload.custom_category_color_hex,
            is_featured=payload.is_featured,
            show_on_home=payload.show_on_home,
            created_at=now,
            updated_at=now,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return _row_to_todo_response(record)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("创建待办失败: %s", exc)
        raise HTTPException(status_code=500, detail="创建待办失败，请检查 MySQL 连接与表结构") from exc


@router.get("/{user_id}", response_model=List[TodoResponse], summary="获取用户全部待办")
def get_user_todos(user_id: str, db: Session = Depends(get_db)) -> List[TodoResponse]:
    """根据 user_id 从 MySQL 查询该用户的全部待办，按创建时间倒序排列。"""
    try:
        stmt = (
            select(TodoTable)
            .where(TodoTable.user_id == user_id)
            .order_by(TodoTable.created_at.desc())
        )
        rows = db.scalars(stmt).all()
        return [_row_to_todo_response(row) for row in rows]
    except SQLAlchemyError as exc:
        logger.exception("查询待办失败: %s", exc)
        raise HTTPException(status_code=500, detail="查询待办失败，请检查 MySQL 连接与表结构") from exc


@router.put("/{todo_id}", response_model=TodoResponse, summary="更新待办状态或内容")
def update_todo(todo_id: str, payload: TodoUpdate, db: Session = Depends(get_db)) -> TodoResponse:
    """根据 todo_id 更新待办状态（status / completed）及其他字段。"""
    try:
        record = db.get(TodoTable, todo_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到待办: {todo_id}")

        # 使用 exclude_unset 以支持清空字段（如 notes/start_at 传 null）
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return _row_to_todo_response(record)

        # 更新了 todo_date 或 time_range 且未显式提供 start_at/end_at 时重新解析
        date_or_range_changed = "todo_date" in updates or "time_range" in updates
        if date_or_range_changed and "start_at" not in updates and "end_at" not in updates:
            eff_date = updates.get("todo_date", record.todo_date)
            eff_range = updates.get("time_range", record.time_range)
            parsed_start, parsed_end, parsed_all_day = parse_time_range(eff_date, eff_range)
            if parsed_all_day:
                updates["all_day"] = True
                updates["start_at"] = None
                updates["end_at"] = None
            elif parsed_start is not None:
                updates["start_at"] = parsed_start
                updates["end_at"] = parsed_end
                updates["all_day"] = False

        if updates.get("all_day") is True and "start_at" not in updates and "end_at" not in updates:
            updates["start_at"] = None
            updates["end_at"] = None

        # 显式同时清空 start_at 与 end_at 且未声明 all_day 时，视为切换为全天
        if (
            "all_day" not in updates
            and "start_at" in updates
            and "end_at" in updates
            and updates["start_at"] is None
            and updates["end_at"] is None
        ):
            updates["all_day"] = True

        if (
            "start_at" in updates
            and updates["start_at"] is not None
            and "todo_date" not in updates
            and record.todo_date is None
        ):
            updates["todo_date"] = updates["start_at"].date()

        # 保持 status 与 completed 布尔字段双向同步
        if "status" in updates and "completed" not in updates:
            updates["completed"] = _is_completed_status(str(updates["status"]))
        elif "completed" in updates and "status" not in updates:
            updates["status"] = "completed" if updates["completed"] else "pending"

        for field_name, value in updates.items():
            if field_name == "title" and isinstance(value, str):
                value = value.strip()
            setattr(record, field_name, value)
        record.updated_at = utc_now_naive()

        db.commit()
        db.refresh(record)
        return _row_to_todo_response(record)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("更新待办失败: %s", exc)
        raise HTTPException(status_code=500, detail="更新待办失败，请检查 MySQL 连接与表结构") from exc


@router.delete("/{todo_id}", summary="删除待办")
def delete_todo(todo_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """根据 todo_id 从 MySQL 删除对应待办。"""
    try:
        record = db.get(TodoTable, todo_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到待办: {todo_id}")

        db.delete(record)
        db.commit()
        return {"success": True, "deleted_id": todo_id, "message": "待办已删除"}
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("删除待办失败: %s", exc)
        raise HTTPException(status_code=500, detail="删除待办失败，请检查 MySQL 连接与表结构") from exc
