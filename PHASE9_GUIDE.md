# Phase 9 · SQLite → Alembic schema migration + optional PostgreSQL

> 目标：理解**数据库结构版本迁移**与**跨数据库兼容性**。这一阶段不实现 SQLite → PostgreSQL 的历史订单/工单**数据迁移**，更不替换正式登录系统。项目仍是本地教学原型。

## 1. 只需覆盖/新增的文件

| 文件 | 操作 | 用途 |
| --- | --- | --- |
| `app/database.py` | 覆盖 | 从环境变量选 SQLite/PostgreSQL；保留旧测试函数 |
| `app/main.py` | 覆盖 | PostgreSQL启动前检查Alembic版本；SQLite保留旧行为 |
| `app/services.py` | 覆盖 | 幂等插入支持 SQLite/PostgreSQL 两种SQL方言 |
| `.env.example` | 覆盖 | 增加仅供本地PostgreSQL使用的密码示例 |
| `.github/workflows/ci.yml` | 覆盖 | SQLite迁移与PostgreSQL集成烟雾测试 |
| `app/db_admin.py` | 新建 | `upgrade / adopt-existing / check` 安全迁移工具 |
| `requirements-db.txt` | 新建 | Alembic、psycopg3可选依赖 |
| `alembic.ini` | 新建 | Alembic设置，不含密码 |
| `migrations/env.py` | 新建 | Alembic与ORM模型绑定 |
| `migrations/versions/0001_phase8_schema.py` | 新建 | **冻结**前八阶段的数据库表结构 |
| `compose.postgres.yaml` | 新建 | 本地可选PostgreSQL容器，使用Docker命名卷 |
| `tests/test_migrations.py` | 新建 | 全新/旧有/不完整SQLite库的迁移验证 |
| `tests/test_sql_dialects.py` | 新建 | 两种数据库方言的幂等SQL语句编译验证 |
| `PHASE9_GUIDE.md` | 新建 | 本说明 |

以上之外的文件，尤其 `models.py`、`actions.py`、`workflow.py`、`agent.py`、RAG与整个 `knowledge`，**均不改变**。

## 2. 先运行本地SQLite，保留你的 `service.db`

1. **先在Trae停止Uvicorn，并提交第八阶段代码**。再创建 `feat/alembic-postgres` 分支。
2. 如果根目录存在 `service.db`，在PowerShell备份：

   ```powershell
   Copy-Item .\service.db .\service-backup.db
   ```

   不要把数据库文件、API Key 或`.env`提交Git。
3. 解压补丁覆盖旧文件、新建本阶段新文件，不要覆盖你自己新增的其他代码。
4. 安装数据库依赖：

   ```powershell
   .\venv\Scripts\python.exe -m pip install -r requirements-db.txt
   ```
5. **原有 `service.db`**：使用检查式接管：

   ```powershell
   .\venv\Scripts\python.exe -m app.db_admin adopt-existing
   .\venv\Scripts\python.exe -m app.db_admin check
   ```

   命令验证整个ORM表结构后，仅写入 `alembic_version` 标记，**不会重新创建工单、订单或工作流**。如报结构不匹配，请不要删数据库，也不要盲目用 `alembic stamp head`。

   **全新数据库（本来就不存在 `service.db`）**：执行以下命令，而不是 `adopt-existing`：

   ```powershell
   .\venv\Scripts\python.exe -m app.db_admin upgrade
   .\venv\Scripts\python.exe -m app.db_admin check
   ```
6. 回归测试：

   ```powershell
   .\venv\Scripts\python.exe -m pytest -q
   ```

   预期 `111 passed`（如果你自己加了测试，则按实际数量）。
7. 启动 `uvicorn app.main:app --reload`，验证 `/health`、订单查询、多轮工作流仍然正常。

**兼容性设计：** SQLite 为照顾前八阶段的教学体验，仍允许启动时 `create_all()` 创建缺失的表，**但是这不能替代迁移已有字段**；PostgreSQL则要求先成功执行Alembic迁移，缺版本/结构不符时拒绝启动。

## 3. 可选 PostgreSQL 实验（需 Docker Desktop 已安装并运行）

本阶段**不要求**你先安装Docker才能通过111项离线测试。

1. 在本地`.env`里增加：`POSTGRES_PASSWORD=your-strong-local-password`，不能提交到Git。建议使用URL安全字符（字母数字组合），不要使用截图中的示例密码用于真实服务。
2. 在Trae PowerShell中：

   ```powershell
   docker compose -f compose.postgres.yaml up -d db
   ```
3. **在同一个终端**设定PostgreSQL连接（将密码替换为你自己`.env`中的真实密码）：

   ```powershell
   $env:DATABASE_URL = "postgresql+psycopg://esa:YOUR_PASSWORD@127.0.0.1:5433/esa"
   .\venv\Scripts\python.exe -m app.db_admin upgrade
   .\venv\Scripts\python.exe -m app.db_admin check
   .\venv\Scripts\python.exe -m uvicorn app.main:app --reload
   ```

   有 `@` `:` `/` 等特殊字符的密码必须URL编码，或者在本地测试选用不会破坏URL的强密码。
4. 打开 `/docs`，用演示Token `demo-c001-token` 查询示例订单并创建工单，重复提交相同Idempotency-Key应返回相同工单ID。
5. 返回SQLite：停止服务，然后执行：

   ```powershell
   Remove-Item Env:DATABASE_URL
   ```

   如果你把 `DATABASE_URL` 也放进`.env`，还需要删除或注释它，否则下次会再次加载PostgreSQL。
6. 关闭容器：`docker compose -f compose.postgres.yaml down`，**不要**使用`down -v`，否则会删除数据库命名卷。

**注意：** PostgreSQL只是另外一个空数据库，应用启动会填充两条模拟订单；它**不会自动继承**原SQLite的工单、草稿和工作流。真正的数据迁移需要独立导出、转换与核对，本阶段不做。SQLite文件需继续保留。

## 4. 最值得理解的四个知识点

- **`Base.metadata.create_all()` vs. Alembic revision**：前者只创建缺表，不能识别列变更；后者显式记录数据库结构版本。
- **`adopt-existing` vs. `upgrade`**：已有完整旧库需要先校验、再标记版本；全新库执行迁移脚本创建全部表。随便对半成品数据库`stamp`会掩盖数据结构缺陷。
- **SQL方言**：SQLAlchemy相同ORM不保证所有表达式天然跨库；SQLite专用`insert()`必须为PostgreSQL切换对应方言。
- **CI不同层次**：SQLite离线测试与PostgreSQL集成冒烟测试分开。提交GitHub后需查看Actions的实际执行结果；**本地没有PostgreSQL服务时，不能声称PostgreSQL端到端测试已通过**。

## 5. 自己动手做的练习

1. 新建一份临时SQLite库，迁移到`p9_initial_0001`，使用SQL查看7张业务表和`alembic_version`。
2. 将第八阶段`service.db`备份、运行`adopt-existing`，验证工单和工作流还在。
3. 看懂`tests/test_migrations.py`中为什么拒绝接管缺字段的旧数据库。
4. 如果你装有Docker，用PostgreSQL实际创建一张工单，重复提交相同请求键，检查只生成一张。
5. 完成CI后，截图SQLite job和PostgreSQL job是否都绿色；不成功则查看日志定位错误。

下一阶段推荐：**应用可观测性、工具调用评测、异常演练以及部署前安全检查**。在学习过程中仍然应把固定演示Token视为不可用于生产的设计。
