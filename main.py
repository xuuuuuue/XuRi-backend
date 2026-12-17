"""
FastAPI 应用入口文件 (backend/main.py)。
负责：
1. 加载环境变量 (.env)
2. 初始化 MySQL 连接池并自动创建 journals / todos 表
3. 注册 CORS 中间件
4. 挂载业务路由 (/xuri/journals, /xuri/todos) 与智能路由 (/xuri/chat)
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# 在导入业务路由前加载 backend/.env
_ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=_ENV_PATH if _ENV_PATH.exists() else None)

from .database import check_db_connected, init_db  # noqa: E402
from .models.chat import ChatRequest, ChatResponse  # noqa: E402
from .routers import chat_router, journals_router, todos_router  # noqa: E402
from .routers.chat import chat_with_agent  # noqa: E402


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期钩子：启动时自动初始化 MySQL 数据库与表结构。"""
    try:
        init_db()
        print("[MySQL] 数据库连接与表结构初始化成功")
    except Exception as exc:
        print(f"[MySQL] 启动警告（尚未配置好 MySQL 服务时可先访问文档，待接口调用时再校验）: {exc}")
    yield


app = FastAPI(
    title="序日 (XuRi) · AI 日记与待办后端",
    description="基于 FastAPI + MySQL + ReAct Agent (RAG + 混合记忆) 的序日 (XuRi) 日记与待办后端服务",
    version="1.0.0",
    lifespan=lifespan,
)

# 配置 CORS 跨域中间件，方便安卓真机/模拟器与本地 Web 调试访问
cors_raw = os.getenv("CORS_ORIGINS", "*")
allow_origins = [origin.strip() for origin in cors_raw.split(",") if origin.strip()] or ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册核心路由（统一以 /xuri 作为业务与智能层前缀）
app.include_router(journals_router)
app.include_router(todos_router)
app.include_router(chat_router)


@app.post("/api/chat", response_model=ChatResponse, tags=["兼容接口"], summary="兼容安卓端 AiChatClient 默认路径")
async def legacy_android_chat_alias(payload: ChatRequest) -> ChatResponse:
    """兼容现有安卓端 AiChatClient.kt 请求的 /api/chat 路径，内部转发至 /xuri/chat。"""
    return await chat_with_agent(payload)


@app.get("/xuri/health", tags=["系统检查"], summary="健康检查与 MySQL 状态")
def health_check() -> dict:
    return {
        "status": "ok",
        "service": "xuri-journal-todo-backend",
        "database": "mysql",
        "mysql_connected": check_db_connected(),
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, reload=True)
