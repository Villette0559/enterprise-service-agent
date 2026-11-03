"""数据库连接：SQLite + SQLAlchemy 2.0。"""

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

# 使用固定路径，避免从不同目录运行时把数据库生成到错误的位置。
DB_FILE = Path(__file__).resolve().parent.parent / "service.db"
DATABASE_URL = f"sqlite:///{DB_FILE.as_posix()}"


def make_sqlite_engine(url: str) -> Engine:
    db_engine = create_engine(url, connect_args={"check_same_thread": False})

    # SQLite 默认不强制检查外键；这里显式开启。
    @event.listens_for(db_engine, "connect")
    def enable_foreign_keys(dbapi_connection, connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    return db_engine


engine = make_sqlite_engine(DATABASE_URL)


def get_session() -> Iterator[Session]:
    """每次请求获取独立 Session，并在请求结束后关闭它。"""
    with Session(engine) as session:
        yield session
