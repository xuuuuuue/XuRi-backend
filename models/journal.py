"""
日记 (Journal) 业务数据模型。
字段同时兼容后端核心规范 (id, user_id, title, content, image_url, created_at)
以及安卓端 JournalEntry 扩展字段（心情、天气、标签、地点等）。
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class JournalCreate(BaseModel):
    """创建日记请求体。"""

    user_id: str = Field(..., min_length=1, description="所属用户 ID")
    title: str = Field(..., min_length=1, max_length=120, description="日记标题")
    content: str = Field(..., min_length=1, description="日记正文内容")
    image_url: Optional[str] = Field(default=None, description="配图 URL（对应安卓端 photoUrl）")
    mood: str = Field(default="😊", description="心情表情")
    mood_tag: str = Field(default="心情 · 宁静专注", description="心情标签描述")
    weather_tag: Optional[str] = Field(default="☀️ 晴朗", description="天气信息")
    tags: List[str] = Field(default_factory=list, description="日记标签列表")
    location: Optional[str] = Field(default="书房 · 静心斋", description="记录地点")


class JournalUpdate(BaseModel):
    """更新日记请求体（所有字段均为可选部分更新）。"""

    title: Optional[str] = Field(default=None, min_length=1, max_length=120, description="新标题")
    content: Optional[str] = Field(default=None, min_length=1, description="新正文")
    image_url: Optional[str] = Field(default=None, description="新配图 URL")
    mood: Optional[str] = Field(default=None, description="新心情表情")
    mood_tag: Optional[str] = Field(default=None, description="新心情标签")
    weather_tag: Optional[str] = Field(default=None, description="新天气信息")
    tags: Optional[List[str]] = Field(default=None, description="新标签列表")
    location: Optional[str] = Field(default=None, description="新地点")


class JournalResponse(BaseModel):
    """日记响应体。"""

    id: str = Field(..., description="MySQL 主键 ID")
    user_id: str = Field(..., description="所属用户 ID")
    title: str
    content: str
    image_url: Optional[str] = None
    mood: str = "😊"
    mood_tag: str = "心情 · 宁静专注"
    weather_tag: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    location: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
