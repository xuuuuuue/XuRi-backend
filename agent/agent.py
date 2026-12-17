"""
Agent 核心循环模块 (ReAct 模式: Thought -> Action -> Observation)。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from ..models.chat import AgentTraceStep, SuggestedJournalCard, SuggestedTodoCard
from .llm import LLMClient
from .memory import MemoryManager
from .prompt import build_system_prompt
from .tools import ToolRegistry


class JournalAgent:
    """具备 ReAct 推理循环、工具调用与三层混合记忆的日记待办 Agent。"""

    def __init__(
        self,
        llm: LLMClient,
        tools: ToolRegistry,
        memory: MemoryManager,
        max_iter: int = 10,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.memory = memory
        # 防止极端情况下工具调用陷入死循环
        self.max_iter = max_iter

    def run(self, task: str, user_id: str = "default_user") -> Dict[str, Any]:
        """
        执行完整的 ReAct 对话与任务循环：
        1. 将用户 task 加入混合记忆，并初始化当前任务的工作记忆；
        2. 循环调用 _think() 让 LLM 决策是调用工具还是直接给出最终回答；
        3. 若返回中无 "action"，说明任务完成，记录最终回答并返回；
        4. 若存在 "action"，调用 _act() 执行工具并将结果写入工作记忆，进入下一轮思考。
        """
        self.memory.working.start_task(task)
        self.memory.add(
            content=task,
            role="user",
            persist_long_term=True,
            metadata={"user_id": user_id, "session_id": self.memory.session_id},
        )

        trace_steps: List[AgentTraceStep] = []
        # 记录工具实际创建/更新的条目 id 与今日已有日记兜底信息
        created_todo_id: Optional[str] = None
        created_journal_id: Optional[str] = None
        existing_journal_card: Optional[Dict[str, str]] = None
        deleted_todo_ids: Set[str] = set()
        deleted_journal_ids: Set[str] = set()

        for step_idx in range(1, self.max_iter + 1):
            response = self._think(task=task, user_id=user_id)
            thought = str(response.get("thought", "")).strip()
            action = response.get("action")

            # 如果响应中没有 action（或为 None/空字符串），说明推理完毕，直接输出最终答案
            if not action:
                answer = str(response.get("answer") or "我已经记下你的想法了，随时都可以继续找我聊聊。").strip()
                self.memory.working.add_step(step=step_idx, thought=thought)
                self.memory.add(
                    content=answer,
                    role="assistant",
                    persist_long_term=False,
                    metadata={"user_id": user_id, "session_id": self.memory.session_id},
                )
                trace_steps.append(AgentTraceStep(step=step_idx, thought=thought))

                suggested_todo = self._parse_suggested_todo(response.get("suggested_todo"))
                suggested_journal = self._parse_suggested_journal(response.get("suggested_journal"))

                # 若执行过删除且未再重建，避免误返已删除条目 id
                if suggested_todo is not None and suggested_todo.id and suggested_todo.id in deleted_todo_ids:
                    suggested_todo = None
                if suggested_journal is not None and suggested_journal.id and suggested_journal.id in deleted_journal_ids:
                    suggested_journal = None

                # LLM 未给出 id 时用工具返回的真实 id 兜底，绝不编造
                if suggested_todo is not None and not suggested_todo.id and created_todo_id:
                    suggested_todo.id = created_todo_id
                if suggested_journal is not None and not suggested_journal.id:
                    if created_journal_id:
                        suggested_journal.id = created_journal_id
                    elif existing_journal_card is not None:
                        suggested_journal.id = existing_journal_card["id"]

                # 当检测到今日已有日记并询问用户时，兜底附带已有日记卡片
                if suggested_journal is None and existing_journal_card is not None:
                    suggested_journal = SuggestedJournalCard(
                        id=existing_journal_card["id"],
                        title=existing_journal_card["title"],
                        excerpt=existing_journal_card["excerpt"],
                    )

                return {
                    "answer": answer,
                    "steps": trace_steps,
                    "suggestedTodo": suggested_todo,
                    "suggestedJournal": suggested_journal,
                }

            # 存在 action，则进入行动阶段 (_act)
            action_name = str(action).strip()
            raw_input = response.get("action_input")
            action_params: Dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}

            observation = self._act(action=action_name, action_input=action_params, user_id=user_id)
            signals = self._extract_tool_signals(observation)
            if signals["todo_id"]:
                created_todo_id = signals["todo_id"]
                deleted_todo_ids.discard(signals["todo_id"])
            if signals["journal_id"]:
                created_journal_id = signals["journal_id"]
                existing_journal_card = None
                deleted_journal_ids.discard(signals["journal_id"])
            if signals["existing_journal"]:
                existing_journal_card = signals["existing_journal"]
            if signals["deleted_todo_id"]:
                d_tid = signals["deleted_todo_id"]
                deleted_todo_ids.add(d_tid)
                if created_todo_id == d_tid:
                    created_todo_id = None
            if signals["deleted_journal_id"]:
                d_jid = signals["deleted_journal_id"]
                deleted_journal_ids.add(d_jid)
                if created_journal_id == d_jid:
                    created_journal_id = None
                if existing_journal_card and existing_journal_card.get("id") == d_jid:
                    existing_journal_card = None

            self.memory.working.add_step(
                step=step_idx,
                thought=thought,
                action=f"{action_name}({action_params})",
                observation=observation,
            )
            trace_steps.append(
                AgentTraceStep(
                    step=step_idx,
                    thought=thought,
                    action=action_name,
                    action_input=action_params,
                    observation=observation,
                )
            )

        # 超出最大迭代轮次保护兜底
        fallback_answer = "我已经尽力为你梳理到这一步，但由于任务步骤较多暂先停在这里。你可以继续告诉我下一步想要调整的内容。"
        self.memory.add(content=fallback_answer, role="assistant", persist_long_term=False)
        return {
            "answer": fallback_answer,
            "steps": trace_steps,
            "suggestedTodo": None,
            "suggestedJournal": None,
        }

    def _think(self, task: str, user_id: str) -> Dict[str, Any]:
        """思考阶段：从 MemoryManager 检索三层混合上下文，并要求 LLM 返回结构化 JSON。"""
        memory_context = self.memory.retrieve(query=task, user_id=user_id)
        cn_today = (datetime.now(timezone.utc) + timedelta(hours=8)).date().isoformat()
        system_prompt = build_system_prompt(
            tools_description=self.tools.get_tools_prompt(),
            user_id=user_id,
            current_date=cn_today,
        )
        user_prompt = (
            f"### 记忆上下文\n{memory_context}\n\n"
            f"### 当前用户任务\n{task}\n\n"
            "请严格按照系统提示词中的 JSON 格式返回下一步思考与决策。"
        )
        return self.llm.chat_json(system_prompt=system_prompt, user_prompt=user_prompt)

    def _act(self, action: str, action_input: Dict[str, Any], user_id: str) -> str:
        """行动阶段：自动补全缺失的 user_id 并交由 ToolRegistry 执行具体工具。"""
        enriched_params = dict(action_input)
        enriched_params.setdefault("user_id", user_id)
        return self.tools.execute(action=action, params=enriched_params)

    @staticmethod
    def _extract_tool_signals(observation: str) -> Dict[str, Any]:
        """从工具返回的 JSON observation 中提取创建的 id、今日已有日记卡片或已删除 id。"""
        signals: Dict[str, Any] = {
            "todo_id": None,
            "journal_id": None,
            "existing_journal": None,
            "deleted_todo_id": None,
            "deleted_journal_id": None,
        }
        if not observation:
            return signals
        try:
            data = json.loads(observation)
        except (ValueError, TypeError):
            start = observation.find("{")
            end = observation.rfind("}")
            if start < 0 or end <= start:
                return signals
            try:
                data = json.loads(observation[start : end + 1])
            except (ValueError, TypeError):
                return signals

        if not isinstance(data, dict):
            return signals

        todo = data.get("todo")
        if isinstance(todo, dict) and todo.get("id"):
            signals["todo_id"] = str(todo["id"])

        journal = data.get("journal")
        if isinstance(journal, dict) and journal.get("id"):
            signals["journal_id"] = str(journal["id"])

        existing_j = data.get("existing_journal")
        if isinstance(existing_j, dict) and existing_j.get("id"):
            raw_content = str(existing_j.get("content") or "").strip()
            excerpt = raw_content[:117] + "..." if len(raw_content) > 120 else raw_content
            signals["existing_journal"] = {
                "id": str(existing_j["id"]),
                "title": str(existing_j.get("title") or "今日日记"),
                "excerpt": excerpt,
            }

        deleted_id = data.get("deleted_id")
        if deleted_id:
            d_str = str(deleted_id)
            if d_str.startswith("todo-"):
                signals["deleted_todo_id"] = d_str
            elif d_str.startswith("journal-"):
                signals["deleted_journal_id"] = d_str

        return signals

    @staticmethod
    def _parse_suggested_todo(raw: Any) -> SuggestedTodoCard | None:
        if not isinstance(raw, dict) or not raw.get("title"):
            return None
        raw_id = raw.get("id")
        return SuggestedTodoCard(
            id=str(raw_id) if raw_id else None,
            title=str(raw.get("title")),
            timeSlot=str(raw.get("timeSlot") or raw.get("time_slot") or "15:00 - 16:00"),
            category=str(raw.get("category", "工作")),
            priority=str(raw.get("priority", "mid")).lower(),
        )

    @staticmethod
    def _parse_suggested_journal(raw: Any) -> SuggestedJournalCard | None:
        if not isinstance(raw, dict) or not raw.get("title"):
            return None
        raw_id = raw.get("id")
        return SuggestedJournalCard(
            id=str(raw_id) if raw_id else None,
            title=str(raw.get("title")),
            excerpt=str(raw.get("excerpt", "")),
        )
