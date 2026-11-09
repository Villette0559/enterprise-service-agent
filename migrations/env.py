"""Alembic migration environment: use the SAME URL as the running application."""
from alembic import context
from sqlalchemy import pool, create_engine
from app.database import DATABASE_URL
from app.models import Base

config = context.config
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=DATABASE_URL, target_metadata=target_metadata,
        literal_binds=True, dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # No import-time model downloads or access to .env secrets in logs.
    # A standalone engine avoids reusing an open web-request transaction.
    kwargs = {"poolclass": pool.NullPool}
    if DATABASE_URL.startswith("sqlite:"):
        kwargs["connect_args"] = {"check_same_thread": False}
    connectable = create_engine(DATABASE_URL, **kwargs)
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection, target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
