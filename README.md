# 序日 (XuRi) · Python AI 后端 (FastAPI + MySQL + ReAct Agent)

与 `android/` 同级放置，适合在 **PyCharm (Python 3.10+)** 中直接打开与调试。

## 1. 环境准备（PyCharm）

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## 2. 配置 MySQL 数据库与大模型接入 API

1. 确保本地或云端 MySQL 服务已启动（推荐 MySQL 8.0+，字符集 `utf8mb4`）。
   - 服务启动时会自动创建 `xuri_db` 库与 `journals`、`todos` 两张数据表；
   - 若使用云端托管 MySQL（无建库权限），可先手动导入 `XuRi/schema.sql`，并将 `.env` 中的 `MYSQL_AUTO_CREATE_DB` 设为 `false`。
2. 复制环境变量模板并填写配置：

```bash
cp .env.example .env
```

编辑 `XuRi/.env`：
- `MYSQL_HOST=127.0.0.1`
- `MYSQL_PORT=3306`
- `MYSQL_USER=root`
- `MYSQL_PASSWORD=你的MySQL密码`
- `MYSQL_DATABASE=xuri_db`
- `LLM_PROVIDER=api`（兼容 OpenAI / DeepSeek / 通义千问 / 中转 API）
- `LLM_BASE_URL=你的接口BaseURL`
- `LLM_API_KEY=你的API密钥`
- `LLM_MODEL=你的模型名称`

## 3. 初始化表结构与导入原有数据

- **方式 A（推荐，PyCharm 直接运行 Python 脚本）**：在项目根目录执行：
  ```bash
  python -m XuRi.seed_data
  ```
  会自动建库建表并导入原有 5 篇日记与 19 条待办（默认 `user_id=default_user`）。
- **方式 B（Navicat / DataGrip / MySQL CLI 执行 SQL 脚本）**：
  1. 先执行 `XuRi/schema.sql`（建库与建表）
  2. 再执行 `XuRi/seed_data.sql`（导入原有数据）

## 4. 启动服务

在项目根目录（与 `android/`、`XuRi/` 同级）运行：

```bash
uvicorn XuRi.main:app --host 0.0.0.0 --port 8000 --reload
or
XuRi目录下： uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

启动后访问 Swagger 在线接口文档：
- `http://127.0.0.1:8000/docs`
- 健康检查：`GET http://127.0.0.1:8000/xuri/health`
