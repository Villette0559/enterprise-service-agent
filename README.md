# Enterprise Service Agent Lab — Phase 2

将第一阶段的内存字典改为 SQLite + SQLAlchemy 2.0 数据库。本项目全部采用虚构订单，不接入真实电商平台和大模型。

## Windows（Trae PowerShell）

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

如果你的虚拟环境叫 `.venv`，把命令中的 `venv` 改为 `.venv`。如果还没有虚拟环境：`py -m venv venv`。

浏览器访问 <http://127.0.0.1:8000/docs>。

## 推荐的学习顺序

1. `app/models.py`：`OrderDB` / `TicketDB` 类对应数据库中的 `orders` / `tickets` 表。`ForeignKey` 定义一对多关联。
2. `app/database.py`：`engine` 负责数据库连接；`get_session()` 为每个请求提供会话并清理资源。SQLite 的外键检查显式开启。
3. `app/seed.py`：项目首次运行时插入两条演示订单，避免重复启动时重复插入。
4. `app/schemas.py`：HTTP 请求响应数据的 Pydantic 模型与 ORM 数据库模型分开。
5. `app/main.py`：启动时建表；`session.get()` 查询、`add()` 新增、`commit()` 提交事务、`refresh()` 回读。
6. `tests/test_main.py`：每条测试用临时 SQLite 文件，不污染真实 `service.db`。

## 持久化实验

1. 启动 API，先调用 `GET /orders/ORD-1001`。
2. 调用 `POST /tickets`，请求体：

```json
{"order_id":"ORD-1001","reason":"超过承诺送达时间"}
```

3. 保存返回的 `ticket_id`，调用 `GET /tickets/{ticket_id}`。
4. Ctrl+C 关闭服务后重新启动，**相同 ticket_id 仍然可以查询**。

当前数据库文件是项目根目录的 `service.db`，已由 `.gitignore` 忽略，切勿将真实客户数据提交至 GitHub。

## 当前限制与后续迭代

- 自动 `create_all()` 只负责创建缺失表；未来改字段不能用它代替 Alembic 数据库迁移。
- 还没有登录鉴权、权限管理、业务幂等校验、状态流转及真实物流接口。绝不能公开到生产环境。
- 单机 SQLite 适合学习；多人并发和正式部署时后续再换 PostgreSQL。
- `seed_demo_orders()` 使用固定虚拟数据；仅用于本地学习。

## 建议的 Git 提交

```powershell
git status
git add app tests requirements.txt .gitignore README.md
git commit -m "feat: persist orders and tickets with SQLAlchemy"
git push
```
