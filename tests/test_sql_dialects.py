"""Dialect-specific statement compilation without a running PostgreSQL server."""
import pytest
from sqlalchemy.dialects import postgresql, sqlite

from app.services import make_idempotency_insert


@pytest.mark.parametrize("dialect_name,dialect", [
    ("sqlite", sqlite.dialect()),
    ("postgresql", postgresql.dialect()),
])
def test_idempotent_insert_compiles_for_both_databases(dialect_name, dialect):
    stmt = make_idempotency_insert(
        dialect_name, customer_id="DEMO-C001", request_key="req-abcdefghi", payload_hash="0" * 64,
    )
    sql = str(stmt.compile(dialect=dialect))
    assert "ON CONFLICT" in sql
    assert "DO NOTHING" in sql
    assert "customer_id" in sql and "request_key" in sql
    assert "RETURNING" in sql


def test_unknown_dialect_is_rejected():
    with pytest.raises(RuntimeError):
        make_idempotency_insert("mysql", customer_id="DEMO", request_key="req1", payload_hash="x")
