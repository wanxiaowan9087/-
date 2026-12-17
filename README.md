# 智扫通 · ZENMOP

面向扫地机器人的智能售后平台：**认准机型，按手册答疑，处理不了就转人工。**

- **有出处的客服**：LangGraph 结合上下文识别机型，RAG 检索对应手册。答复附出处；依据不足时不猜答案。
- **九款机型的 3D 展厅**：可旋转查看机身和部件，也可从聊天直达对应机型详情。
- **可追踪的报修**：用户确认后提交，凭工单号查看进度，客服处理和结单留痕。流程已独立验证，正在接入主站。

Vue 3 · Three.js · FastAPI · PostgreSQL/pgvector

[本地启动](README.agent_robot.md) · [客服路由](backend/app/agent/route_graph.py) · [API 契约](docs/contracts/openapi-v1.yaml)
