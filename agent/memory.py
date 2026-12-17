"""
混合记忆管理器模块 (MemoryManager)。
包含三层记忆架构：
1. ShortTermBuffer：短期对话记忆窗口（保留最近 N 轮对话，保障上下文连贯）。
2. VectorStore：长期语义向量库（对日记文本与历史对话进行 Embedding 向量化并支持 RAG 余弦相似度检索）。
3. WorkingMemory：工作记忆（记录当前 ReAct 任务执行过程中的中间观察、工具结果与状态）。
"""

from __future__ import annotations

import logging
import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from sqlalchemy import select

from ..database import ChatMessageTable, UserMemoryTable, session_scope, utc_now_naive

logger = logging.getLogger(__name__)


_QUESTION_MARKERS = ("?", "？", "什么", "谁", "哪", "多少", "几", "怎么", "为何", "为什么", "啥")
_GREETING_ONLY = {"你好", "您好", "hello", "hi", "hey", "嗨", "哈喽", "在吗", "在不在", "早上好", "晚上好", "下午好"}


def _looks_like_question(text: str) -> bool:
    cleaned = text.strip()
    if not cleaned:
        return True
    if cleaned.endswith(("?", "？", "吗", "呢", "嘛", "么")):
        return True
    return any(marker in cleaned for marker in _QUESTION_MARKERS)


def extract_personal_facts(text: str) -> List[Tuple[Optional[str], str, int]]:
    """
    从用户输入中轻量提取高价值个人事实（姓名/称呼、身份、偏好、习惯/目标），
    用于跨会话长期记忆持久化与准确召回。
    返回: [(fact_key, fact_text, importance), ...]
    """
    raw = (text or "").strip()
    if not raw:
        return []

    facts: List[Tuple[Optional[str], str, int]] = []
    seen_texts: Set[str] = set()

    def _add(fact_key: Optional[str], content: str, importance: int) -> None:
        cleaned = content.strip()
        if cleaned and cleaned not in seen_texts:
            seen_texts.add(cleaned)
            facts.append((fact_key, cleaned, importance))

    clauses = [c.strip() for c in re.split(r"[，。！？,.!?;；\n]+", raw) if c.strip()]
    for clause in clauses:
        if _looks_like_question(clause):
            continue

        # 1. 姓名 / 称呼
        m_name = re.search(
            r"(?:我叫|我的名字(?:是|叫)|可以叫我|请叫我|叫我|称呼我(?:为)?)\s*([^\s，。！？,.!?:：;；\"“”'’]{1,16})",
            clause,
        )
        if m_name:
            name_val = m_name.group(1).strip("呀啊哦吧呢")
            if name_val and not _looks_like_question(name_val):
                _add("name", f"用户的名字/称呼是：{name_val}", 10)
        else:
            m_en_name = re.search(r"\b(?:my name is|call me)\s+([A-Za-z][A-Za-z0-9_\- ]{0,23})", clause, re.IGNORECASE)
            if m_en_name:
                name_val = m_en_name.group(1).strip()
                if name_val:
                    _add("name", f"用户的名字/称呼是：{name_val}", 10)

        # 2. 身份 / 职业 / 专业
        m_role = re.search(
            r"(?:我(?:现在)?是(?:一名|一个)?|我在读|我在学|我的专业是|我的职业是)\s*([^，。！？\n,.!?]{2,28})",
            clause,
        )
        if m_role:
            role_val = m_role.group(0).strip()
            if len(role_val) >= 4 and not role_val.startswith("我是说"):
                _add(None, f"用户背景：{role_val}", 8)

        # 3. 偏好 / 忌口
        m_pref = re.search(
            r"(?:我(?:平时|一般|比较|最|超|很)?喜欢|我爱喝|我爱吃|我常喝|我常吃|我不喜欢|我讨厌|我对[^\s，。]{1,10}过敏)[^，。！？\n,.!?]{1,34}",
            clause,
        )
        if m_pref:
            pref_val = m_pref.group(0).strip()
            if len(pref_val) >= 4:
                _add(None, f"用户偏好/忌口：{pref_val}", 8)

        # 4. 习惯 / 近期目标
        m_goal = re.search(
            r"(?:我习惯|我每天(?:都会)?|我通常|我的目标是|我最近在(?:学|准备|备考))[^，。！？\n,.!?]{2,38}",
            clause,
        )
        if m_goal:
            goal_val = m_goal.group(0).strip()
            if len(goal_val) >= 5:
                _add(None, f"用户习惯/目标：{goal_val}", 7)

    return facts


