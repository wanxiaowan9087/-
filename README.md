# 智扫通 · ZENMOP

智扫通是面向扫地机器人的产品展厅与智能客服系统。访客可浏览和比较不同机型；客服根据对话上下文识别机型，检索产品资料并给出带出处的答复。遇到证据不足或需要人工判断的情况，系统保留会话与运行记录，并按策略转入审核。

## 功能与版本状态

| 模块 | 当前状态 |
| --- | --- |
| 产品展厅 | GitHub 分支包含 3 个系列、9 款机型，支持独立详情页、交互式 3D 查看、静态图回退，以及聊天中的机型资料卡。资料卡用于定位展厅机型，不等同于购买推荐。 |
| 客服与知识库 | GitHub 分支包含 LangGraph 路由、混合检索、引用校验、会话记忆、反馈及人工审核。 |
| 运营管理 | GitHub 分支包含知识资料导入、审核与运行追踪；按模型查看 Token 用量的面板已在本机验证，相关代码尚未同步到本分支。 |
| 商品详情与问答改进 | 暖色详情页、建议参考价、机型消歧和部分多轮追问改进已在本机验证，尚未同步到本分支。参考价仅是项目定价参考，不代表实际售价。 |
| 客服目录同步 | 九款展厅清单与计数已在隔离环境通过回归。清单不默认报价格，也不会生成购买推荐卡；原有推荐范围不变。该改动尚未同步到本分支。 |
| 报修工单 | 已完成独立验证：覆盖设备及故障确认、用户确认提交、工单编号和状态查看、客服处理与结单。已验证权限隔离、重复提交防护和处理记录。目前未接入主站、外部 CRM 或生产环境；工单与现有的人工审核是不同流程。 |

## 客服如何回答

1. **LangGraph 决定从哪里取证。** [路由图](backend/app/agent/route_graph.py)先读取会话上下文，判断能否基于上下文处理，或需进入知识检索；检索后按证据充分性决定是否继续生成或整理答复。
2. **RAG 找资料，Agent Runtime 把关。** 检索融合向量与 BM25，用 RRF 合并排序，配置后可进一步重排。[Agent Runtime](backend/app/agent/runtime.py)负责答复生成、引用绑定、人工审核判断和运行追踪；不把未检索到的规格当成事实。
3. **FastAPI 推送答复，Vue 呈现进度。** 前端通过 POST-SSE 逐步接收答复、引用和产品卡；API 支持会话、消息、反馈、审核，以及断线重放和幂等提交。

## 技术栈

- **前端**：Vue 3、TypeScript、Pinia、Three.js、Vite。
- **后端**：FastAPI、异步 SQLAlchemy、PostgreSQL / pgvector、Redis、Alembic。
- **AI**：LangGraph、LangChain、DashScope 模型与向量服务，模型和重排按环境配置。
- **回归**：pytest、Vitest、Playwright；覆盖 API/SSE 契约、检索与引用、展厅路由和端到端交互。

## 本地启动

以下步骤针对当前 `codex/agent-robot-standalone` 分支，不包含上表中未同步的模块。准备 Docker Compose、Node.js 和 npm。启动前在本地配置 `DASHSCOPE_API_KEY`、`APP_ADMIN_USERNAME`、`APP_ADMIN_PASSWORD`、`APP_ADMIN_PHONE`；不要把真实凭据提交到 GitHub。重排可用单独的 `DASHSCOPE_RERANK_API_KEY`。

1. 启动后端及基础服务：`docker compose -p agent_robot up -d --build`。
2. 新开终端，进入 `frontend`，执行 `npm ci`、`npm run dev`。
3. 打开前端 `http://localhost:5174`。后端 API 默认为 `http://localhost:8001/api/v1`，就绪检查为 `/api/v1/health/ready`。Windows 也可使用根目录的 [启动脚本](start-agent-robot.cmd)。

## 文档与验证

- [独立运行说明](README.agent_robot.md) · [API 契约](docs/contracts/openapi-v1.yaml) · [知识库管理](docs/knowledge/文档解析与知识库管理.md)
- [RAG 评测报告](docs/quality/ZENMOP-RAG-v3评测报告.md) · [验收标准](docs/quality/acceptance-gates.md)
- 后端：`python -m pytest backend/tests tests/qa`。前端：在 `frontend` 运行 `npm run test`、`npm run typecheck` 和 `npm run build`。
