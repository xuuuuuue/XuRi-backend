"""
混合记忆管理器模块 (MemoryManager)。
包含三层记忆架构：
1. ShortTermBuffer：短期对话记忆窗口（保留最近 N 轮对话，保障上下文连贯）。
2. VectorStore：长期语义向量库（对日记文本与历史对话进行 Embedding 向量化并支持 RAG 余弦相似度检索）。
3. WorkingMemory：工作记忆（记录当前 ReAct 任务执行过程中的中间观察、工具结果与状态）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional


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

    def __init__(self, embed_fn: Callable[[str], List[float]]) -> None:
        self._embed_fn = embed_fn
        self._records: Dict[str, VectorRecord] = {}

    def upsert(
        self,
        doc_id: str,
        text: str,
        namespace: str = "memory",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """向量化并写入（若 doc_id 已存在则覆盖更新）。"""
        if not text.strip():
            return
        embedding = self._embed_fn(text)
        self._records[f"{namespace}:{doc_id}"] = VectorRecord(
            doc_id=doc_id,
            text=text,
            embedding=embedding,
            namespace=namespace,
            metadata=metadata or {},
        )

    def search(
        self,
        query: str,
        namespace: Optional[str] = None,
        top_k: int = 3,
        min_score: float = 0.05,
    ) -> List[Dict[str, Any]]:
        """执行向量语义相似度检索，返回按匹配分数降序排列的结果。"""
        if not query.strip() or not self._records:
            return []
        query_vec = self._embed_fn(query)
        scored: List[Dict[str, Any]] = []
        for rec in self._records.values():
            if namespace and rec.namespace != namespace:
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
    对外提供 add() 与 retrieve(query) 核心方法。
    """

    def __init__(
        self,
        embed_fn: Callable[[str], List[float]],
        short_term_limit: int = 10,
    ) -> None:
        self.short_term = ShortTermBuffer(max_turns=short_term_limit)
        self.long_term = VectorStore(embed_fn=embed_fn)
        self.working = WorkingMemory()
        self._seq = 0

    def add(
        self,
        content: str,
        role: str = "user",
        persist_long_term: bool = True,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        向记忆系统写入信息：
        - 所有对话消息进入 ShortTermBuffer；
        - 需要长期记住的消息（如偏好、重要陈述、日记摘要）同步向量化写入 VectorStore。
        """
        self.short_term.add(role=role, content=content)
        if persist_long_term and content.strip():
            self._seq += 1
            prefix = "用户" if role == "user" else "助手"
            self.long_term.upsert(
                doc_id=f"turn-{self._seq}",
                text=f"{prefix}: {content}",
                namespace="memory",
                metadata={"role": role, **(metadata or {})},
            )

    def retrieve(self, query: str, top_k: int = 3) -> str:
        """
        合并短期记忆、长期记忆（RAG 检索）与当前工作记忆，
        组装为结构化上下文字符串供 LLM 在 _think() 阶段推理。
        """
        short_text = self.short_term.format_text()
        long_hits = self.long_term.search(query=query, namespace="memory", top_k=top_k)
        long_text = (
            "\n".join(f"- (相关度 {hit['score']}) {hit['text']}" for hit in long_hits)
            if long_hits
            else "（暂无高度相关的长期历史记忆）"
        )
        working_text = self.working.format_text()

        return (
            f"【1. 短期对话记忆（最近交互）】\n{short_text}\n\n"
            f"【2. 长期记忆召回（RAG 向量检索）】\n{long_text}\n\n"
            f"【3. 当前任务工作记忆（ReAct 中间状态）】\n{working_text}"
        )
