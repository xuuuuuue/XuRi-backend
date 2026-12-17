"""
Agent 核心循环模块 (ReAct 模式: Thought -> Action -> Observation)。
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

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
        self.memory.add(content=task, role="user", persist_long_term=True, metadata={"user_id": user_id})

        trace_steps: List[AgentTraceStep] = []
        # 记录工具实际创建的条目 id，用于兜底填充 suggestedTodo / suggestedJournal
        created_todo_id: Optional[str] = None
        created_journal_id: Optional[str] = None

        for step_idx in range(1, self.max_iter + 1):
            response = self._think(task=task, user_id=user_id)
            thought = str(response.get("thought", "")).strip()
            action = response.get("action")

            # 如果响应中没有 action（或为 None/空字符串），说明推理完毕，直接输出最终答案
            if not action:
                answer = str(response.get("answer") or "我已经记下你的想法了，随时都可以继续找我聊聊。").strip()
                self.memory.working.add_step(step=step_idx, thought=thought)
                self.memory.add(content=answer, role="assistant", persist_long_term=True, metadata={"user_id": user_id})
                trace_steps.append(AgentTraceStep(step=step_idx, thought=thought))

                suggested_todo = self._parse_suggested_todo(response.get("suggested_todo"))
                suggested_journal = self._parse_suggested_journal(response.get("suggested_journal"))
                # LLM 未给出 id 时用工具返回的真实 id 兜底，绝不编造
                if suggested_todo is not None and not suggested_todo.id and created_todo_id:
                    suggested_todo.id = created_todo_id
                if suggested_journal is not None and not suggested_journal.id and created_journal_id:
                    suggested_journal.id = created_journal_id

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
            todo_id, journal_id = self._extract_tool_ids(observation)
            if todo_id:
                created_todo_id = todo_id
            if journal_id:
                created_journal_id = journal_id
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
        memory_context = self.memory.retrieve(query=task)
        system_prompt = build_system_prompt(
            tools_description=self.tools.get_tools_prompt(),
            user_id=user_id,
            current_date=date.today().isoformat(),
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
    def _extract_tool_ids(observation: str) -> Tuple[Optional[str], Optional[str]]:
        """从工具返回的 JSON observation 中提取 todo.id / journal.id。"""
        if not observation:
            return None, None
        try:
            data = json.loads(observation)
        except (ValueError, TypeError):
            start = observation.find("{")
            end = observation.rfind("}")
            if start < 0 or end <= start:
                return None, None
            try:
                data = json.loads(observation[start : end + 1])
            except (ValueError, TypeError):
                return None, None

        if not isinstance(data, dict):
            return None, None

        todo_id: Optional[str] = None
        journal_id: Optional[str] = None
        todo = data.get("todo")
        if isinstance(todo, dict) and todo.get("id"):
            todo_id = str(todo["id"])
        journal = data.get("journal")
        if isinstance(journal, dict) and journal.get("id"):
            journal_id = str(journal["id"])
        return todo_id, journal_id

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
