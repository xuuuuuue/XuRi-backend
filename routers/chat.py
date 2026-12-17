"""
AI 对话路由模块 (前缀 /xuri/chat)。
接收前端消息后，装载对应用户+会话的混合记忆、工具注册表与 ReAct Agent，执行多步思考与工具调用，
并将会话与消息持久化到 MySQL (chat_sessions / chat_messages)。
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..agent.agent import JournalAgent
from ..agent.llm import LLMClient
from ..agent.memory import MemoryManager, VectorStore
from ..agent.tools import build_default_tool_registry
from ..database import (
    ChatMessageTable,
    ChatSessionTable,
    get_db,
    session_scope,
    utc_now_naive,
)
from ..models.chat import (
    ChatMessageResponse,
    ChatRequest,
    ChatResponse,
    ChatSessionResponse,
    SuggestedJournalCard,
    SuggestedTodoCard,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/xuri/chat", tags=["AI Chat 智能助手"])

# 长期向量库按 user_id 跨会话共享；短期滑窗与工作记忆按 (user_id, session_id) 隔离
_USER_LONG_TERMS: Dict[str, VectorStore] = {}
_USER_MEMORIES: Dict[Tuple[str, str], MemoryManager] = {}
_SHARED_LLM = LLMClient()


def _get_user_long_term(user_id: str) -> VectorStore:
    if user_id not in _USER_LONG_TERMS:
        _USER_LONG_TERMS[user_id] = VectorStore(
            embed_fn=_SHARED_LLM.embed,
            embed_many_fn=_SHARED_LLM.embed_many,
        )
    return _USER_LONG_TERMS[user_id]


def _get_session_memory(user_id: str, session_id: str) -> MemoryManager:
    shared_long_term = _get_user_long_term(user_id)
    key = (user_id, session_id)
    if key not in _USER_MEMORIES:
        _USER_MEMORIES[key] = MemoryManager(
            embed_fn=_SHARED_LLM.embed,
            short_term_limit=12,
            long_term=shared_long_term,
            user_id=user_id,
            session_id=session_id,
        )
    return _USER_MEMORIES[key]


def _card_to_json(card: Any) -> Optional[Dict[str, Any]]:
    if card is None:
        return None
    if hasattr(card, "model_dump"):
        return card.model_dump()
    if isinstance(card, dict):
        return card
    return None


def _ensure_session_row(session_id: str, user_id: str) -> None:
    """若 chat_sessions 中不存在该 session_id，先插入一行默认会话。"""
    try:
        with session_scope() as db:
            existing = db.get(ChatSessionTable, session_id)
            if existing is None:
                now = utc_now_naive()
                db.add(
                    ChatSessionTable(
                        id=session_id,
                        user_id=user_id,
                        title="新的手账对话",
                        last_message_preview=None,
                        message_count=0,
                        status="active",
                        created_at=now,
                        updated_at=now,
                    )
                )
    except SQLAlchemyError as exc:
        logger.exception("初始化聊天会话失败: %s", exc)
        raise HTTPException(status_code=500, detail="初始化聊天会话失败，请检查 MySQL 连接与表结构") from exc


def _load_recent_messages(session_id: str, limit: int = 12) -> List[ChatMessageTable]:
    """按 created_at 降序取最近 limit 条，再反转为升序供短期记忆预热。"""
    try:
        with session_scope() as db:
            stmt = (
                select(ChatMessageTable)
                .where(ChatMessageTable.session_id == session_id)
                .order_by(ChatMessageTable.created_at.desc(), ChatMessageTable.id.desc())
                .limit(limit)
            )
            rows = list(db.scalars(stmt).all())
        rows.reverse()
        return rows
    except SQLAlchemyError as exc:
        logger.exception("读取历史消息失败: %s", exc)
        return []


def _persist_turn(
    session_id: str,
    user_id: str,
    user_text: str,
    answer: str,
    suggested_todo: Optional[Dict[str, Any]],
    suggested_journal: Optional[Dict[str, Any]],
) -> None:
    """持久化本轮 user / assistant 消息，并更新会话预览与消息计数。"""
    try:
        now = utc_now_naive()
        assistant_at = now + timedelta(microseconds=1)
        with session_scope() as db:
            session_row = db.get(ChatSessionTable, session_id)
            if session_row is None:
                session_row = ChatSessionTable(
                    id=session_id,
                    user_id=user_id,
                    title="新的手账对话",
                    last_message_preview=None,
                    message_count=0,
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
                db.add(session_row)

            db.add(
                ChatMessageTable(
                    id=f"msg-{uuid.uuid4().hex[:16]}",
                    session_id=session_id,
                    user_id=user_id,
                    role="user",
                    text=user_text,
                    client_msg_id=None,
                    suggested_todo=None,
                    suggested_journal=None,
                    created_at=now,
                )
            )
            db.add(
                ChatMessageTable(
                    id=f"msg-{uuid.uuid4().hex[:16]}",
                    session_id=session_id,
                    user_id=user_id,
                    role="assistant",
                    text=answer,
                    client_msg_id=None,
                    suggested_todo=suggested_todo,
                    suggested_journal=suggested_journal,
                    created_at=assistant_at,
                )
            )
            session_row.updated_at = assistant_at
            session_row.last_message_preview = answer[:100]
            session_row.message_count = int(session_row.message_count or 0) + 2
    except SQLAlchemyError as exc:
        logger.exception("持久化对话消息失败: %s", exc)


@router.post("", response_model=ChatResponse, summary="与 AI 日记待办助手对话")
async def chat_with_agent(payload: ChatRequest) -> ChatResponse:
    """
    接收用户消息并调用 ReAct Agent：
    1. 按 (user_id, session_id) 隔离记忆，确保 chat_sessions 存在；
    2. 短期记忆为空时，先从 chat_messages 预热最近 12 条，若没有再用 payload.history[-6:]；
    3. 在线程池中执行 Agent 的 ReAct 循环（避免同步 LLM/MySQL 调用阻塞异步事件循环）；
    4. 将本轮 user 消息与 assistant 回复持久化到 chat_messages 并更新 chat_sessions；
    5. 返回最终回答、思考轨迹 steps 及可选的 suggestedTodo / suggestedJournal 卡片。
    """
    user_id = payload.user_id.strip() or "default_user"
    session_id = (payload.session_id or "").strip() or f"default-{user_id}"
    user_text = payload.message.strip()

    await run_in_threadpool(_ensure_session_row, session_id, user_id)
    memory = _get_session_memory(user_id, session_id)
    await run_in_threadpool(memory.ensure_user_loaded, user_id)

    # 短期记忆预热：优先从 MySQL chat_messages 恢复最近 12 条，否则回退到前端 history
    if not memory.short_term.get_recent():
        db_rows = await run_in_threadpool(_load_recent_messages, session_id, 12)
        if db_rows:
            for row in db_rows:
                role = "user" if row.role == "user" else "assistant"
                if (row.text or "").strip():
                    memory.short_term.add(role=role, content=row.text.strip())
        elif payload.history:
            for item in payload.history[-6:]:
                role = "user" if item.role == "user" else "assistant"
                if item.text.strip():
                    memory.short_term.add(role=role, content=item.text.strip())

    tools = build_default_tool_registry(memory=memory, default_user_id=user_id)
    agent = JournalAgent(llm=_SHARED_LLM, tools=tools, memory=memory, max_iter=10)

    try:
        result = await run_in_threadpool(agent.run, user_text, user_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Agent 对话处理失败: {exc}") from exc

    answer = result["answer"]
    suggested_todo = result.get("suggestedTodo")
    suggested_journal = result.get("suggestedJournal")

    await run_in_threadpool(
        _persist_turn,
        session_id,
        user_id,
        user_text,
        answer,
        _card_to_json(suggested_todo),
        _card_to_json(suggested_journal),
    )

    return ChatResponse(
        answer=answer,
        reply=answer,
        steps=result.get("steps", []),
        suggestedTodo=suggested_todo,
        suggestedJournal=suggested_journal,
    )


@router.get("/sessions/{user_id}", response_model=List[ChatSessionResponse], summary="获取用户会话列表")
def list_chat_sessions(user_id: str, db: Session = Depends(get_db)) -> List[ChatSessionResponse]:
    """按 updated_at 倒序返回该用户的全部聊天会话。"""
    try:
        stmt = (
            select(ChatSessionTable)
            .where(ChatSessionTable.user_id == user_id)
            .order_by(ChatSessionTable.updated_at.desc(), ChatSessionTable.created_at.desc())
        )
        rows = db.scalars(stmt).all()
        return [
            ChatSessionResponse(
                id=row.id,
                user_id=row.user_id,
                title=row.title or "新的手账对话",
                last_message_preview=row.last_message_preview,
                message_count=int(row.message_count or 0),
                status=row.status or "active",
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in rows
        ]
    except SQLAlchemyError as exc:
        logger.exception("查询会话列表失败: %s", exc)
        raise HTTPException(status_code=500, detail="查询会话列表失败，请检查 MySQL 连接与表结构") from exc


@router.get(
    "/sessions/{session_id}/messages",
    response_model=List[ChatMessageResponse],
    summary="获取会话消息列表",
)
def list_session_messages(session_id: str, db: Session = Depends(get_db)) -> List[ChatMessageResponse]:
    """按 created_at 升序返回指定会话的全部消息。"""
    try:
        stmt = (
            select(ChatMessageTable)
            .where(ChatMessageTable.session_id == session_id)
            .order_by(ChatMessageTable.created_at.asc(), ChatMessageTable.id.asc())
        )
        rows = db.scalars(stmt).all()
        messages: List[ChatMessageResponse] = []
        for row in rows:
            suggested_todo = None
            if isinstance(row.suggested_todo, dict):
                try:
                    suggested_todo = SuggestedTodoCard(**row.suggested_todo)
                except Exception:
                    suggested_todo = None
            suggested_journal = None
            if isinstance(row.suggested_journal, dict):
                try:
                    suggested_journal = SuggestedJournalCard(**row.suggested_journal)
                except Exception:
                    suggested_journal = None
            messages.append(
                ChatMessageResponse(
                    id=row.id,
                    session_id=row.session_id,
                    user_id=row.user_id,
                    role=row.role,
                    text=row.text,
                    client_msg_id=row.client_msg_id,
                    suggested_todo=suggested_todo,
                    suggested_journal=suggested_journal,
                    created_at=row.created_at,
                )
            )
        return messages
    except SQLAlchemyError as exc:
        logger.exception("查询会话消息失败: %s", exc)
        raise HTTPException(status_code=500, detail="查询会话消息失败，请检查 MySQL 连接与表结构") from exc


@router.delete("/sessions/{session_id}", summary="删除会话及其消息")
def delete_chat_session(session_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """删除指定会话及其全部消息（数据库级联 + 显式清理），并清除内存缓存。"""
    try:
        record = db.get(ChatSessionTable, session_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"未找到会话: {session_id}")

        db.execute(delete(ChatMessageTable).where(ChatMessageTable.session_id == session_id))
        db.delete(record)
        db.commit()

        # 清理该会话的内存缓存
        for key in [k for k in _USER_MEMORIES if k[1] == session_id]:
            _USER_MEMORIES.pop(key, None)

        return {"success": True, "deleted_id": session_id, "message": "会话已删除"}
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("删除会话失败: %s", exc)
        raise HTTPException(status_code=500, detail="删除会话失败，请检查 MySQL 连接与表结构") from exc
