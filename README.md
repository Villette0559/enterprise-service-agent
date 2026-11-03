# Enterprise Service Agent Lab / 企业服务智能体实验项目

## 业务场景

为一个**虚构的独立线上商家**搭建售后业务服务系统。未来加入 AI Agent，使其在用户确认与权限校验后，能够查询订单、检索售后规则、创建工单，并记录执行与评测结果。

本项目**不属于淘宝官方应用，也不连接任何真实订单平台**。所有数据均为模拟。第一阶段不含 LLM 和 Agent：先把真正的业务 API 跑通。

## 目前版本：阶段 1

- `GET /health` 检查服务状态
- `GET /orders/ORD-1001` 查询一笔模拟订单
- `POST /tickets` 根据模拟订单创建一条售后工单（内存存储）
- 测试基本正常与异常路径

> 注意：当前版本**没有身份认证与真实数据库**，工单存在内存中，服务重启会丢失。仅供**本地开发教学**，不要公开部署或导入真实客户数据。

## 运行要求

Python 3.10+。进入此项目根目录后执行：

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

### macOS / Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --reload
```

打开 http://127.0.0.1:8000/docs ，使用可交互的 OpenAPI 页面试运行接口。

- `GET /health` -> `{ "status": "ok" }`
- `GET /orders/ORD-1001` -> 一笔模拟订单
- `GET /orders/ORD-9999` -> 404
- `POST /tickets` 使用请求体：

```json
{
  "order_id": "ORD-1001",
  "reason": "订单疑似超期未送达"
}
```

停止服务按 `Ctrl+C`。

## 运行测试

Windows:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

macOS / Linux:

```bash
.venv/bin/python -m pytest -q
```

## 学习任务（请自己动手）

1. 修改 `ORD-1002` 的商品名称，在 `/docs` 查询，确认结果变化。
2. 新增一个订单 `ORD-1003`，查询成功。
3. 解释为什么不存在的订单返回 HTTP 404，而不是返回空对象。
4. 思考为什么不能让 LLM 直接写入 `TICKETS`，以及后面应该怎样加入身份验证与审批。

## 计划阶段

1. **基础业务API**（本版本）：订单查询、模拟工单创建、API测试。
2. **可用的后端服务**：SQLite/PostgreSQL、真实数据持久化、幂等、身份权限。
3. **知识检索**：售后规则文档、RAG、来源引用、检索评测。
4. **Agent工作流**：LLM 工具调用、状态机、超时与错误处理。
5. **受控写操作**：用户确认、规则验证、审计日志、避免重复提交。
6. **交付与作品**：自动化测试、Agent评测、Docker、README、演示视频。

## 简历提醒

目前只实现了阶段 1 的教学原型。**不能将第 2—6 阶段的技术栈和成果写成已实现。**