def _is_substantive_user_turn(text: str) -> bool:
    """判断一条用户消息是否值得作为跨会话长期记忆保存（过滤纯问候与纯提问）。"""
    cleaned = (text or "").strip()
    if len(cleaned) < 4:
        return False
    if cleaned.lower() in _GREETING_ONLY:
        return False
    if _looks_like_question(cleaned) and not extract_personal_facts(cleaned):
        return False
    return True


def _cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    """计算两个向量的余弦相似度（无需强依赖第三方 C++ 库，PyCharm 开箱即用）。"""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


@dataclass
class MemoryMessage:
    role: str  # "user" | "assistant" | "system"
    content: str
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ShortTermBuffer:
    """短期记忆：滑动窗口保留最近 max_turns 条对话消息。"""

    def __init__(self, max_turns: int = 10) -> None:
        self.max_turns = max_turns
        self._messages: List[MemoryMessage] = []

    def add(self, role: str, content: str) -> None:
        self._messages.append(MemoryMessage(role=role, content=content))
        if len(self._messages) > self.max_turns:
            self._messages = self._messages[-self.max_turns :]

    def get_recent(self) -> List[MemoryMessage]:
        return list(self._messages)

    def format_text(self) -> str:
        if not self._messages:
            return "（暂无近期对话）"
        lines = []
        for msg in self._messages:
            speaker = "用户" if msg.role == "user" else "序日助手"
            lines.append(f"- {speaker}: {msg.content}")
        return "\n".join(lines)


@dataclass
class VectorRecord:
    doc_id: str
    text: str
    embedding: List[float]
    namespace: str = "memory"  # "memory" | "journal"
    metadata: Dict[str, Any] = field(default_factory=dict)


