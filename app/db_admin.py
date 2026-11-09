"""Phase 9 database administration.

Commands:
    python -m app.db_admin upgrade         # fresh DB or already versioned DB
    python -m app.db_admin adopt-existing  # existing phase 8 DB after BACKUP
    python -m app.db_admin check           # revision and schema drift check

Never stamps an unverified or partially upgraded schema.
"""
import argparse
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from app.database import engine
from app.models import Base

ROOT = Path(__file__).resolve().parent.parent


def _cfg() -> Config:
    return Config(str(ROOT / "alembic.ini"))


def _head() -> str:
    heads = ScriptDirectory.from_config(_cfg()).get_heads()
    if len(heads) != 1:
        raise RuntimeError("需要单一Alembic head修订；请先整理迁移分支")
    return heads[0]


def _inspect(engine_: Engine) -> tuple[set[str], str | None, list]:
    with engine_.connect() as connection:
        tables = set(inspect(connection).get_table_names())
        current = MigrationContext.configure(connection).get_current_revision()
        drift = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    return tables, current, drift


def require_current_schema(engine_: Engine) -> None:
    """For PostgreSQL startup: don't silently create missing or incompatible tables."""
    tables, revision, drift = _inspect(engine_)
    if revision != _head() or drift:
        raise RuntimeError(
            "数据库版本未迁移或表结构与ORM不一致。请先备份，运行 "
            "'python -m app.db_admin upgrade' 或 'check'；不要直接自动建表。"
        )


def upgrade() -> None:
    tables, revision, _ = _inspect(engine)
    if tables - {"alembic_version"} and revision is None:
        raise RuntimeError(
            "发现旧数据库尚未被Alembic接管。先备份数据库并运行 "
            "'python -m app.db_admin adopt-existing'。"
        )
    command.upgrade(_cfg(), "head")
    require_current_schema(engine)
    print("OK: migrated to current schema (schema verified)")


def adopt_existing() -> None:
    tables, revision, drift = _inspect(engine)
    if not tables - {"alembic_version"}:
        raise RuntimeError("数据库为空，请使用upgrade而不是adopt-existing")
    if revision is not None:
        raise RuntimeError("数据库已经有Alembic版本，直接使用upgrade或check")
    # Compare full reflected schema, not just table names. Important: stamping
    # does NOT create columns, indexes or constraints and is not a migration.
    if drift:
        raise RuntimeError(
            "旧数据库结构与Phase8 ORM不同，拒绝盲目stamp。"
            "请确认第八阶段版本、备份并人工核对差异。"
        )
    command.stamp(_cfg(), "head")
    require_current_schema(engine)
    print("OK: existing schema adopted; no application data rewritten")


def check() -> None:
    require_current_schema(engine)
    print("OK: database revision and ORM schema match")


def main() -> None:
    parser = argparse.ArgumentParser(description="Database migration and schema checks")
    parser.add_argument("action", choices=["upgrade", "adopt-existing", "check"])
    args = parser.parse_args()
    try:
        {"upgrade": upgrade, "adopt-existing": adopt_existing, "check": check}[args.action]()
    except Exception as exc:
        # URLs and passwords are not included in failure messages.
        parser.exit(1, f"Database operation failed: {exc}\n")


if __name__ == "__main__":
    main()
