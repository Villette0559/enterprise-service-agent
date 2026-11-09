"""Phase 11: validate the HTTP demo independently of local service.db and model APIs."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.database import get_session, make_sqlite_engine
from app.main import app
from app.llm_client import LLMSettings, get_llm_settings
from app.models import Base
from app.seed import seed_demo_orders
from scripts.demo_e2e import run_offline, run_live


def make_demo_client(tmp_path):
    engine = make_sqlite_engine(f"sqlite:///{(tmp_path / 'demo.db').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed_demo_orders(session)

    def test_session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    app.dependency_overrides[get_llm_settings] = lambda: LLMSettings("fake", "https://no-network.test", "mock")
    return engine, TestClient(app)


def cleanup(engine, client):
    client.close()
    app.dependency_overrides.clear()
    engine.dispose()


def test_offline_http_demo(tmp_path):
    engine, client = make_demo_client(tmp_path)
    try:
        report = run_offline(client)
        assert report["status"] == "passed"
        assert report["llm_calls"] == 0
        assert report["audit_events"] >= 2
        assert len(report["checks"]) == 9
        assert "Authorization" not in json.dumps(report)
        assert "token" not in json.dumps(report).lower()
    finally:
        cleanup(engine, client)


def test_live_http_demo_mocked_llm(tmp_path, monkeypatch):
    engine, client = make_demo_client(tmp_path)
    import app.workflow as workflow
    calls = []

    def fake_completion(settings, messages, tools):
        calls.append(messages[-1]["content"])
        if len(calls) == 1:
            arguments = {"order_id": "ORD-1001"}
        else:
            arguments = {"reason": "配送超过承诺日期未送达"}
        return {"tool_calls": [{"function": {"name": "extract_ticket_fields", "arguments": json.dumps(arguments)}}]}

    monkeypatch.setattr(workflow, "call_chat_completion", fake_completion)
    try:
        report = run_live(client)
        assert report["status"] == "passed"
        assert len(calls) == 2
        assert report["workflow_id"].startswith("WF-")
        assert report["ticket_id"].startswith("T-")
    finally:
        cleanup(engine, client)


def test_docker_demo_config_is_local_and_excludes_secrets():
    """Static checks only; real Docker runtime verified separately."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    compose = (root / "compose.demo.yaml").read_text(encoding="utf-8")
    assert "  db:" in compose and "  migrate:" in compose and "  api:" in compose
    assert "127.0.0.1:${ESA_DEMO_PORT:-8000}:8000" in compose
    assert "condition: service_completed_successfully" in compose
    ignore = (root / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in ignore and "venv/" in ignore and "*.db" in ignore
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "USER esa" in dockerfile
    assert "uvicorn" in dockerfile
