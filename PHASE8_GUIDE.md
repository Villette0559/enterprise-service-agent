# Enterprise Service Agent · Phase 8

> 状态机式 Agent 工作流 + 数据库恢复 + 工具边界 + 轻量工程化。与之前的 `/ai/chat`、`/ai/actions/*`、RAG 及订单/工单接口并存。

## 1. 覆盖文件清单（只打包本阶段变更）

| 路径 | 操作 | 作用 |
| --- | --- | --- |
| `app/main.py` | 覆盖 | 注册新工作流路由，响应添加 `X-Request-ID`，记录不含业务内容的请求摘要 |
| `app/models.py` | 覆盖 | 新建 `agent_workflows`、`agent_workflow_steps` 两张 ORM 表 |
| `app/actions.py` | 覆盖 | 提取共用的草稿创建事务函数，确认/取消时同步工作流审计步骤 |
| `app/workflow.py` | 新增 | 模型提取字段 + 确定性状态转移 + 数据库持久化 + 乐观并发校验 |
| `app/workflow_routes.py` | 新增 | 创建、读取、输入消息、生成待确认草稿的工作流API |
| `app/eval_summary.py` | 新增 | 离线分析第七阶段 JSON 评测结果，不下载模型 |
| `tests/test_workflow.py` | 新增 | 工作流多轮、认证、幂等、恢复、并发、回滚和安全测试 |
| `tests/test_eval_summary.py` | 新增 | 评测对比脚本测试 |
| `.github/workflows/ci.yml` | 新增 | GitHub Actions 中执行不需要模型下载/API密钥的回归测试 |
| `PHASE8_GUIDE.md` | 新增 | 本说明 |

**未变更**：`app/agent.py`、`app/ai_routes.py`、`app/llm_client.py`、`app/database.py`、`app/retrieval.py`、`app/rag.py`、所有 `knowledge/` 下文件、`requirements.txt`、`requirements-rag.txt`、`.env`。**请保留你自己修改过的知识库和评测数据。**

## 2. 安装和验证（Windows / Trae）

1. 确保前一阶段修改已经 `git commit`，并备份 `service.db`。
2. `git switch -c feat/persistent-agent-workflow`
3. 解压第八阶段ZIP，依照上表合并文件夹、覆盖同名文件。
4. ` .\venv\Scripts\python.exe -m pytest -q `：预期 **105 passed**。真实模型从不参与这批测试。
5. ` .\venv\Scripts\python.exe -m uvicorn app.main:app --reload `。
6. 在 `http://127.0.0.1:8000/docs` 点 Authorize，填 `demo-c001-token`。

无需安装新依赖。本阶段通过 `Base.metadata.create_all()` 创建两张新表；不会自动迁移既有列。不要删掉旧数据库文件。

## 3. 用真实LLM完成多轮工作流

新API：

- `POST /ai/workflows`：新建空工作流，无需请求体。
- `GET /ai/workflows/{workflow_id}`：恢复状态、查看审计步骤。
- `POST /ai/workflows/{workflow_id}/messages`：请求体 `{"message": "..."}`。LLM只抽取订单号/售后理由。
- `POST /ai/workflows/{workflow_id}/prepare`：确定性地创建**待确认草稿**，不可直接创建正式工单。

操作示例：

1. `POST /ai/workflows` 获得真实 `workflow_id`；初始状态是 `need_order`。
2. `POST /ai/workflows/{workflow_id}/messages`：`{"message":"我想申请 ORD-1001 的售后"}`。若模型抽取正确，状态变为 `need_reason`。
3. 再发一次消息：`{"message":"物流超过承诺日期，仍未送达"}`。若模型抽取正确，状态变为 `ready`。
4. `GET /ai/workflows/{workflow_id}` 检查订单与售后原因。
5. `POST /ai/workflows/{workflow_id}/prepare`，取得 `action_id`，此时状态 `awaiting_confirmation`，**没有生成正式工单**。
6. 通过上一阶段的 `GET /ai/actions/{action_id}` 核对草稿，再使用 `POST /ai/actions/{action_id}/confirm`，请求体 `{"confirm":true}`；只有这里才会创建正式工单。
7. `GET /ai/workflows/{workflow_id}`：状态 `completed`，能看到 `ticket_id` 和最后的 `confirmed` 审计事件。

不同模型的工具调用选择可能不同。若模型没有调用 `extract_ticket_fields`，工作流会保留在当前状态，不会误创建工单；可以检查输入或模型兼容性。

## 4. 状态与控制边界

```text
need_order --(订单号通过权限校验)--> need_reason
    |                                      |
    +----------(一轮提供完整字段)---------> ready
                                           |
                                      /prepare
                                           v
                                 awaiting_confirmation
                                           |
                         /ai/actions/.../confirm 或 cancel
                                  /                 \
                             completed           cancelled
```

如果待确认草稿过期，读取工作流返回 `expired`（从草稿的有效期派生，不需后台定时器）。此时请重新创建工作流。

- 原始用户消息不持久化；`agent_workflow_steps` 记录状态转移和时间，而不是保存完整Prompt。
- 模型仅提供结构化字段建议。订单所属客户、状态变更、草稿创建以及正式确认均由后端控制。
- 工作流状态使用 `version` 实现乐观并发检查；若两个消息基于同一旧版本提交，后提交者得到HTTP 409，需先GET再重新提交。
- 两次 `/prepare` 只会创建同一条待确认草稿。创建草稿与工作流状态在同一个事务中提交/回滚。
- 原有第五阶段的独立工单确认接口仍然是**唯一的正式写入入口**。
- 所有HTTP响应附带 `X-Request-ID`（成功及已处理的错误）；日志仅记录请求方法、路由模板、状态码与耗时，不记录Token或对话原文。
- CI不用API密钥、不下载Embedding/Reranker模型；这是离线回归测试，不代表真正的远程模型100%成功。

## 5. 第七阶段实际指标分析

先确保第七阶段的结果文件存在（它是**你电脑上真实模型运行后**产生的，不在本ZIP中）：

```powershell
.\venv\Scripts\python.exe -m app.eval_summary phase7-comparison-with-rerank.json
```

脚本输出每个策略的Recall@K、Hit@K、MRR@K、负例拒答率、总耗时；并给出相对于BM25的百分点变化及能被其他策略挽回/退步的具体问题。将终端输出或原始JSON发到对话中，就可以继续做有证据的评测分析。

**指标局限**：检索评测不等于回答真实性评测；`total_search_seconds` 可能混入模型加载/缓存预热；自编题集样本量小，不能外推真实线上准确率。实际评测前应冻结同一套题集与知识库版本。

## 6. 接下来建议补什么

- SQLite → PostgreSQL，增加 Alembic 迁移。
- 真实身份（OIDC）、鉴权集成、速率限制、超时重试和告警。
- 工作流失败恢复策略和生产级排队任务。
- 若要继续学习 LangGraph，可将这里的确定性状态机迁入图节点，并使用 `thread_id` + 持久化checkpointer；**本阶段没有引入LangGraph，也不声称已经实现它**。
