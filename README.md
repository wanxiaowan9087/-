# 智扫通 · ZENMOP

面向扫地机器人的智能售后平台：**认准机型，按手册答疑，处理不了就转人工。**

## 核心功能

- **有出处的客服**：结合对话上下文识别机型，按对应手册回答使用、维护和故障问题，并附上资料出处。依据不足时不猜答案。
- **九款机型的 3D 展厅**：可旋转、缩放查看机身，也能从聊天直达对应机型的详情页。
- **可追踪的报修**：用户核对信息后提交，凭工单号查看进度，客服受理和结案留痕。工单已在云端测试主站跑通，代码尚未同步到本分支。

## 技术栈

- **前端：Vue 3 + TypeScript + Three.js。** Vue 负责聊天、商品页和管理台；Three.js 渲染可交互的 3D 模型。
- **后端：FastAPI + 异步 SQLAlchemy。** FastAPI 提供会话、消息和审核接口，通过 SSE 流式返回客服答复；SQLAlchemy 负责数据库读写。
- **客服编排：LangGraph + Qwen。** LangGraph 根据对话上下文决定是否检索知识库、证据是否足够；Qwen 负责生成有资料支撑的答复，引用校验约束模型输出。
- **知识检索：PostgreSQL + pgvector。** PostgreSQL 保存业务数据，pgvector 支持手册片段的向量检索。检索同时使用 BM25 关键词匹配，通过 RRF 合并两路排名，再重排，兼顾精确型号和口语问法。
- **本地运行：Docker Compose + Alembic。** Compose 启动后端及其依赖；Alembic 管理数据库结构变更。

[本地启动](README.agent_robot.md) · [客服路由](backend/app/agent/route_graph.py) · [API 契约](docs/contracts/openapi-v1.yaml)
