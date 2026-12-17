"""
MySQL 数据库连接、ORM 表结构定义与会话管理模块 (SQLAlchemy 2.x + PyMySQL)。
支持从环境变量 MYSQL_HOST / MYSQL_PORT / MYSQL_USER / MYSQL_PASSWORD / MYSQL_DATABASE
（或完整的 DATABASE_URL）自动构建连接池，并在应用启动时自动初始化 journals 与 todos 表。
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator, List, Optional
from urllib.parse import quote_plus

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


def utc_now_naive() -> datetime:
    """返回不带 tzinfo 的 UTC 时间，适配 MySQL DATETIME 字段。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    """SQLAlchemy 声明式基类。"""


class JournalTable(Base):
    """日记表 (journals) ORM 模型。"""

    __tablename__ = "journals"

    id = Column(String(64), primary_key=True, comment="日记主键 ID")
    user_id = Column(String(128), nullable=False, index=True, comment="所属用户 ID")
    title = Column(String(120), nullable=False, comment="日记标题")
    content = Column(Text, nullable=False, comment="日记正文内容")
    image_url = Column(String(1024), nullable=True, comment="配图 URL")
    mood = Column(String(32), nullable=False, default="😊", comment="心情表情")
    mood_tag = Column(String(64), nullable=False, default="心情 · 宁静专注", comment="心情标签")
    weather_tag = Column(String(64), nullable=True, default="☀️ 晴朗", comment="天气信息")
    tags = Column(JSON, nullable=False, default=list, comment="日记标签 JSON 数组")
    location = Column(String(128), nullable=True, default="书房 · 静心斋", comment="记录地点")
    created_at = Column(DateTime, nullable=False, default=utc_now_naive, index=True, comment="创建时间(UTC)")
    updated_at = Column(DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive, comment="更新时间(UTC)")

    __table_args__ = (
        Index("idx_journals_user_created", "user_id", "created_at"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )


class TodoTable(Base):
    """待办事项表 (todos) ORM 模型。"""

    __tablename__ = "todos"

    id = Column(String(64), primary_key=True, comment="待办主键 ID")
    user_id = Column(String(128), nullable=False, index=True, comment="所属用户 ID")
    title = Column(String(160), nullable=False, comment="待办标题")
    status = Column(String(32), nullable=False, default="pending", index=True, comment="状态: pending|in_progress|completed|cancelled")
    completed = Column(Boolean, nullable=False, default=False, comment="是否已完成")
    time_range = Column(String(128), nullable=False, default="全天规划", comment="时间安排")
    date_label = Column(String(64), nullable=True, comment="日期标签")
    todo_date = Column(Date, nullable=True, comment="待办日期")
    start_at = Column(DateTime, nullable=True, comment="开始时间")
    end_at = Column(DateTime, nullable=True, comment="结束时间")
    all_day = Column(Boolean, nullable=False, default=False, comment="是否全天")
    category = Column(String(64), nullable=False, default="其他", comment="分类: 学习|生活|工作|其他")
    priority = Column(String(16), nullable=False, default="mid", comment="优先级: high|mid|low")
    notes = Column(Text, nullable=True, comment="备忘备注")
    location = Column(String(255), nullable=True, comment="地点")
    custom_category_id = Column(String(64), nullable=True, comment="自定义分类 ID")
    custom_category_label = Column(String(64), nullable=True, comment="自定义分类名称")
    custom_category_color_hex = Column(BigInteger, nullable=True, comment="自定义分类 ARGB 颜色值（使用 BIGINT 防止无符号色值溢出）")
    is_featured = Column(Boolean, nullable=False, default=False, comment="是否精选")
    show_on_home = Column(Boolean, nullable=False, default=False, comment="是否在首页展示")
    created_at = Column(DateTime, nullable=False, default=utc_now_naive, index=True, comment="创建时间(UTC)")
    updated_at = Column(DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive, comment="更新时间(UTC)")

    __table_args__ = (
        Index("idx_todos_user_created", "user_id", "created_at"),
        Index("idx_todos_user_status", "user_id", "status"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )


class ChatSessionTable(Base):
    """聊天会话表 (chat_sessions) ORM 模型，id 即 session_id。"""

    __tablename__ = "chat_sessions"

    id = Column(String(64), primary_key=True, comment="会话主键 ID（即 session_id）")
    user_id = Column(String(64), nullable=False, index=True, comment="所属用户 ID")
    title = Column(String(255), nullable=False, default="新的手账对话", comment="会话标题")
    last_message_preview = Column(String(255), nullable=True, comment="最后一条消息预览")
    message_count = Column(Integer, nullable=False, default=0, comment="消息条数")
    status = Column(String(16), nullable=False, default="active", comment="会话状态")
    created_at = Column(DateTime, nullable=False, default=utc_now_naive, comment="创建时间(UTC)")
    updated_at = Column(DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive, comment="更新时间(UTC)")

    __table_args__ = (
        Index("idx_chat_sessions_user_updated", "user_id", "updated_at"),
        Index("idx_chat_sessions_user_status", "user_id", "status"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )


class ChatMessageTable(Base):
    """聊天消息表 (chat_messages) ORM 模型。"""

    __tablename__ = "chat_messages"

    id = Column(String(64), primary_key=True, comment="消息主键 ID")
    session_id = Column(
        String(64),
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属会话 ID",
    )
    user_id = Column(String(64), nullable=False, index=True, comment="所属用户 ID")
    role = Column(String(16), nullable=False, comment="角色: user|assistant|system")
    text = Column(Text, nullable=False, comment="消息文本")
    client_msg_id = Column(String(64), nullable=True, comment="客户端消息 ID（幂等）")
    suggested_todo = Column(JSON, nullable=True, comment="建议待办卡片 JSON")
    suggested_journal = Column(JSON, nullable=True, comment="建议日记卡片 JSON")
    created_at = Column(DateTime, nullable=False, default=utc_now_naive, index=True, comment="创建时间(UTC)")

    __table_args__ = (
        Index("idx_chat_messages_session_created", "session_id", "created_at"),
        Index("idx_chat_messages_user_created", "user_id", "created_at"),
        UniqueConstraint("session_id", "client_msg_id", name="uk_chat_messages_client"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )


class UserMemoryTable(Base):
    """用户跨会话长期记忆表 (user_memories) ORM 模型。"""

    __tablename__ = "user_memories"

    id = Column(String(64), primary_key=True, comment="记忆主键 ID")
    user_id = Column(String(128), nullable=False, index=True, comment="所属用户 ID")
    session_id = Column(String(64), nullable=True, index=True, comment="来源会话 ID")
    memory_type = Column(String(32), nullable=False, default="fact", comment="记忆类型: fact|turn")
    fact_key = Column(String(64), nullable=True, comment="结构化事实键，例如 name")
    content = Column(Text, nullable=False, comment="记忆文本内容")
    source_role = Column(String(16), nullable=False, default="user", comment="来源角色: user|assistant|system")
    importance = Column(Integer, nullable=False, default=5, comment="重要度 1-10")
    created_at = Column(DateTime, nullable=False, default=utc_now_naive, index=True, comment="创建时间(UTC)")
    updated_at = Column(DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive, comment="更新时间(UTC)")

    __table_args__ = (
        Index("idx_user_memories_user_updated", "user_id", "updated_at"),
        Index("idx_user_memories_user_type", "user_id", "memory_type"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )


def _get_mysql_config() -> dict:
    """读取 MySQL 连接配置，所有敏感凭证均从环境变量读取。"""
    return {
        "host": os.getenv("MYSQL_HOST", "127.0.0.1").strip(),
        "port": int(os.getenv("MYSQL_PORT", "3306").strip()),
        "user": os.getenv("MYSQL_USER", "root").strip(),
        "password": os.getenv("MYSQL_PASSWORD", ""),
        "database": os.getenv("MYSQL_DATABASE", "XuRi_db").strip(),
        "charset": os.getenv("MYSQL_CHARSET", "utf8mb4").strip() or "utf8mb4",
    }


def build_mysql_url(include_database: bool = True) -> str:
    """构造 SQLAlchemy + PyMySQL 连接字符串。"""
    explicit_url = os.getenv("DATABASE_URL", "").strip()
    if explicit_url and include_database:
        return explicit_url

    cfg = _get_mysql_config()
    encoded_user = quote_plus(cfg["user"])
    encoded_password = quote_plus(cfg["password"])
    db_part = f"/{quote_plus(cfg['database'])}" if include_database else ""
    return (
        f"mysql+pymysql://{encoded_user}:{encoded_password}"
        f"@{cfg['host']}:{cfg['port']}{db_part}?charset={cfg['charset']}"
    )


_engine: Optional[Engine] = None
_SessionFactory: Optional[sessionmaker[Session]] = None


def get_engine() -> Engine:
    """获取或延迟创建全局 SQLAlchemy MySQL 连接池引擎。"""
    global _engine, _SessionFactory
    if _engine is None:
        _engine = create_engine(
            build_mysql_url(include_database=True),
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=10,
            max_overflow=20,
            echo=os.getenv("MYSQL_ECHO", "false").strip().lower() == "true",
        )
        _SessionFactory = sessionmaker(
            bind=_engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """获取 SQLAlchemy Session 工厂。"""
    if _SessionFactory is None:
        get_engine()
    assert _SessionFactory is not None
    return _SessionFactory


def _ensure_database_exists() -> None:
    """
    当 MYSQL_AUTO_CREATE_DB=true 时，自动执行 CREATE DATABASE IF NOT EXISTS，
    方便在 PyCharm 本地开发时免去手动建库步骤。
    """
    auto_create = os.getenv("MYSQL_AUTO_CREATE_DB", "true").strip().lower() in ("1", "true", "yes")
    if not auto_create or os.getenv("DATABASE_URL", "").strip():
        return

    cfg = _get_mysql_config()
    db_name = cfg["database"].replace("`", "")
    if not db_name:
        return

    server_engine = create_engine(build_mysql_url(include_database=False), pool_pre_ping=True)
    try:
        with server_engine.connect() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
            conn.commit()
    finally:
        server_engine.dispose()


def init_db() -> None:
    """初始化 MySQL 数据库连接并自动创建 journals / todos 数据表。"""
    _ensure_database_exists()
    engine = get_engine()
    Base.metadata.create_all(bind=engine)


def get_db() -> Iterator[Session]:
    """FastAPI 路由依赖注入：提供一次请求周期内的 MySQL 数据库会话。"""
    SessionLocal = get_session_factory()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """
    供 Agent 工具等同步模块使用的事务上下文管理器：
    正常退出自动 commit，发生异常自动 rollback，并在结束后关闭会话。
    """
    SessionLocal = get_session_factory()
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def check_db_connected() -> bool:
    """健康检查：验证当前 MySQL 连接池是否可用。"""
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def parse_tags_field(raw_tags: object) -> List[str]:
    """安全将数据库中的 tags 字段解析为字符串列表。"""
    if isinstance(raw_tags, list):
        return [str(item) for item in raw_tags]
    return []
