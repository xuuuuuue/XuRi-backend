"""
日记 (Journal) RESTful 路由模块。
统一前缀: /xuri/journals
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

from ..database import JournalTable, get_db, parse_tags_field, utc_now_naive
from ..models.journal import JournalCreate, JournalResponse, JournalUpdate

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/xuri/journals", tags=["Journals 日记管理"])


def _row_to_journal_response(row: JournalTable) -> JournalResponse:
    """将 MySQL ORM 行对象转换为 JournalResponse 模型。"""
    return JournalResponse(
        id=row.id,
        user_id=row.user_id,
        title=row.title,
        content=row.content,
        image_url=row.image_url,
        mood=row.mood or "😊",
        mood_tag=row.mood_tag or "心情 · 宁静专注",
        weather_tag=row.weather_tag,
        tags=parse_tags_field(row.tags),
        location=row.location,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.post("", response_model=JournalResponse, status_code=status.HTTP_201_CREATED, summary="创建日记")
def create_journal(payload: JournalCreate, db: Session = Depends(get_db)) -> JournalResponse:
    """在 MySQL journals 表中创建一篇新日记。"""
    try:
        now = utc_now_naive()
        record = JournalTable(
            id=f"journal-{uuid.uuid4().hex[:12]}",
            user_id=payload.user_id.strip(),
            title=payload.title.strip(),
            content=payload.content.strip(),
            image_url=payload.image_url,
            mood=payload.mood,
            mood_tag=payload.mood_tag,
            weather_tag=payload.weather_tag,
            tags=list(payload.tags),
            location=payload.location,
            created_at=now,
            updated_at=now,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return _row_to_journal_response(record)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("创建日记失败: %s", exc)
        raise HTTPException(status_code=500, detail="创建日记失败，请检查 MySQL 连接与表结构") from exc


@router.get("/{user_id}", response_model=List[JournalResponse], summary="获取用户全部日记")
def get_user_journals(user_id: str, db: Session = Depends(get_db)) -> List[JournalResponse]:
    """根据 user_id 从 MySQL 查询该用户的全部日记，按创建时间倒序排列。"""
    try:
        stmt = (
            select(JournalTable)
            .where(JournalTable.user_id == user_id)
            .order_by(JournalTable.created_at.desc())
        )
        rows = db.scalars(stmt).all()
        return [_row_to_journal_response(row) for row in rows]
    except SQLAlchemyError as exc:
        logger.exception("查询日记失败: %s", exc)
        raise HTTPException(status_code=500, detail="查询日记失败，请检查 MySQL 连接与表结构") from exc


@router.put("/{journal_id}", response_model=JournalResponse, summary="更新指定日记")
def update_journal(journal_id: str, payload: JournalUpdate, db: Session = Depends(get_db)) -> JournalResponse:
    """根据 journal_id 更新日记的标题、正文、图片或心情等字段。"""
    try:
        record = db.get(JournalTable, journal_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到日记: {journal_id}")

        # 使用 exclude_unset 以支持清空字段（image_url 传 "" 或 null 时置 None）
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return _row_to_journal_response(record)

        if "image_url" in updates:
            raw_image_url = updates["image_url"]
            if raw_image_url is None or (isinstance(raw_image_url, str) and not raw_image_url.strip()):
                updates["image_url"] = None

        for field_name, value in updates.items():
            if field_name in ("title", "content") and isinstance(value, str):
                value = value.strip()
            setattr(record, field_name, value)
        record.updated_at = utc_now_naive()

        db.commit()
        db.refresh(record)
        return _row_to_journal_response(record)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("更新日记失败: %s", exc)
        raise HTTPException(status_code=500, detail="更新日记失败，请检查 MySQL 连接与表结构") from exc


@router.delete("/{journal_id}", summary="删除指定日记")
def delete_journal(journal_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """根据 journal_id 从 MySQL 删除对应日记。"""
    try:
        record = db.get(JournalTable, journal_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到日记: {journal_id}")

        db.delete(record)
        db.commit()
        return {"success": True, "deleted_id": journal_id, "message": "日记已删除"}
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("删除日记失败: %s", exc)
        raise HTTPException(status_code=500, detail="删除日记失败，请检查 MySQL 连接与表结构") from exc
