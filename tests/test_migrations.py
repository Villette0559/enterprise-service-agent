"""SQLite migration/adoption smoke tests. No real service.db is touched."""
import os
import subprocess
import sys
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.database import make_sqlite_engine
from app.models import Base, OrderDB
from app.seed import seed_demo_orders

ROOT = Path(__file__).resolve().parent.parent


def run_admin(db_file: Path, action: str):
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
    return subprocess.run(
        [sys.executable, "-m", "app.db_admin", action],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=40,
    )


def test_fresh_database_upgrade_and_check(tmp_path):
    path = tmp_path / "fresh.db"
    result = run_admin(path, "upgrade")
    assert result.returncode == 0, result.stderr
    db = make_sqlite_engine(f"sqlite:///{path.as_posix()}")
    try:
        with db.connect() as conn:
            names = set(inspect(conn).get_table_names())
            assert set(Base.metadata.tables).issubset(names)
            assert "alembic_version" in names
            revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert revision == "p9_initial_0001"
            assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
        assert run_admin(path, "check").returncode == 0
        # Repeat upgrade is idempotent.
        assert run_admin(path, "upgrade").returncode == 0
    finally:
        db.dispose()


def test_existing_phase8_db_can_be_adopted_without_data_loss(tmp_path):
    path = tmp_path / "existing.db"
    db = make_sqlite_engine(f"sqlite:///{path.as_posix()}")
    try:
        Base.metadata.create_all(db)
        with Session(db) as session:
            seed_demo_orders(session)
        # Attempting to upgrade must refuse, not silently create or stamp.
        refused = run_admin(path, "upgrade")
        assert refused.returncode != 0
        assert "adopt-existing" in refused.stderr
        adopted = run_admin(path, "adopt-existing")
        assert adopted.returncode == 0, adopted.stderr
        with Session(db) as session:
            assert session.get(OrderDB, "ORD-1001").product_name == "蓝牙耳机"
        assert run_admin(path, "check").returncode == 0
    finally:
        db.dispose()


def test_adoption_refuses_incomplete_schema(tmp_path):
    path = tmp_path / "incomplete.db"
    db = make_sqlite_engine(f"sqlite:///{path.as_posix()}")
    with db.begin() as conn:
        conn.execute(text("CREATE TABLE orders (order_id TEXT PRIMARY KEY)"))
    db.dispose()
    result = run_admin(path, "adopt-existing")
    assert result.returncode != 0
    assert "拒绝" in result.stderr
    db2 = make_sqlite_engine(f"sqlite:///{path.as_posix()}")
    with db2.connect() as conn:
        assert "alembic_version" not in inspect(conn).get_table_names()
    db2.dispose()