class VectorStore:
    """长期记忆向量存储：将文本向量化后保存，提供基于余弦相似度的 RAG 检索。"""

    def __init__(
        self,
        embed_fn: Callable[[str], List[float]],
        embed_many_fn: Optional[Callable[[List[str]], List[List[float]]]] = None,
    ) -> None:
        self._embed_fn = embed_fn
        self._embed_many_fn = embed_many_fn
        self._records: Dict[str, VectorRecord] = {}
        self._loaded_users: Set[str] = set()

    def upsert(
        self,
        doc_id: str,
        text: str,
        namespace: str = "memory",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """向量化并写入（若 doc_id 已存在且文本未变，仅更新 metadata，避免重复请求 Embedding）。"""
        if not text.strip():
            return
        key = f"{namespace}:{doc_id}"
        existing = self._records.get(key)
        if existing is not None and existing.text == text:
            if metadata is not None:
                existing.metadata = metadata
            return
        embedding = self._embed_fn(text)
        self._records[key] = VectorRecord(
            doc_id=doc_id,
            text=text,
            embedding=embedding,
            namespace=namespace,
            metadata=metadata or {},
        )

    def upsert_many(
        self,
        items: List[Tuple[str, str, str, Optional[Dict[str, Any]]]],
    ) -> None:
        """批量向量化并写入：(doc_id, text, namespace, metadata)，自动跳过文本未变化的已有记录。"""
        to_embed: List[Tuple[str, str, str, str, Dict[str, Any]]] = []
        for doc_id, text, namespace, metadata in items:
            if not text.strip():
                continue
            key = f"{namespace}:{doc_id}"
            existing = self._records.get(key)
            if existing is not None and existing.text == text:
                if metadata is not None:
                    existing.metadata = metadata
                continue
            to_embed.append((key, doc_id, text, namespace, metadata or {}))

        if not to_embed:
            return

        texts = [item[2] for item in to_embed]
        if self._embed_many_fn is not None:
            vectors = self._embed_many_fn(texts)
        else:
            vectors = [self._embed_fn(t) for t in texts]

        for (key, doc_id, text, namespace, meta), emb in zip(to_embed, vectors):
            self._records[key] = VectorRecord(
                doc_id=doc_id,
                text=text,
                embedding=emb,
                namespace=namespace,
                metadata=meta,
            )

    def delete(self, doc_id: str, namespace: str = "memory") -> bool:
        """从向量存储中删除指定 doc_id 的记录。"""
        key = f"{namespace}:{doc_id}"
        return self._records.pop(key, None) is not None

    def list_records(
        self,
        namespace: Optional[str] = None,
        user_id: Optional[str] = None,
        memory_type: Optional[str] = None,
    ) -> List[VectorRecord]:
        """按命名空间 / user_id / memory_type 列出向量记录。"""
        results: List[VectorRecord] = []
        for rec in self._records.values():
            if namespace and rec.namespace != namespace:
                continue
            if user_id and rec.metadata.get("user_id") not in (None, user_id):
                continue
            if memory_type and rec.metadata.get("memory_type") != memory_type:
                continue
            results.append(rec)
        return results

    def search(
        self,
        query: str,
        namespace: Optional[str] = None,
        top_k: int = 3,
        min_score: float = 0.05,
        user_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """执行向量语义相似度检索，返回按匹配分数降序排列的结果。"""
        if not query.strip() or not self._records:
            return []
        query_vec = self._embed_fn(query)
        scored: List[Dict[str, Any]] = []
        for rec in self._records.values():
            if namespace and rec.namespace != namespace:
                continue
            if user_id and rec.metadata.get("user_id") not in (None, user_id):
                continue
            score = _cosine_similarity(query_vec, rec.embedding)
            if score >= min_score:
                scored.append(
                    {
                        "doc_id": rec.doc_id,
                        "text": rec.text,
                        "score": round(score, 4),
                        "namespace": rec.namespace,
                        "metadata": rec.metadata,
                    }
                )
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]


class WorkingMemory:
    """工作记忆：记录当前单次 ReAct 任务执行中的思考轨迹、工具调用与观察结果。"""

    def __init__(self) -> None:
        self.current_task: str = ""
        self.notes: List[str] = []

    def start_task(self, task: str) -> None:
        """开启新任务时重置工作记忆。"""
        self.current_task = task
        self.notes = []

    def add_step(self, step: int, thought: str, action: Optional[str] = None, observation: Optional[str] = None) -> None:
        entry = f"[第{step}步思考] {thought}"
        if action:
            entry += f"\n[调用工具] {action}"
        if observation is not None:
            entry += f"\n[工具返回] {observation}"
        self.notes.append(entry)

    def format_text(self) -> str:
        if not self.notes:
            return "（当前任务尚未执行工具步骤）"
        return "\n\n".join(self.notes)


class MemoryManager:
    """
    混合记忆管理器：统一协调短期记忆、长期向量记忆与工作记忆。
    - short_term / working 按会话隔离；
    - long_term 支持按 user_id 跨会话共享，并从 MySQL user_memories 持久化与加载。
    """

    def __init__(
        self,
        embed_fn: Callable[[str], List[float]],
        short_term_limit: int = 10,
        long_term: Optional[VectorStore] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> None:
        self.short_term = ShortTermBuffer(max_turns=short_term_limit)
        self.long_term = long_term if long_term is not None else VectorStore(embed_fn=embed_fn)
        self.working = WorkingMemory()
        self.user_id = (user_id or "default_user").strip() or "default_user"
        self.session_id = session_id
        self._seq = 0

    def ensure_user_loaded(self, user_id: Optional[str] = None) -> None:
        """
        从 MySQL user_memories（以及尚未回填的历史 chat_messages）加载该用户的跨会话长期记忆。
        每个 user_id 在当前进程内仅冷启动加载一次。
        """
        uid = (user_id or self.user_id).strip() or "default_user"
        if uid in self.long_term._loaded_users:
            return

        try:
            with session_scope() as db:
                mem_stmt = (
                    select(UserMemoryTable)
                    .where(UserMemoryTable.user_id == uid)
                    .order_by(UserMemoryTable.importance.desc(), UserMemoryTable.updated_at.desc())
                    .limit(150)
                )
                mem_rows = list(db.scalars(mem_stmt).all())
                existing_contents = {row.content.strip() for row in mem_rows if row.content}
                existing_fact_keys = {row.fact_key for row in mem_rows if row.fact_key}

                # 若历史会话里已有消息但尚未进入 user_memories，自动提取关键事实并回填最近有效发言
                msg_stmt = (
                    select(ChatMessageTable)
                    .where(
                        ChatMessageTable.user_id == uid,
                        ChatMessageTable.role == "user",
                    )
                    .order_by(ChatMessageTable.created_at.desc(), ChatMessageTable.id.desc())
                    .limit(40)
                )
                msg_rows = list(db.scalars(msg_stmt).all())
                now = utc_now_naive()
                backfilled_turns = 0
                for msg in reversed(msg_rows):
                    text = (msg.text or "").strip()
                    if not text:
                        continue
                    for fact_key, fact_text, importance in extract_personal_facts(text):
                        if fact_text in existing_contents:
                            continue
                        if fact_key and fact_key in existing_fact_keys:
                            continue
                        new_row = UserMemoryTable(
                            id=f"mem-{uuid.uuid4().hex[:14]}",
                            user_id=uid,
                            session_id=msg.session_id,
                            memory_type="fact",
                            fact_key=fact_key,
                            content=fact_text,
                            source_role="user",
                            importance=importance,
                            created_at=msg.created_at or now,
                            updated_at=now,
                        )
                        db.add(new_row)
                        mem_rows.append(new_row)
                        existing_contents.add(fact_text)
                        if fact_key:
                            existing_fact_keys.add(fact_key)

                    turn_text = f"用户: {text}"
                    if backfilled_turns < 20 and _is_substantive_user_turn(text) and turn_text not in existing_contents:
                        new_turn = UserMemoryTable(
                            id=f"mem-{uuid.uuid4().hex[:14]}",
                            user_id=uid,
                            session_id=msg.session_id,
                            memory_type="turn",
                            fact_key=None,
                            content=turn_text,
                            source_role="user",
                            importance=5,
                            created_at=msg.created_at or now,
                            updated_at=now,
                        )
                        db.add(new_turn)
                        mem_rows.append(new_turn)
                        existing_contents.add(turn_text)
                        backfilled_turns += 1

                snapshots = [
                    {
                        "id": row.id,
                        "content": row.content,
                        "memory_type": row.memory_type,
                        "fact_key": row.fact_key,
                        "session_id": row.session_id,
                        "importance": int(row.importance or 5),
                        "created_at": row.created_at.isoformat() if row.created_at else "",
                    }
                    for row in mem_rows
                ]

            self.long_term.upsert_many(
                [
                    (
                        item["id"],
                        item["content"],
                        "memory",
                        {
                            "user_id": uid,
                            "memory_type": item["memory_type"],
                            "fact_key": item["fact_key"],
                            "session_id": item["session_id"],
                            "importance": item["importance"],
                            "created_at": item["created_at"],
                        },
                    )
                    for item in snapshots
                ]
            )
            self.long_term._loaded_users.add(uid)
        except Exception as exc:
            logger.debug("加载用户长期记忆跳过（可能尚未初始化数据库）: %s", exc)

    def persist_memory_entry(
        self,
        content: str,
        user_id: Optional[str] = None,
        memory_type: str = "fact",
        fact_key: Optional[str] = None,
        session_id: Optional[str] = None,
        source_role: str = "user",
        importance: int = 8,
    ) -> str:
        """将一条长期记忆/个人事实写入共享向量库并持久化到 MySQL user_memories。"""
        uid = (user_id or self.user_id).strip() or "default_user"
        sid = session_id if session_id is not None else self.session_id
        cleaned = content.strip()
        if not cleaned:
            return ""

        doc_id: Optional[str] = None
        now = utc_now_naive()
        try:
            with session_scope() as db:
                existing: Optional[UserMemoryTable] = None
                if fact_key:
                    existing = db.scalar(
                        select(UserMemoryTable).where(
                            UserMemoryTable.user_id == uid,
                            UserMemoryTable.fact_key == fact_key,
                        )
                    )
                if existing is None:
                    existing = db.scalar(
                        select(UserMemoryTable).where(
                            UserMemoryTable.user_id == uid,
                            UserMemoryTable.memory_type == memory_type,
                            UserMemoryTable.content == cleaned,
                        )
                    )

                if existing is not None:
                    existing.content = cleaned
                    existing.session_id = sid or existing.session_id
                    existing.importance = max(int(existing.importance or 5), importance)
                    existing.updated_at = now
                    doc_id = existing.id
                else:
                    doc_id = f"mem-{uuid.uuid4().hex[:14]}"
                    db.add(
                        UserMemoryTable(
                            id=doc_id,
                            user_id=uid,
                            session_id=sid,
                            memory_type=memory_type,
                            fact_key=fact_key,
                            content=cleaned,
                            source_role=source_role,
                            importance=importance,
                            created_at=now,
                            updated_at=now,
                        )
                    )
        except Exception as exc:
            logger.debug("持久化长期记忆到 MySQL 失败（回退仅内存）: %s", exc)

        if not doc_id:
            self._seq += 1
            doc_id = f"{memory_type}-{fact_key or self._seq}"

        self.long_term.upsert(
            doc_id=doc_id,
            text=cleaned,
            namespace="memory",
            metadata={
                "user_id": uid,
                "memory_type": memory_type,
                "fact_key": fact_key,
                "session_id": sid,
                "importance": importance,
                "created_at": now.isoformat(),
            },
        )
        return doc_id

    def add(
        self,
        content: str,
        role: str = "user",
        persist_long_term: bool = True,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        向记忆系统写入信息：
        - 所有对话消息进入当前会话 ShortTermBuffer；
        - 用户消息自动提取关键个人事实（姓名/偏好/身份/习惯）并持久化到 user_memories；
        - 有实质内容的用户陈述也同步写入跨会话共享的 VectorStore。
        """
        self.short_term.add(role=role, content=content)
        if not persist_long_term or not content.strip():
            return

        meta = metadata or {}
        uid = str(meta.get("user_id") or self.user_id).strip() or "default_user"
        sid = meta.get("session_id") or self.session_id
        self.ensure_user_loaded(uid)

        if role == "user":
            for fact_key, fact_text, importance in extract_personal_facts(content):
                self.persist_memory_entry(
                    content=fact_text,
                    user_id=uid,
                    memory_type="fact",
                    fact_key=fact_key,
                    session_id=sid,
                    source_role="user",
                    importance=importance,
                )

            if _is_substantive_user_turn(content):
                self.persist_memory_entry(
                    content=f"用户: {content.strip()}",
                    user_id=uid,
                    memory_type="turn",
                    fact_key=None,
                    session_id=sid,
                    source_role="user",
                    importance=5,
                )
        else:
            # 非用户发言一般保留在短期会话即可；仅当显式指定 persist_long_term 且非泛化回复时才写入
            prefix = "助手"
            self._seq += 1
            self.long_term.upsert(
                doc_id=f"turn-{self._seq}",
                text=f"{prefix}: {content.strip()}",
                namespace="memory",
                metadata={"role": role, "user_id": uid, "session_id": sid, "memory_type": "turn", **meta},
            )

    def retrieve(self, query: str, top_k: int = 5, user_id: Optional[str] = None) -> str:
        """
        合并当前会话短期记忆、按 user_id 共享的跨会话长期记忆（个人事实 + RAG 检索）与当前工作记忆，
        组装为结构化上下文字符串供 LLM 在 _think() 阶段推理。
        """
        uid = (user_id or self.user_id).strip() or "default_user"
        self.ensure_user_loaded(uid)

        short_text = self.short_term.format_text()

        fact_records = self.long_term.list_records(namespace="memory", user_id=uid, memory_type="fact")
        fact_records.sort(
            key=lambda r: (int(r.metadata.get("importance") or 5), str(r.metadata.get("created_at") or "")),
            reverse=True,
        )
        fact_lines = [f"- [个人档案] {rec.text}" for rec in fact_records[:12]]
        fact_doc_ids = {rec.doc_id for rec in fact_records[:12]}

        long_hits = self.long_term.search(query=query, namespace="memory", top_k=top_k, min_score=0.05, user_id=uid)
        rag_lines = [
            f"- (相关度 {hit['score']}) {hit['text']}"
            for hit in long_hits
            if hit.get("doc_id") not in fact_doc_ids
        ]

        long_parts: List[str] = []
        if fact_lines:
            long_parts.append("\n".join(fact_lines))
        if rag_lines:
            long_parts.append("\n".join(rag_lines))
        long_text = "\n".join(long_parts) if long_parts else "（暂无高度相关的长期历史记忆）"

        working_text = self.working.format_text()

        return (
            f"【1. 短期对话记忆（当前会话最近交互）】\n{short_text}\n\n"
            f"【2. 跨会话长期记忆与个人事实（用户 {uid} 共享）】\n{long_text}\n\n"
            f"【3. 当前任务工作记忆（ReAct 中间状态）】\n{working_text}"
        )

