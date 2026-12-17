"""
待办 (Todo) 业务数据模型。
字段同时兼容后端核心规范 (id, user_id, title, status, created_at)
以及安卓端 TodoItem 扩展字段（时间段、日期、分类、优先级、自定义分类、地点、精选/首页展示等）。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


TodoStatusType = Literal["pending", "in_progress", "completed", "cancelled", "未完成", "进行中", "已完成", "已取消"]


class TodoCreate(BaseModel):
    """创建待办请求体。"""

    user_id: str = Field(..., min_length=1, description="所属用户 ID")
    title: str = Field(..., min_length=1, max_length=160, description="待办标题")
    status: str = Field(default="pending", description="待办状态: pending | in_progress | completed | cancelled")
    time_range: str = Field(default="全天规划", description="时间安排，例如 15:00 - 16:30")
    date_label: Optional[str] = Field(default=None, description="日期标签，例如 4月20日")
    todo_date: Optional[date] = Field(default=None, description="待办日期，例如 2026-12-17")
    start_at: Optional[datetime] = Field(default=None, description="开始时间")
    end_at: Optional[datetime] = Field(default=None, description="结束时间")
    all_day: bool = Field(default=False, description="是否全天")
    category: str = Field(default="其他", description="分类: 学习 | 生活 | 工作 | 其他")
    priority: str = Field(default="mid", description="优先级: high | mid | low")
    notes: Optional[str] = Field(default=None, description="备忘备注")
    location: Optional[str] = Field(default=None, description="地点")
    custom_category_id: Optional[str] = Field(default=None, description="自定义分类 ID")
    custom_category_label: Optional[str] = Field(default=None, description="自定义分类标题")
    custom_category_color_hex: Optional[int] = Field(default=None, description="自定义分类颜色 ARGB 值")
    is_featured: bool = Field(default=False, description="是否精选")
    show_on_home: bool = Field(default=False, description="是否在首页展示")


class TodoUpdate(BaseModel):
    """更新待办请求体（所有字段均为可选部分更新）。"""

    title: Optional[str] = Field(default=None, min_length=1, max_length=160, description="待办标题")
    status: Optional[str] = Field(default=None, description="待办状态")
    completed: Optional[bool] = Field(default=None, description="是否已完成")
    time_range: Optional[str] = Field(default=None, description="时间安排")
    date_label: Optional[str] = Field(default=None, description="日期标签")
    todo_date: Optional[date] = Field(default=None, description="待办日期")
    start_at: Optional[datetime] = Field(default=None, description="开始时间")
    end_at: Optional[datetime] = Field(default=None, description="结束时间")
    all_day: Optional[bool] = Field(default=None, description="是否全天")
    category: Optional[str] = Field(default=None, description="分类")
    priority: Optional[str] = Field(default=None, description="优先级")
    notes: Optional[str] = Field(default=None, description="备忘备注")
    location: Optional[str] = Field(default=None, description="地点")
    custom_category_id: Optional[str] = Field(default=None, description="自定义分类 ID")
    custom_category_label: Optional[str] = Field(default=None, description="自定义分类标题")
    custom_category_color_hex: Optional[int] = Field(default=None, description="自定义分类颜色 ARGB 值")
    is_featured: Optional[bool] = Field(default=None, description="是否精选")
    show_on_home: Optional[bool] = Field(default=None, description="是否在首页展示")


class TodoResponse(BaseModel):
    """待办响应体。"""

    id: str = Field(..., description="MySQL 主键 ID")
    user_id: str = Field(..., description="所属用户 ID")
    title: str
    status: str = "pending"
    completed: bool = False
    time_range: str = "全天规划"
    date_label: Optional[str] = None
    todo_date: Optional[date] = None
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    all_day: bool = False
    category: str = "其他"
    priority: str = "mid"
    notes: Optional[str] = None
    location: Optional[str] = None
    custom_category_id: Optional[str] = None
    custom_category_label: Optional[str] = None
    custom_category_color_hex: Optional[int] = None
    is_featured: bool = False
    show_on_home: bool = False
    created_at: datetime
    updated_at: Optional[datetime] = None
