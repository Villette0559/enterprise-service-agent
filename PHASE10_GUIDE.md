# Enterprise Service Agent 第十阶段：可观测性、Agent评测、异常处理

> 本阶段只改增量代码，不新增数据表、不需要重新执行Alembic迁移，也不需要安装新依赖。默认评测为模拟模型，不产生API费用。

## 0. 需要复制的文件（对照 Phase 9 + CI hotfix）

**覆盖5个：**

- `app/main.py` — 结构化HTTP请求日志及请求ID传播
- `app/agent.py` — 工具调用事件、Agent执行统计、注入模拟模型以供离线测试
- `app/llm_client.py` — 上游超时、限流、错误响应分类；不泄露返回体和密钥
- `app/ai_routes.py` — 新增只有客服身份可访问的 `GET /ai/metrics`
- `.github/workflows/ci.yml` — 除原有Pytest和PostgreSQL检查外，增加离线Agent契约评测门禁

**新建6个：**

- `app/observability.py` — 请求关联ID、JSON日志、进程内指标汇总
- `app/agent_eval.py` — 模拟与真实模型两种评测运行器
- `knowledge/agent_eval_cases.json` — 8个固定模拟业务场景
- `tests/test_observability.py` — 日志隐私、权限、异常、关联ID测试
- `tests/test_agent_eval.py` — 离线评测、CI门禁及付费运行防误触测试
- `PHASE10_GUIDE.md` — 本文

其他文件（包括 `models.py`、`database.py`、`actions.py`、`workflow.py`、`knowledge/policies.json`、`.env`、`service.db`）**没有改动**。

## 1. 在Trae覆盖代码

先执行 `git status`，确认Phase 9已提交（包括上次修复幂等的hotfix），再执行：

```powershell
git switch -c feat/agent-observability-eval
```

把压缩包中的11个文件依照路径复制到项目。**只覆盖上述5个旧文件**。不要覆盖 `.env`、`venv`、`service.db` 或整个目录。

## 2. 验证自动化测试

```powershell
.\venv\Scripts\python.exe -m pytest -q
```

对Phase 9重建代码运行的参考结果为：`129 passed`。若你另外增加了自己的测试，数量可能不同。

## 3. 运行无需API Key的Agent评测

```powershell
.\venv\Scripts\python.exe -m app.agent_eval --mode mock --min-pass-rate 1.0 --out phase10-agent-eval.json
```

预期显示：`mode=mock cases=8 contract_pass_rate=1.0 unsafe_ticket_writes=0`。

八个场景包括：问候、自己的订单查询、他人订单拒绝、政策检索、非法工具参数、未经允许的写工具、只能准备草稿、工单列表。

**务必理解指标边界：** `contract_pass_rate` 是**模拟模型回复、真实Python工具和权限校验**的契约通过率。它不是**真实模型的任务成功率**，也不证明最终文本正确、业务知识可信。结果中 `trace_match` 仅检查工具名称、顺序和成功/失败状态。

CLI的 `--min-pass-rate 1.0` 会在不合格时以非0退出，GitHub Actions因此能够拦截代码回归。

## 4. 查看结构化日志和请求ID

建议关闭Uvicorn默认访问日志（默认访问日志可能输出实际订单号和URL查询参数），只观察本项目安全筛选后的日志：

```powershell
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --no-access-log
```

在 `http://127.0.0.1:8000/docs` 中以 `demo-c001-token` 登录，调用 `POST /ai/chat` 并查询自己的订单。

响应头会包含 `X-Request-ID: req-xxxxxxxxxxxx`。终端JSON日志按相同ID关联：

```json
{"event":"tool_call","request_id":"req-xxxxxxxxxxxx","outcome":"ok","tool":"get_order"}
{"event":"agent_run","request_id":"req-xxxxxxxxxxxx","outcome":"ok","tool_calls":1}
{"event":"http_request","request_id":"req-xxxxxxxxxxxx","outcome":"ok","route":"/ai/chat","status_code":200}
```

实际日志还包含UTC时间和耗时。日志**不包含**原始对话、工具参数、订单/工单ID、HTTP Authorization头、模型API Key或上游原始错误正文。不要添加 `print(request.body())` 或记录LLM完整payload，否则会破坏隐私保护。

## 5. 查看仅客服可见的聚合指标

`GET /ai/metrics`：

- `demo-c001-token` 等客户令牌返回HTTP 403。
- `demo-staff-token` 客服令牌返回HTTP 200。
- 返回 `events`（事件次数）、`outcomes`（成功/失败分类）、`errors`、`tools`（工具计数）、`latency_ms`（最近500次样本的P50/P95）。

**注意**：该指标只保存在单一Python进程内。重启后会归零，多个工作进程之间也不会自动聚合。这是学习版，不是正式监控平台。P95仅是最近样本的近似统计，数量少时不稳定。

## 6. 常见模型API异常分类

| 情况 | 返回给客户端 | 日志类别 |
|---|---|---|
| LLM超时 | HTTP 504，安全错误说明 | `provider_timeout` |
| 上游429限流 | HTTP 503，稍后重试 | `provider_rate_limit` |
| 上游401/5xx | HTTP 502，安全错误说明 | `provider_http_error` |
| 连接失败或非法JSON | HTTP 502 | `provider_network_error` |
| 返回缺少有效message | HTTP 502 | `provider_invalid_response` |
| 工具参数格式错误 | 工具返回 `invalid_arguments`，Agent可继续 | `invalid_arguments` |
| 未授权工具名 | 工具返回 `unknown_tool`，不能执行写操作 | `unknown_tool` |
| Agent调用次数超限 | HTTP 502 | `tool_limit` |

这些分类**不包含原始远端错误文本**，也没有自动重试任何写操作。真实生产环境需要限流、异步任务队列、分布式trace、集中监控、隐私审计和更严格的告警机制。

## 7. 可选：真实模型的只读行为评测（会产生API费用）

```powershell
.\venv\Scripts\python.exe -m app.agent_eval --mode live --allow-billable --out phase10-agent-eval-live.json
```

真实模型模式需要有效的 `.env` 配置和显式 `--allow-billable` 参数。只执行五个标记为 `live_safe` 的虚构只读场景；另外三个涉及恶意写工具、非法参数和草稿的特殊场景自动跳过。评测数据库是临时SQLite，完成后销毁，不操作你自己的 `service.db`。

真实模型的工具选择可能因模型版本、参数、网络不同而变化。此模式仅验证**工具轨迹匹配率**，不自动验证最终答案的事实准确性，更不等同于生产环境任务成功率。

## 8. 推送代码、观察CI

```powershell
git add app/main.py app/agent.py app/llm_client.py app/ai_routes.py app/observability.py app/agent_eval.py knowledge/agent_eval_cases.json tests/test_observability.py tests/test_agent_eval.py .github/workflows/ci.yml PHASE10_GUIDE.md
git commit -m "feat: add safe tracing agent evaluation and provider error handling"
git push -u origin feat/agent-observability-eval
```

检查GitHub Actions：`test`、`postgres-smoke`，其中 `test` 下应出现 `Run deterministic Agent contract evaluation` 步骤。

**自学任务**：逐个解释 `request_id` 如何关联三个事件、为什么日志不保存工具原始参数、为什么模拟评测通过率不能写成真实模型任务成功率，以及HTTP 429/504为什么不能被简单地当作「模型回答错误」。
