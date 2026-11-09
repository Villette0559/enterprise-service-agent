# Enterprise Service Agent — Resume and interview evidence (for your real project)

> This file is a **truthful writing template**, not a claim of enterprise production deployment. Use only bullets you can reproduce and explain. Your project uses **synthetic** e-commerce orders and policies.

## Project title

**Enterprise Service Agent: Multi-turn AI Agent for customer service and after-sales ticket workflow**

**Stack (implemented):** Python, FastAPI, SQLAlchemy, PostgreSQL / SQLite, Alembic, Pytest, GitHub Actions, LLM Function Calling, RAG, Embedding evaluation, Docker Compose (once verified locally). **Not used:** LangGraph framework, real Taobao API, actual customer production data.

## Resume bullet draft (Chinese)

**企业售后智能服务 Agent（个人项目｜模拟业务数据）**

- 基于 FastAPI、SQLAlchemy 和 PostgreSQL/SQLite 构建订单与工单服务，设计用户归属权限、工单状态机、幂等创建、事务回滚及审计记录；使用 Alembic 管理数据库结构，并通过 GitHub Actions 运行后端与 PostgreSQL 集成测试。
- 基于 LLM Function Calling 实现订单/工单查询、知识检索和待确认售后申请；设计持久化多轮工作流，采用“草稿准备—用户确认—事务写入”的受控操作机制，避免模型直接创建正式工单。
- 实现 BM25 知识检索基线并比较中文 Embedding、RRF 混合检索与 Cross-Encoder 重排；分析未命中样本并开展相似度阈值实验，明确区分检索命中指标与生成答案正确性。
- 建立脱敏请求追踪、工具执行日志与离线 Agent 契约评测；编写 Docker Compose 本地演示方案，覆盖数据库迁移、订单权限、工单幂等、状态流转及审计链路。（仅在 Docker 实际验证通过后保留最后一句）

## Evidence that you already collected in development

- Earlier local Pytest run: **129 passing tests** (your latest repository may include extra tests; report the actual current number).
- Earlier deterministic mock Agent evaluation: **8/8** scripted contract scenarios; this **is not** live LLM task success rate.
- Retrieval: original 21-positive developer set, BM25 Recall@3 **85.71%**; Dense with threshold 0.62 **80.95%**, with threshold 0.50 **100% on the same tuning set**; these numbers **are not generalizable final deployment accuracy**.
- The two originally supplied negative questions were too easy for a reliable domain-specific rejection benchmark; do not claim robust OOD safety from them.

## Fill in after you actually run Phase 11

| Evidence | Record actual result |
|---|---|
| `pytest` count | TODO |
| GitHub `test` / `postgres-smoke` status | TODO |
| Docker manual smoke status | TODO |
| Local `docker compose ... ps` output | TODO |
| `phase11-offline-report.json` status | TODO |
| `phase11-live-report.json` status (optional, billable) | TODO |
| PostgreSQL persistence after `docker compose down` / `up` | TODO |
| API P50/P95 from controlled repeated workload (optional) | TODO |

## Suggested 90-second interview explanation

1. **Business pain:** customer service needs to fetch order data, explain policy and create after-sales tickets across multiple turns.
2. **Agent vs backend:** the LLM extracts intent and requests authorized tools; deterministic backend owns permission checks and writes.
3. **Most important design:** pending action and explicit confirmation prevent irreversible writes; database uniqueness and transactions prevent duplicate tickets.
4. **Reliability:** state machine persists multi-turn context, optimistic concurrency and audit events protect correctness; CI tests both SQLite logic and real PostgreSQL behavior.
5. **RAG experiment:** starting BM25 baseline, added Dense/Hybrid/Rerank; high Dense similarity cutoff discarded relevant evidence, confirmed through case-by-case ranking and a threshold sweep; reported development set limitations.
6. **Honest limitation:** still local prototype with hardcoded demo tokens; real deployment needs OIDC, secret manager, rate limits, centralized monitoring and operational controls.

## Common interviewer follow-up questions

- What happened when SQLite tests passed but PostgreSQL idempotency smoke initially failed?
- Why use `INSERT ... ON CONFLICT ... RETURNING` rather than INSERT `rowcount`?
- Why should LLM be unable to call `create_ticket` directly?
- Why must a `Session` be scoped to a request or explicit transaction?
- What exactly does mock Agent contract pass rate measure?
- How does `Docker Compose` preserve DB data across container restarts?

Only describe features you can demonstrate in code or logs, and do not claim a completed online public service.
