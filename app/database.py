"""数据库连接与Session。SQLite用于本地；PostgreSQL为可选工程化后端。"""

import os
from collections.abc import Iterator
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent
DB_FILE = ROOT / "service.db"
# 显式路径，避免工作目录变化时生成多个同名SQLite文件。
DEFAULT_DATABASE_URL = f"sqlite:///{DB_FILE.as_posix()}"
load_dotenv(ROOT / ".env", override=False)
DATABASE_URL = os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL


def make_sqlite_engine(url: str) -> Engine:
    """保留原有测试所用接口；SQLite默认不检查外键，需要显式启用。"""
    db_engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(db_engine, "connect")
    def enable_foreign_keys(dbapi_connection, connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    return db_engine


def make_engine(url: str) -> Engine:
    """连接类型由URL确定；不会自动新建或迁移业务表。"""
    scheme = make_url(url).get_backend_name()
    if scheme == "sqlite":
        return make_sqlite_engine(url)
    if scheme == "postgresql":
        if make_url(url).drivername != "postgresql+psycopg":
            raise ValueError("PostgreSQL请使用postgresql+psycopg://连接字符串")
        return create_engine(url, pool_pre_ping=True)
    raise ValueError(f"不支持的数据库类型：{scheme}")


engine = make_engine(DATABASE_URL)


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
