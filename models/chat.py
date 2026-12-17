"""
AI 对话接口数据模型，兼容安卓客户端 AiChatClient.kt 的建议卡片结构。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ChatHistoryItem(BaseModel):
    """历史对话条目。"""

    role: str = Field(..., description="角色: user | ai | assistant")
    text: str = Field(..., description="消息文本")


class ChatRequest(BaseModel):
    """AI 对话请求体。"""

    user_id: str = Field(default="default_user", min_length=1, description="用户 ID（用于隔离记忆与 MySQL 数据）")
    session_id: Optional[str] = Field(default=None, description="会话 ID（用于会话隔离与持久化）")
    message: str = Field(..., min_length=1, description="用户输入的消息或任务指令")
    history: List[ChatHistoryItem] = Field(default_factory=list, description="可选的近期对话上下文")


class SuggestedTodoCard(BaseModel):
    """兼容安卓端 ChatCardTodo 的结构化待办卡片。"""

    id: Optional[str] = None
    title: str
    timeSlot: str = "15:00 - 16:00"
    category: str = "工作"
    priority: str = "mid"


class SuggestedJournalCard(BaseModel):
    """兼容安卓端 ChatCardJournal 的结构化日记卡片。"""

    id: Optional[str] = None
    title: str
    excerpt: str


class AgentTraceStep(BaseModel):
    """ReAct 单步轨迹日志，便于调试与前端透明展示思考过程。"""

    step: int
    thought: str
    action: Optional[str] = None
    action_input: Optional[Dict[str, Any]] = None
    observation: Optional[str] = None


class ChatResponse(BaseModel):
    """AI 对话响应体（同时提供 answer 与兼容安卓端的 reply 字段）。"""

    answer: str = Field(..., description="Agent 最终回复正文")
    reply: str = Field(..., description="与 answer 一致，兼容安卓端 AiChatClient")
    steps: List[AgentTraceStep] = Field(default_factory=list, description="ReAct 思考与工具调用轨迹")
    suggestedTodo: Optional[SuggestedTodoCard] = None
    suggestedJournal: Optional[SuggestedJournalCard] = None


class ChatSessionResponse(BaseModel):
    """聊天会话响应体。"""

    id: str = Field(..., description="会话 ID（即 session_id）")
    user_id: str = Field(..., description="所属用户 ID")
    title: str = "新的手账对话"
    last_message_preview: Optional[str] = None
    message_count: int = 0
    status: str = "active"
    created_at: datetime
    updated_at: Optional[datetime] = None


class ChatMessageResponse(BaseModel):
    """聊天消息响应体。"""

    id: str
    session_id: str
    user_id: str
    role: str
    text: str
    client_msg_id: Optional[str] = None
    suggested_todo: Optional[SuggestedTodoCard] = None
    suggested_journal: Optional[SuggestedJournalCard] = None
    created_at: datetime
